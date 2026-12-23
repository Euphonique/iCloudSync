"""
iCloud Drive client — the endpoints of the icloud.com Drive web app.

drivews lists folders, docws downloads, and the CloudKit container
com.apple.clouddocs supplies the change feed (changes/zone + syncToken).
Findings behind this: docs/internal/icloud-drive-machbarkeit.md.
"""
import json
import logging
import os
import time

import requests

LOGGER = logging.getLogger("drive_client")

ROOT = "FOLDER::com.apple.CloudDocs::root"
ZONE = "com.apple.CloudDocs"
_LIST_BATCH = 20
# Download URLs per request (download/batch)
_URL_BATCH = 100
# Seconds to wait before asking again when Apple throttles (HTTP 503)
_THROTTLE_WAITS = (5, 15, 30)
# CloudKit codes that mean "try again later", not "your token is bad"
_TRANSIENT_CODES = ("THROTTLED", "TRY_AGAIN_LATER", "SERVICE_UNAVAILABLE", "INTERNAL_ERROR",
                    "RETRY_LATER", "503", "500")
_CHUNK = 1024 * 1024


class DriveError(Exception):
    pass


class TokenExpired(DriveError):
    """The stored syncToken is no longer accepted — a full scan is needed."""


class NotDownloadable(DriveError):
    """iCloud lists the file but answers NOT_FOUND when asked for it. Seen
    for files in folders another Apple ID shares (#8): they live in the
    owner's storage, which this request does not reach."""


class DownloadStopped(Exception):
    """The stop callback asked to abort; the .part file stays for resuming."""


def full_name(item):
    """Display name of a drivews item ("name" + "." + "extension")."""
    name = item.get("name", "")
    ext = item.get("extension")
    return name + "." + ext if ext else name


def content_tag(etag):
    """The part of a file etag "a::b" that only changes with new content.

    Moves and renames change only "a" (probed), so comparing "b" tells a
    real content change from a metadata one.
    """
    etag = etag or ""
    return etag.split("::", 1)[1] if "::" in etag else etag


def unlistable(item):
    """Subfolders inside a folder shared with this Apple ID: drivews
    answers HTTP 400 for them (even alone), so they are not synced."""
    return (item.get("drivewsid") or "").startswith("FOLDER_IN_SHARED_FOLDER::")


def folder_id(record_name):
    """CloudKit "directory/<id>" -> drivews folder id."""
    return "FOLDER::%s::%s" % (ZONE, record_name.split("/", 1)[1])


class DriveClient:
    def __init__(self, api):
        ws = api.data.get("webservices") or {}
        try:
            self._drivews = ws["drivews"]["url"]
            self._docws = ws["docws"]["url"]
            self._ck = "%s/database/1/com.apple.clouddocs/production/private" % ws["ckdatabasews"]["url"]
        except (KeyError, TypeError):
            raise DriveError("iCloud Drive is not available for this Apple ID")
        self._session = api.session
        self._params = dict(api.params)
        # The signed download URLs need no cookies; a plain session keeps
        # the pyicloud wrapper (JSON parsing, session file writes) out of
        # multi-GB streams
        self._dl = requests.Session()

    def _post(self, url, body):
        from pyicloud_ipd.exceptions import PyiCloudAPIResponseException, PyiCloudSessionExpiredException
        try:
            r = self._session.post(url, params=self._params, data=json.dumps(body), timeout=(15, 120))
        except PyiCloudSessionExpiredException:
            raise  # a sign-in problem, not one of this request
        except PyiCloudAPIResponseException as e:
            # The pyicloud session raises on most 4xx itself
            raise DriveError("%s from %s" % (e, url.rsplit("/", 1)[-1]))
        if r.status_code >= 400:
            raise DriveError("HTTP %d from %s: %s" % (r.status_code, url.rsplit("/", 1)[-1], r.text[:200]))
        return r.json()

    # --- listing ---

    def _list(self, batch):
        res = self._post(self._drivews + "/retrieveItemDetailsInFolders",
                         [{"drivewsid": f, "partialData": False} for f in batch])
        if not isinstance(res, list) or len(res) != len(batch):
            raise DriveError("Unexpected folder listing for %d folders" % len(batch))
        return res

    def folders(self, ids):
        """{drivewsid: details incl. children} of the folders that could be
        listed. A folder that is gone or fails is left out — never returned
        as empty, which would read as "everything inside was deleted"."""
        out = {}
        ids = [f for f in ids if not unlistable({"drivewsid": f})]
        for i in range(0, len(ids), _LIST_BATCH):
            batch = ids[i:i + _LIST_BATCH]
            try:
                pairs = list(zip(batch, self._list(batch)))
            except DriveError as e:
                # One bad folder may fail the whole request: retry singly
                LOGGER.info("Folder listing failed (%s), retrying one by one", e)
                pairs = []
                for fid in batch:
                    try:
                        pairs.append((fid, self._list([fid])[0]))
                    except DriveError as e1:
                        LOGGER.warning("Folder %s could not be listed: %s", fid, e1)
            for fid, f in pairs:
                if isinstance(f.get("items"), list):
                    out[fid] = f
                else:
                    LOGGER.warning("Folder %s could not be listed: %s", fid, json.dumps(f)[:200])
        return out

    # --- change feed ---

    def sync_token(self):
        """Current syncToken of the Drive zone."""
        r = self._session.get(self._ck + "/zones/list", params=self._params, timeout=(15, 60))
        for z in r.json().get("zones", []):
            if z.get("zoneID", {}).get("zoneName") == ZONE:
                return z["syncToken"]
        raise DriveError("iCloud Drive zone not found")

    def _changes_page(self, token, limit=None):
        """One page of the change feed.

        The code Apple sends for an expired token has not been seen yet, so
        anything but a temporary server problem counts as one: a full scan
        recovers from every token state, while raising an error would fail
        every run from now on. The code is logged so it can be pinned down.
        """
        from pyicloud_ipd.exceptions import PyiCloudAPIResponseException, PyiCloudSessionExpiredException
        zone = {"zoneID": {"zoneName": ZONE}, "syncToken": token}
        if limit:
            zone["resultsLimit"] = limit
        try:
            r = self._session.post(self._ck + "/changes/zone", params=self._params,
                                   data=json.dumps({"zones": [zone]}), timeout=(15, 120))
            z = (r.json().get("zones") or [{}])[0]
            code, reason = z.get("serverErrorCode"), z.get("reason", "")
        except PyiCloudSessionExpiredException:
            raise  # a sign-in problem, not a token problem
        except PyiCloudAPIResponseException as e:
            code, reason = e.code or "HTTP_ERROR", e.reason
        if not code:
            return z
        if code in _TRANSIENT_CODES:
            raise DriveError("Change feed temporarily unavailable: %s %s" % (code, reason))
        LOGGER.warning("Change feed rejected the sync token (%s: %s) — falling back to a full scan",
                       code, reason)
        raise TokenExpired("%s: %s" % (code, reason))

    def has_changes(self, token):
        """True if anything changed since token (one small request)."""
        z = self._changes_page(token, limit=1)
        return bool(z.get("records")) or z.get("syncToken") != token

    def changes(self, token):
        """All change records since token, and the token after them."""
        records = []
        while True:
            z = self._changes_page(token)
            records.extend(z.get("records", []))
            token = z.get("syncToken", token)
            if not z.get("moreComing"):
                return records, token

    # --- download ---

    def _docws_call(self, fn):
        """Apple answers 503 when asked too often (seen with 4 parallel
        downloads): wait a little and ask again instead of failing the file."""
        from pyicloud_ipd.exceptions import PyiCloudServiceUnavailableException
        for wait in _THROTTLE_WAITS:
            try:
                return fn()
            except PyiCloudServiceUnavailableException:
                LOGGER.info("iCloud is throttling requests, waiting %d s", wait)
                time.sleep(wait)
        return fn()

    def download_url(self, item):
        from pyicloud_ipd.exceptions import PyiCloudAPIResponseException, PyiCloudSessionExpiredException
        try:
            r = self._docws_call(lambda: self._session.get(
                "%s/ws/%s/download/by_id" % (self._docws, item.get("zone") or ZONE),
                params=dict(self._params, document_id=item["docwsid"]), timeout=(15, 60)))
        except PyiCloudSessionExpiredException:
            raise
        except PyiCloudAPIResponseException as e:
            if e.code == "NOT_FOUND":
                raise NotDownloadable("%s: %s" % (full_name(item), e.reason))
            raise
        data = r.json()
        # iWork documents come as package (a ZIP whose size differs from
        # the listed one)
        tok = data.get("data_token") or data.get("package_token")
        if not tok or not tok.get("url"):
            raise DriveError("No download URL for %s" % full_name(item))
        return tok["url"], "package_token" in data and "data_token" not in data

    def download_urls(self, items):
        """{docwsid: (url, package)} for many files in one request (probed:
        100 files in ~2 s, against ~0.5 s per file one by one). Files
        without a URL are left out; download() then asks for them alone."""
        out = {}
        for i in range(0, len(items), _URL_BATCH):
            chunk = items[i:i + _URL_BATCH]
            r = self._docws_call(lambda: self._session.post(
                "%s/ws/%s/download/batch" % (self._docws, ZONE), params=self._params,
                data=json.dumps([{"document_id": it["docwsid"]} for it in chunk]), timeout=(15, 120)))
            for res in r.json() or []:
                tok = res.get("data_token") or res.get("package_token")
                if res.get("document_id") and tok and tok.get("url"):
                    out[res["document_id"]] = (tok["url"], "package_token" in res and "data_token" not in res)
        return out

    def download(self, item, part_path, should_stop=None, on_bytes=None, url=None):
        """Download item into part_path, resuming an existing part.

        Returns True if it is a package (size not checkable). Raises
        DownloadStopped when should_stop() becomes true mid-stream.
        url: (url, package) from download_urls(); an expired one is
        replaced like any other.
        """
        url, package = url or self.download_url(item)
        expected = None if package else item.get("size")
        for attempt in range(4):
            have = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            if package:
                have = 0  # generated ZIP: no stable byte ranges
            if expected is not None and have == expected:
                if not os.path.exists(part_path):
                    open(part_path, "wb").close()  # empty file: nothing to fetch (#7)
                return package
            headers = {"Range": "bytes=%d-" % have} if have else {}
            try:
                r = self._dl.get(url, headers=headers, stream=True, timeout=(15, 60))
                if r.status_code in (403, 410):
                    url, package = self.download_url(item)  # signed URL expired
                    continue
                if r.status_code == 416:
                    have = 0
                    os.remove(part_path)
                    continue
                r.raise_for_status()
                mode = "ab" if have and r.status_code == 206 else "wb"
                with open(part_path, mode) as f:
                    for n, chunk in enumerate(r.iter_content(chunk_size=_CHUNK)):
                        if chunk:
                            f.write(chunk)
                            if on_bytes:
                                on_bytes(len(chunk))
                        if should_stop and n % 16 == 0 and should_stop():
                            raise DownloadStopped()
                size = os.path.getsize(part_path)
                if expected is not None and size != expected:
                    raise DriveError("Size mismatch for %s: %d of %d bytes"
                                     % (full_name(item), size, expected))
                return package
            except (DownloadStopped, NotDownloadable):
                raise
            except (requests.RequestException, DriveError) as e:
                if attempt == 3:
                    raise DriveError("Download of %s failed: %s" % (full_name(item), e))
                LOGGER.info("Download of %s interrupted (%s), resuming", full_name(item), e)
                time.sleep(2 + attempt * 3)
        raise DriveError("Download of %s failed" % full_name(item))

    # --- write (stage 2: NAS -> iCloud) ---

    def _write(self, url, body):
        """POST a drivews/docws write; any per-item error status raises."""
        res = self._post(url, body)
        statuses = [res.get("status")] if isinstance(res, dict) else []
        if isinstance(res, dict):
            statuses += [r.get("status") for r in res.get("results") or []]
        for st in statuses:
            if st and st.get("status_code", 0) != 0:
                raise DriveError("%s: %s" % (st.get("error_message") or "error", json.dumps(res)[:300]))
        return res

    def create_folder(self, parent_drivewsid, name):
        """Create a folder; returns its drivews entry (drivewsid, docwsid, …)."""
        import uuid
        res = self._post(self._drivews + "/createFolders", {
            "destinationDrivewsId": parent_drivewsid,
            "folders": [{"clientId": "FOLDER::UNKNOWN_ZONE::TempId-" + str(uuid.uuid4()), "name": name}]})
        folders = res.get("folders") if isinstance(res, dict) else None
        if not folders or not folders[0].get("drivewsid"):
            raise DriveError("Folder %s could not be created: %s" % (name, json.dumps(res)[:300]))
        return folders[0]

    def rename(self, item, new_name):
        """Rename a file or folder (item needs drivewsid + current etag)."""
        body = {"drivewsid": item["drivewsid"], "etag": item["etag"]}
        if item.get("type") == "FILE":
            base, dot, ext = new_name.rpartition(".")
            body.update(name=base if dot else new_name, extension=ext if dot else "")
        else:
            body["name"] = new_name
        return self._post(self._drivews + "/renameItems", {"items": [body]})

    def move(self, item, dest_drivewsid):
        return self._post(self._drivews + "/moveItems", {"destinationDrivewsId": dest_drivewsid, "items": [
            {"drivewsid": item["drivewsid"], "etag": item["etag"], "clientId": item["drivewsid"]}]})

    def trash(self, items):
        """Move files/folders to iCloud's "Recently Deleted" (restorable for
        30 days). Never a permanent delete."""
        if not items:
            return None
        return self._post(self._drivews + "/moveItemsToTrash", {"items": [
            {"drivewsid": it["drivewsid"], "etag": it["etag"], "clientId": it["drivewsid"]} for it in items]})

    def upload(self, path, folder_docwsid, name, doc_id=None, allow_conflict=False):
        """Upload a local file into a folder.

        doc_id = an existing file's docwsid replaces that file (same file and
        id in iCloud, probed); without it a new file is created, and
        allow_conflict=False makes a name clash fail instead of creating
        "name 2". The body is streamed, so file size does not matter.
        """
        import mimetypes
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        r = self._post("%s/ws/%s/upload/web" % (self._docws, ZONE),
                       {"filename": name, "type": "FILE", "content_type": ctype, "size": size})
        new_id, url = r[0]["document_id"], r[0]["url"]
        body = _MultipartFile(path, name, ctype)
        try:
            up = self._session.post(url, data=body, headers={"Content-Type": body.content_type},
                                    timeout=(15, 600))
        finally:
            body.close()
        if up.status_code >= 400:
            raise DriveError("Upload of %s failed: HTTP %d %s" % (name, up.status_code, up.text[:200]))
        sf = up.json()["singleFile"]
        mtime = int(os.path.getmtime(path) * 1000)
        return self._write("%s/ws/%s/update/documents" % (self._docws, ZONE), {
            "data": {"signature": sf["fileChecksum"], "wrapping_key": sf["wrappingKey"],
                     "reference_signature": sf["referenceChecksum"], "size": sf["size"],
                     "receipt": sf["receipt"]},
            "command": "add_file", "create_short_guid": True,
            "document_id": doc_id or new_id,
            "path": {"starting_document_id": folder_docwsid, "path": name},
            "allow_conflict": allow_conflict,
            "file_flags": {"is_writable": True, "is_executable": False, "is_hidden": False},
            "mtime": mtime, "btime": mtime})


class _MultipartFile:
    """multipart/form-data body that reads the file while it is sent.

    requests streams any body with __iter__ and takes Content-Length from
    __len__; its own files= would build the whole body in memory first.
    """

    def __init__(self, path, name, ctype):
        import uuid
        boundary = uuid.uuid4().hex
        safe = name.replace('"', "%22").replace("\r", "").replace("\n", "")
        self._head = ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
                      'Content-Type: %s\r\n\r\n' % (boundary, safe, safe, ctype)).encode("utf-8")
        self._tail = ("\r\n--%s--\r\n" % boundary).encode()
        self._size = os.path.getsize(path)
        self._file = open(path, "rb")
        self.content_type = "multipart/form-data; boundary=%s" % boundary

    def __len__(self):
        return len(self._head) + self._size + len(self._tail)

    def __iter__(self):
        yield self._head
        while True:
            chunk = self._file.read(_CHUNK)
            if not chunk:
                break
            yield chunk
        yield self._tail

    def close(self):
        self._file.close()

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
_CHUNK = 1024 * 1024


class DriveError(Exception):
    pass


class TokenExpired(DriveError):
    """The stored syncToken is no longer accepted — a full scan is needed."""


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
        r = self._session.post(url, params=self._params, data=json.dumps(body), timeout=(15, 120))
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
        ids = list(ids)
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
        zone = {"zoneID": {"zoneName": ZONE}, "syncToken": token}
        if limit:
            zone["resultsLimit"] = limit
        r = self._session.post(self._ck + "/changes/zone", params=self._params,
                               data=json.dumps({"zones": [zone]}), timeout=(15, 120))
        z = (r.json().get("zones") or [{}])[0]
        code = z.get("serverErrorCode")
        if code:
            if code in ("CHANGE_TOKEN_EXPIRED", "BAD_REQUEST", "ZONE_NOT_FOUND"):
                raise TokenExpired("%s: %s" % (code, z.get("reason", "")))
            raise DriveError("Change feed: %s %s" % (code, z.get("reason", "")))
        return z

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

    def _download_url(self, item):
        r = self._session.get("%s/ws/%s/download/by_id" % (self._docws, item.get("zone") or ZONE),
                              params=dict(self._params, document_id=item["docwsid"]), timeout=(15, 60))
        data = r.json()
        # iWork documents come as package (a ZIP whose size differs from
        # the listed one)
        tok = data.get("data_token") or data.get("package_token")
        if not tok or not tok.get("url"):
            raise DriveError("No download URL for %s" % full_name(item))
        return tok["url"], "package_token" in data and "data_token" not in data

    def download(self, item, part_path, should_stop=None, on_bytes=None):
        """Download item into part_path, resuming an existing part.

        Returns True if it is a package (size not checkable). Raises
        DownloadStopped when should_stop() becomes true mid-stream.
        """
        url, package = self._download_url(item)
        expected = None if package else item.get("size")
        for attempt in range(4):
            have = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            if package:
                have = 0  # generated ZIP: no stable byte ranges
            if expected is not None and have == expected:
                return package
            headers = {"Range": "bytes=%d-" % have} if have else {}
            try:
                r = self._dl.get(url, headers=headers, stream=True, timeout=(15, 60))
                if r.status_code in (403, 410):
                    url, package = self._download_url(item)  # signed URL expired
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
            except DownloadStopped:
                raise
            except (requests.RequestException, DriveError) as e:
                if attempt == 3:
                    raise DriveError("Download of %s failed: %s" % (full_name(item), e))
                LOGGER.info("Download of %s interrupted (%s), resuming", full_name(item), e)
                time.sleep(2 + attempt * 3)
        raise DriveError("Download of %s failed" % full_name(item))

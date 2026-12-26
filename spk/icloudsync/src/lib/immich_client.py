"""
Immich API client (server v3).

Only what iCloud Sync needs. The API key travels in the x-api-key
header and is never logged; error messages carry the HTTP status, not the
response body.
"""
import datetime
import hashlib
import io
import logging
import os
import time
import urllib.parse

import requests
from urllib3.filepost import encode_multipart_formdata

LOGGER = logging.getLogger(__name__)

SUPPORTED_MAJOR = 3
SECRET_LABEL = "immich_api_key"
_TIMEOUT = 20
# Videos can be several GB: connect fast, but give the transfer time
_UPLOAD_TIMEOUT = (20, 1800)

# API-key permissions each mode needs ("all" covers everything)
MODE_PERMISSIONS = {
    "scan": ("library.read", "library.update"),
    "upload": ("asset.upload", "asset.read", "asset.update", "album.read",
               "album.create", "albumAsset.create"),
}


class ImmichError(Exception):
    """kind: connection | auth | permission | not_found | server | invalid"""

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def normalize_url(url):
    """Base URL without trailing slash or /api. Raises ImmichError."""
    url = (url or "").strip().rstrip("/")
    if url.endswith("/api"):
        url = url[:-4]
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ImmichError("invalid", "Immich URL must start with http:// or https://")
    return url


class _Session(requests.Session):
    """On a redirect to another server, requests only drops the headers it
    knows (Authorization). The API key must not go there either."""

    def rebuild_auth(self, prepared_request, response):
        super().rebuild_auth(prepared_request, response)
        if self.should_strip_auth(response.request.url, prepared_request.url):
            prepared_request.headers.pop("x-api-key", None)


class _FileForm:
    """A multipart form with one file, read from disk while it is sent.

    requests' own files= loads the whole file into memory, twice. That is
    too much for videos of several GB.
    """

    def __init__(self, fields, name, filename, f):
        body, self.content_type = encode_multipart_formdata(
            list(fields.items()) + [(name, (filename, b"", "application/octet-stream"))])
        boundary = self.content_type.partition("boundary=")[2]
        tail = ("\r\n--%s--\r\n" % boundary).encode("latin-1")
        size = os.fstat(f.fileno()).st_size
        self._parts = [io.BytesIO(body[:-len(tail)]), f, io.BytesIO(tail)]
        self._len = len(body) + size

    def __len__(self):
        return self._len

    def __iter__(self):
        return iter(lambda: self.read(1024 * 1024), b"")

    def read(self, size=-1):
        while self._parts:
            data = self._parts[0].read(size)
            if data:
                return data
            self._parts.pop(0)
        return b""


class ImmichClient:
    # Seconds to wait before each new attempt when the connection fails;
    # nobody waits for the connection test in the settings
    retry_waits = ()

    def __init__(self, url, api_key, timeout=_TIMEOUT):
        self.base = normalize_url(url) + "/api"
        if not api_key:
            raise ImmichError("auth", "No Immich API key configured")
        self.session = _Session()
        self.session.headers.update({"x-api-key": api_key, "Accept": "application/json"})
        self.timeout = timeout

    def pause(self, seconds):
        """Wait before a new attempt. False: give up instead."""
        time.sleep(seconds)
        return True

    def _request(self, method, path, **kwargs):
        for wait in self.retry_waits:
            try:
                return self._request_once(method, path, **kwargs)
            except ImmichError as e:
                if e.kind != "connection" or not self.pause(wait):
                    raise
                LOGGER.info("Immich: %s — trying again", e)
        return self._request_once(method, path, **kwargs)

    def _request_once(self, method, path, upload=None, **kwargs):
        """upload: (path, filename, form fields) of a file to send."""
        if upload:
            local_path, filename, fields = upload
            with open(local_path, "rb") as f:
                form = _FileForm(fields, "assetData", filename, f)
                headers = dict(kwargs.pop("headers", {}), **{"Content-Type": form.content_type})
                return self._request_once(method, path, data=form, headers=headers, **kwargs)
        try:
            kwargs.setdefault("timeout", self.timeout)
            r = self.session.request(method, self.base + path, **kwargs)
        except requests.exceptions.SSLError as e:
            raise ImmichError("connection", "TLS error: %s" % e)
        except requests.exceptions.RequestException as e:
            raise ImmichError("connection", "Immich not reachable (%s)" % type(e).__name__)
        if r.status_code == 401:
            raise ImmichError("auth", "Immich rejected the API key (HTTP 401)")
        if r.status_code == 403:
            raise ImmichError("permission", "API key lacks a permission or admin rights (HTTP 403)")
        if r.status_code == 404:
            raise ImmichError("not_found", "Not found on the Immich server (HTTP 404): %s" % path)
        if r.status_code in (502, 503, 504):
            # A proxy in front of Immich, or Immich while it starts
            raise ImmichError("connection", "Immich not available (HTTP %d)" % r.status_code)
        if r.status_code >= 400:
            raise ImmichError("server", "Immich answered HTTP %d for %s" % (r.status_code, path))
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            raise ImmichError("server", "Unexpected answer from %s — is this an Immich server?" % path)

    def server_version(self):
        v = self._request("GET", "/server/version")
        return "%s.%s.%s" % (v.get("major"), v.get("minor"), v.get("patch")), v.get("major")

    def me(self):
        return self._request("GET", "/users/me")

    def api_key_permissions(self):
        return (self._request("GET", "/api-keys/me") or {}).get("permissions") or []

    def libraries(self):
        return self._request("GET", "/libraries") or []

    def scan_library(self, library_id):
        self._request("POST", "/libraries/%s/scan" % urllib.parse.quote(library_id, safe=""))

    def bulk_upload_check(self, items):
        """items: [(id, sha1_hex)] -> {id: (action, asset_id, reason)}"""
        data = self._request("POST", "/assets/bulk-upload-check", json={
            "assets": [{"id": i, "checksum": c} for i, c in items]})
        return {r.get("id"): (r.get("action"), r.get("assetId"), r.get("reason"))
                for r in (data or {}).get("results", [])}

    def upload(self, path, filename, created_ms, sha1, live_video_id=None):
        """Upload one file. Returns (asset_id, status) — status "created"
        or "duplicate" (Immich already had a file with this checksum)."""
        when = _iso(created_ms) if created_ms else _iso(os.path.getmtime(path) * 1000)
        fields = {"fileCreatedAt": when, "fileModifiedAt": when, "filename": filename}
        if live_video_id:
            fields["livePhotoVideoId"] = live_video_id
        # Sending it again is safe: Immich knows the file by its checksum
        data = self._request(
            "POST", "/assets", upload=(path, filename, fields),
            headers={"x-immich-checksum": sha1}, timeout=_UPLOAD_TIMEOUT)
        return data.get("id"), data.get("status")

    def set_favorite(self, asset_ids):
        self._request("PUT", "/assets", json={"ids": list(asset_ids), "isFavorite": True})

    def asset_location(self, asset_id):
        """(metadata_extracted, lat, lon) — lat/lon None when Immich has none."""
        a = self._request("GET", "/assets/%s" % urllib.parse.quote(asset_id, safe="")) or {}
        exif = a.get("exifInfo") or {}
        return bool(exif.get("fileSizeInByte")), exif.get("latitude"), exif.get("longitude")

    def set_location(self, asset_id, lat, lon):
        self._request("PUT", "/assets/%s" % urllib.parse.quote(asset_id, safe=""),
                      json={"latitude": lat, "longitude": lon})

    def find_album(self, name):
        """Id of an owned album with exactly this name, or None."""
        albums = self._request("GET", "/albums", params={"name": name, "isOwned": "true"}) or []
        albums = [a for a in albums if a.get("albumName") == name]
        return albums[0]["id"] if albums else None

    def create_album(self, name):
        # Only once: a second attempt could create the album twice
        return self._request_once("POST", "/albums", json={"albumName": name})["id"]

    def add_to_album(self, album_id, asset_ids):
        """Add assets; ones already in the album are reported as errors by
        Immich and simply ignored. Raises not_found if the album is gone."""
        self._request("PUT", "/albums/%s/assets" % urllib.parse.quote(album_id, safe=""),
                      json={"ids": list(asset_ids)})


def _iso(ms):
    return datetime.datetime.fromtimestamp(ms / 1000.0, datetime.timezone.utc).isoformat()


def sha1_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check(url, api_key, mode="scan"):
    """Connection test. Returns info for the UI, raises ImmichError."""
    client = ImmichClient(url, api_key)
    version, major = client.server_version()
    user = client.me() or {}
    perms = client.api_key_permissions()
    info = {
        "version": version,
        "user": user.get("name") or user.get("email") or "",
        "email": user.get("email") or "",
        "is_admin": bool(user.get("isAdmin")),
        "warnings": [],
        "libraries": [],
    }
    if major != SUPPORTED_MAJOR:
        info["warnings"].append(
            "Immich %s is not tested with this app (expected %d.x)." % (version, SUPPORTED_MAJOR))
    needed = MODE_PERMISSIONS.get(mode, ())
    if "all" not in perms:
        missing = [p for p in needed if p not in perms]
        if missing:
            info["warnings"].append("API key lacks permission: %s" % ", ".join(missing))
    if not info["is_admin"]:
        if mode == "scan":
            info["warnings"].append("Library scans need an API key of an Immich admin.")
    else:
        try:
            info["libraries"] = [
                {"id": lib.get("id"), "name": lib.get("name") or "",
                 "paths": lib.get("importPaths") or []}
                for lib in client.libraries()
            ]
        except ImmichError as e:
            info["warnings"].append(str(e))
    return info

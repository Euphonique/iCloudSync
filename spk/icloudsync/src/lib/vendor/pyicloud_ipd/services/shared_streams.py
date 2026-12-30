"""Classic Shared Albums (photo streams shared with other people).

They are not in CloudKit but behind a web service of their own. It keeps
reduced copies only (photos with about 2048 px, videos with 720p), and the
records differ from those of the library in some fields. normalized() turns
them into what PhotoAsset and LiveVideoAsset expect.
"""
import base64
import json
import os
import re
import urllib.parse

from urllib3.util import parse_url

from pyicloud_ipd.exceptions import PyiCloudAPIResponseException
from pyicloud_ipd.services.photos import PhotoAlbum, PhotoAsset, _decode_b64_name

PAGE = 100  # photos per request, about 8 s; 500 run into the timeout

# File type -> extensions that fit. The first one replaces a wrong one: names
# keep the original's extension (.HEIC, .DNG), the copy is mostly a JPEG.
_EXTENSIONS = {
    "public.jpeg": (".JPG", ".jpeg", ".jpe"),
    "public.heic": (".HEIC",),
    "public.heif": (".HEIF", ".heic"),
    "public.png": (".PNG",),
    "com.compuserve.gif": (".GIF",),
    "public.tiff": (".TIF", ".tiff"),
    "public.mpeg-4": (".MP4", ".m4v"),
    "com.apple.m4v-video": (".M4V", ".mp4"),
    "com.apple.quicktime-movie": (".MOV", ".qt"),
}


def _apple_url(url):
    """The address an album is read from, as Apple's list gives it. The
    signed-in session goes there, so only to Apple over HTTPS."""
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
        # requests finds the host with urllib3, which reads some addresses
        # differently ("https://other\.icloud.com"): both have to see the
        # same one, and nothing the two could disagree about is let in
        ok = (parsed.scheme == "https"
              and not re.search(r"[\\\s\x00-\x1f\x7f]", url)
              and "@" not in parsed.netloc
              and parsed.port in (None, 443)
              and (parse_url(url).host or "").lower() == host
              # China accounts have their data below icloud.com.cn
              and any(host == d or host.endswith("." + d) for d in ("icloud.com", "icloud.com.cn")))
    except Exception:  # not an address at all
        host, ok = "", False
    if not ok:
        raise PyiCloudAPIResponseException("Shared album at an unexpected address: %s" % host)
    return url


def _value(record, field):
    return ((record or {}).get("fields", {}).get(field) or {}).get("value")


def _file_name(name, file_type, record_name):
    name = name or "IMG_" + re.sub(r"[^0-9A-Za-z]", "", record_name)[:8]
    fitting = _EXTENSIONS.get(file_type)
    base, ext = os.path.splitext(name)
    if not fitting or ext.lower() in [e.lower() for e in fitting]:
        return name
    # "Trip 12.5" has no extension, although it looks like one
    return (base if re.fullmatch(r"\.[A-Za-z][0-9A-Za-z]{1,4}", ext) else name) + fitting[0]


def normalized(master, asset, position):
    """(master, asset) with the fields a library record has.

    position: place in the album, needed for a new download link.
    """
    fields = dict(master.get("fields", {}))
    for key in [k for k in fields if k.endswith("Res")]:
        # The size within the resource is always 0
        size = _value(master, key[:-3] + "FileSize")
        if size and isinstance(_value(master, key), dict):
            fields[key] = dict(fields[key], value=dict(fields[key]["value"], size=size))
    if "resJPEGThumbRes" not in fields and "resJPEGMedRes" in fields:
        fields["resJPEGThumbRes"] = fields["resJPEGMedRes"]  # videos
    file_type = _value(master, "resOriginalFileType")
    if file_type:
        fields["itemType"] = {"value": file_type}
    name = _file_name(_decode_b64_name(_value(master, "filenameEnc")), file_type,
                      master.get("recordName", ""))
    fields["filenameEnc"] = {"value": base64.b64encode(name.encode("utf-8")).decode("ascii")}

    asset_fields = dict(asset.get("fields", {}))
    created = _value(master, "originalCreationDate")
    if created and "assetDate" not in asset_fields:
        asset_fields["assetDate"] = {"value": created}
    return (dict(master, fields=fields, position=position),
            dict(asset, fields=asset_fields))


class SharedStreamAlbum(PhotoAlbum):
    """A classic Shared Album. Can be read from any place, but only forwards."""

    sequential = True

    def __init__(self, service, info):
        attributes = info.get("attributes") or {}
        super().__init__(service, attributes.get("name") or info["albumguid"],
                         record_name=info["albumguid"], album_type="shared")
        self._location = _apple_url(info["albumlocation"])
        self._ctag = info.get("albumctag", "")

    def _ask(self, command, **body):
        # The session renews itself and raises on an error answer
        response = self.service.session.post(
            self._location + command,
            params=self.service.params,
            data=json.dumps(dict(body, albumguid=self.record_name)),
            headers={"Content-Type": "text/plain"},
        )
        data = response.json()
        return data if isinstance(data, dict) else {}

    @property
    def photo_count(self):
        """Number of posts. A photo can be posted more than once."""
        if self._photo_count is None:
            count = self._ask("webgetassetcount").get("albumassetcount")
            if count is None:
                raise PyiCloudAPIResponseException("Shared album: no photo count in the answer")
            self._photo_count = int(count)
        return self._photo_count

    def _page(self, offset, end):
        """One photo per post from offset up to, not including, end.

        Raises if Apple did not answer properly: an error must not look like
        the end of the album.
        """
        data = self._ask("webgetassets", albumctag=self._ctag, offset=str(offset), limit=str(end))
        if "records" not in data:
            raise PyiCloudAPIResponseException("Shared album page not readable: no records in the answer")
        masters = {r.get("recordName"): r for r in data["records"] if r.get("recordType") == "CPLMaster"}
        photos = []
        for asset in data["records"]:
            if asset.get("recordType") != "CPLAsset":
                continue
            ref = (_value(asset, "masterRef") or {}).get("recordName") or asset.get("recordName")
            # Without its file record the post still counts, or the place of
            # the following ones would be wrong. It has no link then.
            photos.append(PhotoAsset(*normalized(
                masters.get(ref) or {"recordName": ref}, asset, offset + len(photos))))
        return photos

    def photos(self, limit=200, offset=0, direction="ASCENDING"):
        if direction == "DESCENDING":  # offset 0 is the newest one
            end = self.photo_count - offset
            start = max(0, end - limit)
            return self.photos(end - start, start)[::-1] if end > 0 else []
        result = []
        while len(result) < limit:
            start = offset + len(result)
            asked = min(PAGE, limit - len(result))
            page = self._page(start, start + asked)
            result.extend(page)
            if len(page) < asked:
                break
        return result

    def refresh_urls(self, photos):
        """Read the pages the photos came from again.

        A photo that moved because the album changed gets no new link; the
        next sync brings it.
        """
        wanted = {}
        for photo in photos:
            place = photo._master.get("position", 0)
            wanted.setdefault(place - place % PAGE, {}).setdefault(photo.id, []).append(photo)
        result = {}
        for start, by_id in wanted.items():
            for fresh in self._page(start, start + PAGE):
                if fresh.id in by_id and fresh.original_url:
                    for photo in by_id[fresh.id]:
                        photo._master = fresh._master
                    result[fresh.id] = fresh.original_url
        return result


def stream_albums(service, url):
    """All classic Shared Albums, own and subscribed ones. Raises on errors."""
    response = service.session.post(
        "%s/%s/sharedstreams/webgetalbumslist" % (url, service.params["dsid"]),
        params=service.params,
        data="{}",
        headers={"Content-Type": "text/plain"},
    )
    data = response.json()
    if not isinstance(data, dict) or "albums" not in data:
        raise PyiCloudAPIResponseException("Shared albums not readable: no albums in the answer")
    return [SharedStreamAlbum(service, info) for info in data["albums"]]

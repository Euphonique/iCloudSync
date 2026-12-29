"""PhotosService — iCloud Photos via CloudKit API."""
import base64
import json
import logging
import os
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

from requests import Session as _RawSession

from pyicloud_ipd.exceptions import PyiCloudAPIResponseException

LOGGER = logging.getLogger(__name__)

# Smart album filter values: (query_filter for photos, count_key for HyperionIndexCountLookup)
# Apple uses UPPERCASE for photo queries but mixed-case for count queries
SMART_FOLDERS = {
    "Favorites": ("FAVORITE", "Favorite"),
    "Videos": ("VIDEO", "Video"),
    "Screenshots": ("SCREENSHOT", "Screenshot"),
    "Live": ("LIVE", "Live"),
    "Panoramas": ("PANORAMA", "Panorama"),
    "Time-lapse": ("TIMELAPSE", "Time-lapse"),
    "Slo-mo": ("SLOMO", "Slo-mo"),
}


def _decode_b64_name(raw):
    """Decode a base64-encoded name from CloudKit, handling missing padding
    and non-UTF-8 data. Returns the decoded string or the raw value."""
    if not raw:
        return ""
    try:
        padded = raw + "=" * (-len(raw) % 4)
        name = base64.b64decode(padded).decode("utf-8")
        return unicodedata.normalize("NFC", name)
    except Exception:
        return raw


_ROOT_FOLDER_NAMES = ("----Root-Folder----", "----Project-Root-Folder----")


def album_key(name, parent_folder=None):
    """Unique key of a user album/folder: its full folder path.

    Albums used to be keyed by display name alone, so same-named items in
    different folders (e.g. a "2012" folder under several parents)
    overwrote each other (#81). Top-level albums keep their plain name.
    """
    return (parent_folder + "/" + name) if parent_folder else name


def _record_created(record):
    """CloudKit creation timestamp (ms) of a record, 0 if unknown."""
    try:
        return int((record.get("created") or {}).get("timestamp") or 0)
    except (TypeError, ValueError):
        return 0


def _unique_sibling_names(items):
    """Make album names unique within their parent folder.

    `items` is a list of (recordName, name, parentId, created). Returns
    {recordName: unique_name}. The oldest album keeps its name, later ones
    get " (2)", " (3)", … — like a file manager. Names are compared
    case-insensitively because the albums become directories, which SMB
    clients treat case-insensitively.
    """
    groups = {}
    for rn, name, parent_rn, created in items:
        groups.setdefault(parent_rn or "", []).append((created, rn, name))
    result = {}
    for siblings in groups.values():
        siblings.sort()
        taken = set(name.casefold() for _, _, name in siblings)
        seen = set()
        for _, rn, name in siblings:
            if name.casefold() not in seen:
                seen.add(name.casefold())
                result[rn] = name
                continue
            n = 2
            while ("%s (%d)" % (name, n)).casefold() in taken:
                n += 1
            unique = "%s (%d)" % (name, n)
            taken.add(unique.casefold())
            result[rn] = unique
    return result


def _build_parent_paths(parsed_records):
    """Build a dict mapping recordName → parent_folder path.

    `parsed_records` is a list of (recordName, name, is_folder, parentId)
    tuples from the initial CPLAlbumByPositionLive query.
    """
    rn_to_name = {rn: name for rn, name, _, _ in parsed_records}
    rn_to_parent = {rn: parent_rn for rn, _, _, parent_rn in parsed_records}

    cache = {}

    def _resolve(parent_rn, seen=None):
        if not parent_rn or parent_rn in _ROOT_FOLDER_NAMES:
            return ""
        if parent_rn in cache:
            return cache[parent_rn]
        if seen is None:
            seen = set()
        if parent_rn in seen:
            return ""
        seen.add(parent_rn)
        parent_name = rn_to_name.get(parent_rn)
        if not parent_name:
            return ""
        grandparent_rn = rn_to_parent.get(parent_rn, "")
        grandparent_path = _resolve(grandparent_rn, seen)
        result = (grandparent_path + "/" + parent_name) if grandparent_path else parent_name
        cache[parent_rn] = result
        return result

    return {rn: _resolve(parent_rn) for rn, _, _, parent_rn in parsed_records}


class PhotoAlbum:
    """Represents an iCloud Photos album."""

    def __init__(self, service, name, record_name=None, album_type="user",
                 smart_filter=None, smart_count_key=None,
                 list_type=None, obj_type=None, zone_id=None,
                 parent_folder=None):
        self.service = service
        self.name = name
        self.record_name = record_name
        self.album_type = album_type  # "all", "user", "smart", "shared", "folder"
        self.smart_filter = smart_filter
        self._photo_count = None
        self.zone_id = zone_id
        self.parent_folder = parent_folder
        # Personal album: [(asset, master)] record names of its photos in the
        # Shared Library, which Apple's album query leaves out. Set from
        # outside (see album_relations.py). They come first in photos().
        self.shared_assets = []
        self._shared_ids = set()  # those handed out, by the id of their record
        self.shared_gone = set()  # assets of them that turned out to be deleted or hidden

        if album_type == "all":
            self.list_type = "CPLAssetAndMasterByAssetDateWithoutHiddenOrDeleted"
            self.obj_type = "CPLAssetByAssetDateWithoutHiddenOrDeleted"
        elif album_type == "smart":
            self.list_type = "CPLAssetAndMasterInSmartAlbumByAssetDate"
            self.obj_type = "CPLAssetInSmartAlbumByAssetDate:%s" % (smart_count_key or smart_filter)
        elif album_type == "burst":
            self.list_type = "CPLBurstStackAssetAndMasterByAssetDate"
            self.obj_type = "CPLAssetBurstStackAssetByAssetDate"
        elif album_type == "user":
            self.list_type = "CPLContainerRelationLiveByAssetDate"
            self.obj_type = "CPLContainerRelationNotDeletedByAssetDate:%s" % record_name
        elif album_type == "shared":
            self.list_type = "CPLAssetAndMasterByAssetDate"
            self.obj_type = "CPLAssetByAssetDate"
        else:
            self.list_type = list_type
            self.obj_type = obj_type

    @property
    def _is_shared_library(self):
        return (self.zone_id or {}).get("zoneName", "").startswith("SharedSync-")

    @property
    def _uses_shared_db(self):
        return self._is_shared_library and getattr(self.service, '_shared_library_uses_shared_db', False)

    @property
    def sequential(self):
        """True if the photos can only be read page by page from the start.

        The shared database knows no ranks: photos() has to be called with
        ASCENDING and rising offsets, everything else reads the whole list.
        """
        return self.album_type == "shared" or self._uses_shared_db

    @property
    def photo_count(self):
        if self._photo_count is None:
            if self.album_type == "folder":
                self._photo_count = 0
            elif self.sequential:
                self._photo_count = self.service._get_shared_album_count(self)
            else:
                self._photo_count = self.service._get_album_count(self.obj_type, zone_id=self.zone_id)
        return self._photo_count + len(self.shared_assets)

    @property
    def primary_count(self):
        """Apple's count, without the photos of the Shared Library."""
        return self.photo_count - len(self.shared_assets)

    def photos(self, limit=200, offset=0, direction="ASCENDING"):
        """Fetch photos in this album."""
        if self.list_type is None:
            # Folder containers have no list record type — a query would
            # send "recordType": null and Apple rejects it with
            # BadRequestException: missing required field 'recordType'.
            return []
        if self.sequential:
            return self.service._get_shared_album_photos(self, limit=limit, offset=offset, direction=direction)
        shared = len(self.shared_assets)
        if not shared:
            return self.service._get_album_photos(self, limit=limit, offset=offset, direction=direction)
        down = direction == "DESCENDING"
        result = []
        if offset >= shared:
            result = self.service._get_album_photos(self, limit=limit, offset=offset - shared, direction=direction)
            if result or not down:
                return result
            offset = shared - 1
        # Photos deleted in the meantime are left out: go on until there are some
        while not result and 0 <= offset < shared:
            if down:
                start = max(0, offset - limit + 1)
                pairs, offset = self.shared_assets[start:offset + 1][::-1], start - 1
            else:
                pairs, offset = self.shared_assets[offset:offset + limit], offset + limit
            result = self.service.get_shared_library_assets(pairs)
            self.shared_gone.update({asset for asset, _master in pairs}
                                    - {photo._asset["recordName"] for photo in result})
        for photo in result:
            self._shared_ids.update((photo.id, photo._asset["recordName"]))
        if not result and not down:
            return self.service._get_album_photos(self, limit=limit, offset=0, direction=direction)
        return result

    def refresh_urls(self, photos):
        """New download links: {photo.id: url}, see batch_refresh_photo_urls."""
        shared = [p for p in photos if p.id in self._shared_ids]
        urls = {}
        if shared:
            urls = self.service.batch_refresh_photo_urls(shared, zone_id=self.service._detect_shared_library_zone())
            photos = [p for p in photos if p.id not in self._shared_ids]
        if photos or not shared:
            urls.update(self.service.batch_refresh_photo_urls(photos, zone_id=self.zone_id))
        return urls

    def __repr__(self):
        return "<PhotoAlbum: %s>" % self.name


class PhotoAsset:
    """Represents a single photo/video asset."""

    def __init__(self, master_record, asset_record=None):
        self._master = master_record
        self._asset = asset_record
        self._parse()

    def _parse(self):
        m = self._master.get("fields", {})
        a = self._asset.get("fields", {}) if self._asset else {}

        # Filename
        raw = m.get("filenameEnc", {}).get("value", "")
        self.filename = _decode_b64_name(raw) or raw

        # Dates
        self.created = a.get("assetDate", {}).get("value", 0)
        self.added = a.get("addedDate", {}).get("value", 0)

        # Type
        self.item_type = m.get("itemType", {}).get("value", "public.jpeg")
        self.is_video = "movie" in self.item_type or "video" in self.item_type

        # Dimensions
        self.width = m.get("resOriginalWidth", {}).get("value", 0)
        self.height = m.get("resOriginalHeight", {}).get("value", 0)

        # Size and checksum from original resource
        res = m.get("resOriginalRes", {}).get("value", {})
        self.size = res.get("size", 0)
        self.checksum = res.get("fileChecksum", "")

        # Record name for identification
        self.id = self._master.get("recordName", "")
        # Key for the local sync manifest (Live Photo videos get their own)
        self.manifest_id = self.id

        # Live Photo: the motion part is a separate QuickTime resource
        live = m.get("resOriginalVidComplRes", {}).get("value", {})
        self.is_live = bool(live.get("downloadURL")) and not self.is_video

        # RAW+JPEG pair of a camera: the second file is a resource of its own
        self.is_pair = bool(m.get("resOriginalAltRes", {}).get("value", {}).get("downloadURL"))

        # Edited in the Photos app: Apple keeps the result as a separate
        # resource of the asset record, the original stays in the master
        edited = a.get(self._edited_prefix + "Res", {}).get("value", {})
        self.is_edited = bool(edited.get("downloadURL"))

        self.is_favorite = bool(a.get("isFavorite", {}).get("value"))

    @property
    def _edited_prefix(self):
        """Fields of the edited version.

        An edited video also has a still under the name for photos, and
        is_video misses the type public.mpeg-4. So a full-size video counts,
        unless it belongs to a Live Photo.
        """
        video = self.is_video or (
            "resVidFullRes" in (self._asset or {}).get("fields", {})
            and "resOriginalVidComplRes" not in self._master.get("fields", {}))
        return "resVidFull" if video else "resJPEGFull"

    @property
    def location(self):
        """(lat, lon) as shown in Photos, or None.

        locationEnc is a base64 binary plist with lat/lon/alt — not
        encrypted despite the name. Classic Shared Albums have a text like
        "+12.5000+045.2500+519.000/" instead.
        """
        text = ((self._asset or {}).get("fields", {}).get("locationISO6709Enc") or {}).get("value")
        if text:
            m = re.match(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", _decode_b64_name(text))
            return self._valid_location(float(m.group(1)), float(m.group(2))) if m else None
        raw = ((self._asset or {}).get("fields", {}).get("locationEnc") or {}).get("value")
        if not raw:
            return None
        try:
            import plistlib
            loc = plistlib.loads(base64.b64decode(raw))
            lat, lon = float(loc["lat"]), float(loc["lon"])
        except Exception:
            return None
        return self._valid_location(lat, lon)

    @staticmethod
    def _valid_location(lat, lon):
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            return None
        return lat, lon

    @staticmethod
    def _fix_url(url):
        """Replace ${f} placeholder in iCloud download URLs."""
        if url and "${f}" in url:
            return url.replace("${f}", "image.jpg")
        return url

    @property
    def thumb_url(self):
        """URL for JPEG thumbnail."""
        m = self._master.get("fields", {})
        thumb = m.get("resJPEGThumbRes", {}).get("value", {})
        return self._fix_url(thumb.get("downloadURL"))

    @property
    def medium_url(self):
        """URL for medium JPEG."""
        m = self._master.get("fields", {})
        med = m.get("resJPEGMedRes", {}).get("value", {})
        return self._fix_url(med.get("downloadURL"))

    @property
    def original_url(self):
        """URL for original file."""
        m = self._master.get("fields", {})
        orig = m.get("resOriginalRes", {}).get("value", {})
        return self._fix_url(orig.get("downloadURL"))

    def renew(self, record):
        """Take over a freshly fetched record. False if it has no file."""
        res = record.get("fields", {}).get("resOriginalRes", {}).get("value", {})
        if not res.get("downloadURL"):
            return False
        self._master = record
        return True

    def to_dict(self):
        """Serializable dict for JSON responses."""
        return {
            "id": self.id,
            "filename": self.filename,
            "created": self.created,
            "item_type": self.item_type,
            "is_video": self.is_video,
            "width": self.width,
            "height": self.height,
            "size": self.size,
            "checksum": self.checksum,
            "thumb_url": self.thumb_url,
            "medium_url": self.medium_url,
            "original_url": self.original_url,
        }

    def __repr__(self):
        return "<PhotoAsset: %s>" % self.filename


class LiveVideoAsset(PhotoAsset):
    """The video part of a Live Photo (resOriginalVidComplRes).

    Shares the master record (and record id, so URL refreshes look up the
    right record) with its still image, but downloads the .MOV and is
    tracked in the manifest under its own key.
    """

    def _parse(self):
        super()._parse()
        m = self._master.get("fields", {})
        res = m.get("resOriginalVidComplRes", {}).get("value", {})
        self.filename = os.path.splitext(self.filename)[0] + ".MOV"
        self.item_type = "com.apple.quicktime-movie"
        self.is_video = True
        self.is_live = False
        self.size = res.get("size", 0)
        self.checksum = res.get("fileChecksum", "")
        self.manifest_id = self.id + "#live"

    @property
    def original_url(self):
        m = self._master.get("fields", {})
        res = m.get("resOriginalVidComplRes", {}).get("value", {})
        return self._fix_url(res.get("downloadURL"))

    def __repr__(self):
        return "<LiveVideoAsset: %s>" % self.filename


class PairAsset(PhotoAsset):
    """The second file of a RAW+JPEG pair (resOriginalAltRes): the JPEG if
    the RAW is the original, or the other way round.

    Shares the master record with the original, like LiveVideoAsset.
    """

    _EXTENSIONS = {"public.jpeg": ".JPG", "public.heic": ".HEIC", "public.heif": ".HEIF",
                   "public.png": ".PNG", "public.tiff": ".TIF",
                   "com.adobe.raw-image": ".DNG", "com.canon.cr2-raw-image": ".CR2",
                   "com.canon.cr3-raw-image": ".CR3", "com.canon.crw-raw-image": ".CRW",
                   "com.fuji.raw-image": ".RAF", "com.nikon.raw-image": ".NEF",
                   "com.nikon.nrw-raw-image": ".NRW", "com.olympus.raw-image": ".ORF",
                   "com.olympus.or-raw-image": ".ORF", "com.panasonic.rw2-raw-image": ".RW2",
                   "com.pentax.raw-image": ".PEF", "com.sony.arw-raw-image": ".ARW"}

    def _parse(self):
        super()._parse()
        m = self._master.get("fields", {})
        res = m.get("resOriginalAltRes", {}).get("value", {})
        self.item_type = m.get("resOriginalAltFileType", {}).get("value", "")
        self.filename = os.path.splitext(self.filename)[0] + self._EXTENSIONS.get(self.item_type, ".RAW")
        self.width = m.get("resOriginalAltWidth", {}).get("value", 0)
        self.height = m.get("resOriginalAltHeight", {}).get("value", 0)
        self.size = res.get("size", 0)
        self.checksum = res.get("fileChecksum", "")
        self.is_live = False
        self.manifest_id = self.id + "#pair"

    @property
    def original_url(self):
        res = self._master.get("fields", {}).get("resOriginalAltRes", {}).get("value", {})
        return self._fix_url(res.get("downloadURL"))

    def __repr__(self):
        return "<PairAsset: %s>" % self.filename


class EditedAsset(PhotoAsset):
    """The edited version of a photo or video (resJPEGFullRes or
    resVidFullRes of the asset record).

    Its id is the asset record, because that is the record to look up for a
    fresh download URL. The manifest key is based on the photo's own id.
    """

    _EXTENSIONS = {"public.jpeg": ".JPG", "public.heic": ".HEIC",
                   "public.heif": ".HEIF", "public.png": ".PNG",
                   "com.apple.quicktime-movie": ".MOV", "public.mpeg-4": ".MP4"}

    def _parse(self):
        super()._parse()
        self.manifest_id = self.id + "#edited"
        self.id = self._asset.get("recordName", "")
        a = self._asset.get("fields", {})
        prefix = self._edited_prefix
        res = a.get(prefix + "Res", {}).get("value", {})
        self.item_type = a.get(prefix + "FileType", {}).get("value", "")
        self.filename = (os.path.splitext(self.filename)[0] + "_edited"
                         + self._EXTENSIONS.get(self.item_type, ".MOV" if prefix == "resVidFull" else ".JPG"))
        self.width = a.get(prefix + "Width", {}).get("value", 0)
        self.height = a.get(prefix + "Height", {}).get("value", 0)
        self.size = res.get("size", 0)
        self.checksum = res.get("fileChecksum", "")
        self.is_live = False

    @property
    def original_url(self):
        res = self._asset.get("fields", {}).get(self._edited_prefix + "Res", {}).get("value", {})
        return self._fix_url(res.get("downloadURL"))

    def renew(self, record):
        res = record.get("fields", {}).get(self._edited_prefix + "Res", {}).get("value", {})
        if not res.get("downloadURL"):
            return False
        self._asset = record
        self._parse()  # edited again in the meantime: new size and checksum
        return True

    def __repr__(self):
        return "<EditedAsset: %s>" % self.filename


class PhotosService:
    """iCloud Photos service via CloudKit API."""

    DEFAULT_ZONE_NAME = "PrimarySync"
    _shared_db_zones = frozenset()  # Shared Albums of other people

    @property
    def ZONE_ID(self):
        """Zone of the main library, discovered on first use.

        Apple does not name it "PrimarySync" on every account; migrated
        libraries use "PrimarySync1" etc. and the fixed name then fails
        with ZONE_NOT_FOUND (#93).
        """
        if self._primary_zone is None:
            self.refresh_primary_zone()
        return self._primary_zone

    def refresh_primary_zone(self):
        """Query the zone list now (one request), even if already known."""
        data = self._private_zones()
        names = [
            (z.get("zoneID") or {}).get("zoneName", "")
            for z in (data.get("zones", []) if isinstance(data, dict) else [])
            if isinstance(z, dict) and not z.get("deleted")
        ]
        primary = [n for n in names if n.startswith(self.DEFAULT_ZONE_NAME)]
        if self.DEFAULT_ZONE_NAME in primary or not primary:
            name = self.DEFAULT_ZONE_NAME
        else:
            name = sorted(primary)[0]
            LOGGER.info("Main library uses zone %s (zones: %s)", name, names)
        self._primary_zone = {"zoneName": name}
        return self._primary_zone

    def __init__(self, service_root, session, params, shared_streams_url=None):
        self.session = session
        self.params = dict(params)
        self.params.update({
            "remapEnums": "true",
            "getCurrentSyncToken": "true",
        })
        self._service_root = service_root
        self._shared_streams_url = shared_streams_url
        self._service_endpoint = (
            "%s/database/1/com.apple.photos.cloud/production/private"
            % service_root
        )
        self._shared_endpoint = (
            "%s/database/1/com.apple.photos.cloud/production/shared"
            % service_root
        )
        self._primary_zone = None
        self._albums = None
        self._shared_albums = None
        self._shared_library = None
        self._shared_library_zone = None
        self._shared_library_albums = None
        # Display name -> album key, for configs/manifests written before
        # albums were keyed by path. Filled in the same order the old
        # name-keyed dict was, so a name maps to the album that used to win.
        self._legacy_album_keys = {}
        self._legacy_shared_library_album_keys = {}

    def _query(self, payload):
        """Execute a CloudKit records query."""
        url = "%s/records/query" % self._service_endpoint
        response = self.session.post(
            url,
            params=self.params,
            data=json.dumps(payload),
            headers={"Content-Type": "text/plain"},
        )
        data = response.json()
        self._check_cloudkit_adp(data)
        return data

    def _lookup_records(self, record_names, zone_id=None):
        """Fetch records by recordName via CloudKit records/lookup."""
        zid = dict(zone_id or self.ZONE_ID)
        # Someone else's Shared Library or album is only in the shared database; the
        # private one answers ZONE_NOT_FOUND for it
        zone_name = zid.get("zoneName", "")
        shared = (zone_name in self._shared_db_zones
                  or (zone_name.startswith("SharedSync-")
                      and getattr(self, "_shared_library_uses_shared_db", False)))
        url = "%s/records/lookup" % (
            self._shared_endpoint if shared else self._service_endpoint)
        if "ownerRecordName" not in zid:
            zid["ownerRecordName"] = "_defaultOwner"
        payload = {
            "records": [{"recordName": rn} for rn in record_names],
            "zoneID": zid,
        }
        # Don't send getCurrentSyncToken for lookups — Apple rejects it
        # with "syncToken operations supported only in SyncZone" when the
        # session's sync token state is stale (e.g. after re-auth).
        params = {k: v for k, v in self.params.items()
                  if k != "getCurrentSyncToken"}
        response = self.session.post(
            url,
            params=params,
            data=json.dumps(payload),
            headers={"Content-Type": "text/plain"},
        )
        data = response.json()
        self._check_cloudkit_adp(data)
        return data

    def refresh_photo_url(self, photo, zone_id=None):
        """Re-fetch a photo's master record to get fresh download URLs.

        Retries with exponential backoff for transient/server errors.
        Returns a new URL or None if the lookup fails.
        """
        for attempt in range(3):
            try:
                data = self._lookup_records([photo.id], zone_id=zone_id)
                found = False
                server_error = False
                for record in data.get("records", []):
                    if record.get("recordName") != photo.id:
                        continue
                    found = True
                    if record.get("serverErrorCode"):
                        server_error = True
                        LOGGER.warning("Refresh got serverError %s for %s",
                                       record["serverErrorCode"], photo.id)
                        break
                    orig = record.get("fields", {}).get(
                        "resOriginalRes", {}).get("value", {})
                    url = orig.get("downloadURL")
                    if url:
                        photo._master = record
                        return PhotoAsset._fix_url(url)
                if found and not server_error:
                    return None
            except Exception:
                LOGGER.debug("Refresh attempt %d failed for %s",
                             attempt + 1, photo.id)
            if attempt < 2:
                time.sleep(1 + attempt * 2)
        LOGGER.error("Failed to refresh URL for %s after %d attempts",
                     photo.id, 3)
        return None

    _LOOKUP_CHUNK_SIZE = 50
    _LOOKUP_CHUNK_DELAY = 2

    def batch_refresh_photo_urls(self, photos, zone_id=None):
        """Re-fetch the records of multiple photos to get fresh URLs.

        Returns dict of photo.id -> fresh_url for successfully refreshed
        photos. Raises on session/auth errors so the caller can re-auth.
        Splits into small chunks with delays to avoid Apple rate-limiting.
        """
        if not photos:
            return {}
        # A Live Photo's still and video share one record id — refresh the
        # record once and update every object that uses it.
        photo_map = {}
        for p in photos:
            photo_map.setdefault(p.id, []).append(p)
        ids = list(photo_map)
        result = {}
        total_records = 0
        total_server_errors = 0
        total_deleted = 0
        total_no_url = 0
        lookup_broken = False
        for i in range(0, len(ids), self._LOOKUP_CHUNK_SIZE):
            record_names = ids[i:i + self._LOOKUP_CHUNK_SIZE]
            data = self._lookup_records(record_names, zone_id=zone_id)
            records = data.get("records", [])
            total_records += len(records)
            chunk_errors = 0
            for record in records:
                rn = record.get("recordName", "")
                if rn not in photo_map:
                    continue
                err = record.get("serverErrorCode")
                if err:
                    total_server_errors += 1
                    chunk_errors += 1
                    if total_server_errors <= 3:
                        LOGGER.warning(
                            "Refresh: serverErrorCode=%s reason=%s for %s",
                            err, record.get("reason", ""), rn)
                    continue
                fields = record.get("fields", {})
                if fields.get("isDeleted", {}).get("value"):
                    total_deleted += 1
                    continue
                renewed = [obj for obj in photo_map[rn] if obj.renew(record)]
                if renewed:
                    result[rn] = renewed[0].original_url
                else:
                    total_no_url += 1
            if records and chunk_errors == len(records) and not result:
                LOGGER.warning("Lookup returned 100%% server errors — "
                               "aborting remaining refresh chunks")
                lookup_broken = True
                break
            if i + self._LOOKUP_CHUNK_SIZE < len(ids):
                time.sleep(self._LOOKUP_CHUNK_DELAY)
        not_returned = len(ids) - total_records
        if len(ids) > 1:
            LOGGER.info(
                "Batch refresh: requested=%d records_returned=%d "
                "urls_found=%d server_errors=%d deleted=%d "
                "no_url=%d not_returned=%d",
                len(ids), total_records, len(result),
                total_server_errors, total_deleted,
                total_no_url, not_returned)
        return result

    def _batch_query(self, payload):
        """Execute a CloudKit batch query."""
        url = "%s/internal/records/query/batch" % self._service_endpoint
        response = self.session.post(
            url,
            params=self.params,
            data=json.dumps(payload),
            headers={"Content-Type": "text/plain"},
        )
        data = response.json()
        self._check_cloudkit_adp(data)
        return data

    @staticmethod
    def _check_cloudkit_adp(data):
        """Detect CloudKit errors that indicate ADP is blocking access."""
        from pyicloud_ipd.exceptions import PyiCloudADPProtectionException
        if not isinstance(data, dict):
            return
        for record in data.get("records", []):
            reason = record.get("serverErrorCode", "")
            if reason in ("ACCESS_DENIED", "PRIVATE_DB_DISABLED",
                          "ZONE_NOT_FOUND"):
                raise PyiCloudADPProtectionException(reason)

    def check_indexing(self):
        """Check if Photos library indexing is complete."""
        data = self._query({
            "query": {"recordType": "CheckIndexingState"},
            "zoneID": self.ZONE_ID,
        })
        records = data.get("records", [])
        if records:
            state = records[0].get("fields", {}).get("state", {}).get("value")
            return state == "FINISHED"
        return False

    @property
    def full_library(self):
        """Return the whole iCloud Photos library as a dedicated pseudo-album.

        Bypasses the albums dict so a user-created album named "All Photos"
        cannot shadow the built-in whole-library source.
        """
        return PhotoAlbum(self, "All Photos", album_type="all")

    @property
    def albums(self):
        """Returns dict of album key -> PhotoAlbum (see album_key())."""
        if self._albums is not None:
            return self._albums

        self._albums = {}
        self._legacy_album_keys = {}

        # "All Photos" built-in
        self._albums["All Photos"] = PhotoAlbum(
            self, "All Photos", album_type="all"
        )

        # Smart folders
        for name, (query_filter, count_key) in SMART_FOLDERS.items():
            self._albums[name] = PhotoAlbum(
                self, name, album_type="smart",
                smart_filter=query_filter, smart_count_key=count_key,
            )

        # Bursts use dedicated record types instead of a smartAlbum filter
        self._albums["Bursts"] = PhotoAlbum(
            self, "Bursts", album_type="burst"
        )

        # User-created albums and folders.
        # CPLAlbumByPositionLive returns ALL albums including nested ones.
        # We read parentId from each record to build the tree in one pass
        # instead of relying on _fetch_folder_children to overwrite flat
        # entries (which fails silently when the parentId query errors).
        try:
            data = self._query({
                "query": {"recordType": "CPLAlbumByPositionLive"},
                "zoneID": self.ZONE_ID,
                "resultsLimit": 500,
            })
            parsed = self._parse_album_records(data.get("records", []))
            parent_paths = _build_parent_paths(
                [(rn, name, is_folder, parent_rn)
                 for rn, _, name, is_folder, parent_rn in parsed])
            folders = []
            for rn, raw_name, name, is_folder, parent_rn in parsed:
                parent_path = parent_paths.get(rn, "")
                key = album_key(name, parent_path)
                self._albums[key] = PhotoAlbum(
                    self, name, record_name=rn,
                    album_type="folder" if is_folder else "user",
                    parent_folder=parent_path or None,
                )
                self._legacy_album_keys[raw_name] = key
                if is_folder:
                    folders.append((rn, key))

            # Fetch children that weren't in the initial bulk query
            # (some CloudKit zones only return root-level items).
            self._fetch_folder_children(
                folders, self._albums, self.ZONE_ID, self._query,
                self._legacy_album_keys)
        except Exception:
            LOGGER.exception("Failed to fetch user albums")
            # Incomplete — the one-time selection migration must not run
            self._legacy_album_keys = None

        return self._albums

    @staticmethod
    def _parse_album_records(records):
        """Parse CPLAlbumByPositionLive records into
        (recordName, raw_name, unique_name, is_folder, parentId) tuples,
        skipping root and deleted records. unique_name is the display name
        made unique among its siblings (see _unique_sibling_names)."""
        parsed = []
        for record in records:
            rn = record.get("recordName", "")
            if rn in _ROOT_FOLDER_NAMES:
                continue
            fields = record.get("fields", {})
            if fields.get("isDeleted", {}).get("value"):
                continue
            name = _decode_b64_name(
                fields.get("albumNameEnc", {}).get("value", ""))
            if not name:
                name = fields.get("albumName", {}).get("value", "")
            if not name:
                continue
            is_folder = fields.get("albumType", {}).get("value", 0) == 3
            parent_rn = fields.get("parentId", {}).get("value") or ""
            if parent_rn in _ROOT_FOLDER_NAMES:
                parent_rn = ""
            parsed.append((rn, name, is_folder, parent_rn,
                           _record_created(record)))
        unique = _unique_sibling_names(
            [(rn, name, parent_rn, created)
             for rn, name, _, parent_rn, created in parsed])
        return [(rn, name, unique[rn], is_folder, parent_rn)
                for rn, name, is_folder, parent_rn, _ in parsed]

    def _fetch_folder_children(self, folders, albums_dict, zone_id, query_fn,
                               legacy_keys, max_depth=5):
        """Recursively fetch sub-albums for folder albums.

        `folders` is a list of (recordName, parent_path) tuples.
        Discovered sub-folders are queued for the next depth level.
        """
        use_zone = zone_id if zone_id != self.ZONE_ID else None
        # recordName -> key, so a record re-read here replaces its bulk
        # entry even if the sibling set (and thus its " (n)" suffix) differs.
        rn_keys = {a.record_name: k for k, a in albums_dict.items()
                   if a.record_name}
        for depth in range(max_depth):
            if not folders:
                break
            next_folders = []
            for folder_rn, parent_path in folders:
                try:
                    child_data = query_fn({
                        "query": {
                            "recordType": "CPLAlbumByPositionLive",
                            "filterBy": [{
                                "fieldName": "parentId",
                                "comparator": "EQUALS",
                                "fieldValue": {"type": "STRING",
                                               "value": folder_rn},
                            }],
                        },
                        "zoneID": zone_id,
                        "resultsLimit": 500,
                    })
                    parsed = self._parse_album_records(
                        child_data.get("records", []))
                    for rn, raw_name, name, is_folder, _ in parsed:
                        key = album_key(name, parent_path)
                        old_key = rn_keys.get(rn)
                        if old_key and old_key != key:
                            albums_dict.pop(old_key, None)
                        albums_dict[key] = PhotoAlbum(
                            self, name, record_name=rn,
                            album_type="folder" if is_folder else "user",
                            parent_folder=parent_path,
                            zone_id=use_zone,
                        )
                        rn_keys[rn] = key
                        if legacy_keys is not None:
                            legacy_keys[raw_name] = key
                        if is_folder:
                            next_folders.append((rn, key))
                except Exception:
                    LOGGER.exception(
                        "Failed to fetch sub-albums for folder %s",
                        parent_path)
            folders = next_folders

    def refresh_albums(self):
        """Invalidate cached albums so the next access re-fetches from iCloud."""
        self._albums = None
        self._shared_albums = None
        self._shared_library_albums = None

    @property
    def legacy_album_keys(self):
        """Display name -> album key mapping for pre-#81 name keys."""
        self.albums
        return self._legacy_album_keys

    @property
    def legacy_shared_library_album_keys(self):
        """Like legacy_album_keys, for the Shared Library zone."""
        self.shared_library_albums
        return self._legacy_shared_library_album_keys

    class TokenExpired(Exception):
        """Apple does not accept a sync token (any more)."""

    # seen: "BAD_REQUEST Unknown sync continuation type"
    _TOKEN_ERROR = re.compile("sync continuation|(sync|change).?token", re.I)

    def album_relation_changes(self, token):
        """One page of the changes of the main library since `token` (None:
        from the beginning), reduced to which photo is in which album.
        Returns ([(recordName, is in the album)], new token, more to come).
        """
        zone = {"zoneID": self.ZONE_ID, "desiredRecordTypes": ["CPLContainerRelation"],
                "desiredKeys": ["isDeleted"], "reverse": False}
        if token:
            zone["syncToken"] = token
        try:
            data = self.session.post(
                "%s/changes/zone" % self._service_endpoint,
                params={k: v for k, v in self.params.items() if k != "getCurrentSyncToken"},
                data=json.dumps({"zones": [zone]}),
                headers={"Content-Type": "text/plain"},
            ).json()
        except PyiCloudAPIResponseException as e:
            if token and self._TOKEN_ERROR.search(str(e)):
                raise self.TokenExpired(str(e))
            raise
        self._check_cloudkit_adp(data)
        answer = (data.get("zones") or [{}])[0]
        if "records" not in answer or not answer.get("syncToken"):
            error = "%s %s" % (answer.get("serverErrorCode") or data.get("serverErrorCode"),
                               answer.get("reason") or data.get("reason"))
            if token and self._TOKEN_ERROR.search(error):
                raise self.TokenExpired(error)
            raise RuntimeError("Changes of the library could not be read: %s" % error)
        records = []
        for r in answer["records"]:
            deleted = r.get("deleted") or (r.get("fields", {}).get("isDeleted") or {}).get("value")
            records.append((r.get("recordName", ""), not deleted))
        return records, answer["syncToken"], bool(answer.get("moreComing"))

    _ASSET_CHUNK_SIZE = 150
    _ASSET_LOOKUPS = 4  # at the same time

    def _lookup_shared_library(self, names, on_page=lambda: None):
        """{recordName: record} of the Shared Library, without unknown ones."""
        zone_id = self._detect_shared_library_zone()
        found = {}
        chunks = [names[i:i + self._ASSET_CHUNK_SIZE] for i in range(0, len(names), self._ASSET_CHUNK_SIZE)]
        with ThreadPoolExecutor(self._ASSET_LOOKUPS) as pool:
            for i in range(0, len(chunks), self._ASSET_LOOKUPS):
                on_page()
                for data in pool.map(lambda chunk: self._lookup_records(chunk, zone_id=zone_id),
                                     chunks[i:i + self._ASSET_LOOKUPS]):
                    if "records" not in data:
                        raise RuntimeError("Shared Library lookup failed: %s"
                                           % (data.get("reason") or data.get("error")))
                    for r in data["records"]:
                        error = r.get("serverErrorCode")
                        if error and error != "NOT_FOUND":
                            raise RuntimeError("Shared Library lookup failed: %s %s" % (error, r.get("reason", "")))
                        if not error and not r.get("deleted"):
                            found[r.get("recordName", "")] = r
        return found

    @staticmethod
    def _visible(asset):
        """False for a hidden photo or one in the trash."""
        fields = asset.get("fields", {})
        return not any((fields.get(k) or {}).get("value") for k in ("isDeleted", "isExpunged", "isHidden"))

    def find_shared_library_assets(self, names, on_page=lambda: None):
        """Those of these asset records that are in the Shared Library, as
        [(asset, master)] record names, oldest first. on_page is called
        before every few requests."""
        found = []
        for name, r in self._lookup_shared_library(names, on_page).items():
            fields = r.get("fields", {})
            master = ((fields.get("masterRef") or {}).get("value") or {}).get("recordName")
            if master and self._visible(r):
                found.append(((fields.get("assetDate") or {}).get("value") or 0, name, master))
        return [(name, master) for _date, name, master in sorted(found)]

    def lookup_main_library(self, names):
        """{recordName: record} of the main library, without unknown and
        deleted ones. Raises if anything else could not be read."""
        found = {}
        for i in range(0, len(names), self._ASSET_CHUNK_SIZE):
            data = self._lookup_records(names[i:i + self._ASSET_CHUNK_SIZE])
            if "records" not in data:
                raise RuntimeError("Lookup failed: %s" % (data.get("reason") or data.get("error")))
            for r in data["records"]:
                error = r.get("serverErrorCode")
                if error and error != "NOT_FOUND":
                    raise RuntimeError("Lookup failed: %s %s" % (error, r.get("reason", "")))
                if not error and not r.get("deleted"):
                    found[r.get("recordName", "")] = r
        return found

    NO_ANSWER = "no answer"  # nobody knows what Apple did

    def delete_assets(self, assets):
        """Move photos of the main library to "Recently Deleted", like deleting
        them on the phone. assets: {recordName: recordChangeTag}, both from a
        fresh lookup: Apple refuses a photo that was changed since. Returns
        {recordName: None, Apple's error code or NO_ANSWER}."""
        payload = {
            # Each photo on its own, one that is refused does not stop the others
            "atomic": False,
            "desiredKeys": ["isDeleted"],
            "operations": [{
                "operationType": "update",
                "record": {
                    "recordName": name, "recordType": "CPLAsset", "recordChangeTag": tag,
                    "fields": {"isDeleted": {"value": 1}},
                },
            } for name, tag in assets.items()],
            "zoneID": self.ZONE_ID,
        }
        try:
            data = self.session.post(
                "%s/records/modify" % self._service_endpoint, params=self.params,
                data=json.dumps(payload), headers={"Content-Type": "text/plain"},
            ).json()
        except PyiCloudAPIResponseException as e:
            if e.code != "TRY_AGAIN_LATER":
                raise
            return dict.fromkeys(assets, e.code)
        self._check_cloudkit_adp(data)
        if "records" not in data:
            return dict.fromkeys(assets, data.get("serverErrorCode") or self.NO_ANSWER)
        result = dict.fromkeys(assets, self.NO_ANSWER)
        for r in data["records"]:
            if r.get("recordName") in result:
                done = (r.get("fields", {}).get("isDeleted") or {}).get("value")
                result[r["recordName"]] = r.get("serverErrorCode") or (None if done else self.NO_ANSWER)
        return result

    def server_time(self):
        """Apple's clock, in seconds."""
        response = self.session.post(
            "%s/zones/list" % self._service_endpoint, params=self.params,
            data=json.dumps({}), headers={"Content-Type": "text/plain"})
        return parsedate_to_datetime(response.headers["Date"]).timestamp()

    def get_shared_library_assets(self, pairs):
        """PhotoAsset objects of (asset, master) record names."""
        records = self._lookup_shared_library([name for pair in pairs for name in pair])
        return [PhotoAsset(records[master], records[asset]) for asset, master in pairs
                if asset in records and master in records and self._visible(records[asset])]

    def _get_album_count(self, obj_type, zone_id=None):
        """Get photo count for an album by its obj_type."""
        try:
            data = self._batch_query({
                "batch": [{
                    "resultsLimit": 1,
                    "query": {
                        "filterBy": {
                            "fieldName": "indexCountID",
                            "fieldValue": {
                                "type": "STRING_LIST",
                                "value": [obj_type],
                            },
                            "comparator": "IN",
                        },
                        "recordType": "HyperionIndexCountLookup",
                    },
                    "zoneWide": True,
                    "zoneID": zone_id or self.ZONE_ID,
                }],
            })
            records = data.get("batch", [{}])[0].get("records", [])
            if records:
                return records[0].get("fields", {}).get("itemCount", {}).get("value", 0)
        except Exception:
            LOGGER.exception("Failed to get album count for %s", obj_type)
        return 0

    def _get_album_photos(self, album, limit=200, offset=0, direction="ASCENDING"):
        """Fetch photos in an album. Returns list of PhotoAsset.

        CloudKit often returns partial batches (far fewer than requested).
        We iterate internally, advancing startRank by the actual number of
        photos returned, until we've collected `limit` photos or CloudKit
        returns nothing.
        """
        result = []
        current_offset = offset
        zone_id = album.zone_id or self.ZONE_ID
        # Guard against pathological loops — cap total HTTP calls per request.
        for _ in range(max(limit, 20)):
            if len(result) >= limit:
                break

            filters = [
                {
                    "fieldName": "startRank",
                    "fieldValue": {"type": "INT64", "value": current_offset},
                    "comparator": "EQUALS",
                },
                {
                    "fieldName": "direction",
                    "fieldValue": {"type": "STRING", "value": direction},
                    "comparator": "EQUALS",
                },
            ]

            if album.album_type == "user":
                filters.append({
                    "fieldName": "parentId",
                    "comparator": "EQUALS",
                    "fieldValue": {"type": "STRING", "value": album.record_name},
                })
            elif album.album_type == "smart":
                filters.append({
                    "fieldName": "smartAlbum",
                    "comparator": "EQUALS",
                    "fieldValue": {"type": "STRING", "value": album.smart_filter},
                })

            remaining = limit - len(result)
            data = self._query({
                "query": {
                    "filterBy": filters,
                    "recordType": album.list_type,
                },
                "resultsLimit": max(remaining * 2, 4),
                "zoneID": zone_id,
            })

            masters = {}
            assets = {}
            for record in data.get("records", []):
                rt = record.get("recordType", "")
                rn = record.get("recordName", "")
                if rt == "CPLMaster":
                    masters[rn] = record
                elif rt == "CPLAsset":
                    ref = record.get("fields", {}).get(
                        "masterRef", {}
                    ).get("value", {}).get("recordName")
                    if ref:
                        assets[ref] = record

            batch = []
            for master_id, master in masters.items():
                asset = assets.get(master_id)
                batch.append(PhotoAsset(master, asset))

            if not batch:
                break  # end of album

            result.extend(batch)
            step = len(batch) if direction == "ASCENDING" else -len(batch)
            current_offset += step
            if current_offset < 0:
                break

        return result[:limit]

    # ── Shared Library (iOS 16+ family sharing) ────────────────────

    def _private_zones(self):
        """List all zones in the private database."""
        url = "%s/zones/list" % self._service_endpoint
        response = self.session.post(
            url,
            params=self.params,
            data=json.dumps({}),
            headers={"Content-Type": "text/plain"},
        )
        return response.json()

    def _detect_shared_library_zone(self):
        """Find the SharedSync-* zone in private or shared database.

        The iCloud Shared Library (iOS 16+) stores photos in a zone
        named 'SharedSync-<UUID>'.  On some accounts this zone appears
        in the private database, on others only in the shared database.
        """
        if self._shared_library_zone is not None:
            return self._shared_library_zone or None
        # Check private zones first
        try:
            data = self._private_zones()
            zones = data.get("zones", [])
            zone_names = [z.get("zoneID", {}).get("zoneName", "?") for z in zones]
            LOGGER.debug("Private zones: %s", zone_names)
            for zone in zones:
                zone_id = zone.get("zoneID", {})
                zone_name = zone_id.get("zoneName", "")
                if zone_name.startswith("SharedSync-"):
                    self._shared_library_zone = zone_id
                    self._shared_library_uses_shared_db = False
                    LOGGER.info("Shared Library zone found in private DB: %s", zone_name)
                    return zone_id
            LOGGER.info("No SharedSync zone among %d private zones: %s", len(zones), zone_names)
        except Exception:
            LOGGER.exception("Failed to check private zones for shared library")
        # Fallback: check shared zones
        try:
            data = self._shared_zones()
            zones = data.get("zones", [])
            for zone in zones:
                zone_id = zone.get("zoneID", {})
                zone_name = zone_id.get("zoneName", "")
                if zone_name.startswith("SharedSync-"):
                    self._shared_library_zone = zone_id
                    self._shared_library_uses_shared_db = True
                    LOGGER.info("Shared Library zone found in shared DB: %s", zone_name)
                    return zone_id
            LOGGER.info("No SharedSync zone in shared zones either")
        except Exception:
            LOGGER.exception("Failed to check shared zones for shared library")
        self._shared_library_zone = False
        return None

    def _query_zone(self, payload, zone_id):
        """Execute a CloudKit query against a specific private zone."""
        url = "%s/records/query" % self._service_endpoint
        payload["zoneID"] = zone_id
        response = self.session.post(
            url,
            params=self.params,
            data=json.dumps(payload),
            headers={"Content-Type": "text/plain"},
        )
        data = response.json()
        self._check_cloudkit_adp(data)
        return data

    @property
    def has_shared_library(self):
        """Return True if the account has an iCloud Shared Library."""
        return self._detect_shared_library_zone() is not None

    @property
    def shared_library(self):
        """Returns a PhotoAlbum representing the Shared Library, or None."""
        if self._shared_library is not None:
            return self._shared_library or None

        zone_id = self._detect_shared_library_zone()
        if not zone_id:
            self._shared_library = False
            return None

        self._shared_library = PhotoAlbum(
            self, "Shared Library", album_type="all", zone_id=zone_id,
        )
        return self._shared_library

    @property
    def shared_library_albums(self):
        """Returns dict of album key -> PhotoAlbum for the Shared Library zone."""
        if self._shared_library_albums is not None:
            return self._shared_library_albums

        self._shared_library_albums = {}
        self._legacy_shared_library_album_keys = {}
        zone_id = self._detect_shared_library_zone()
        if not zone_id:
            return self._shared_library_albums

        self._shared_library_albums["All Photos"] = PhotoAlbum(
            self, "All Photos", album_type="all", zone_id=zone_id,
        )

        if getattr(self, '_shared_library_uses_shared_db', False):
            return self._shared_library_albums

        for name, (query_filter, count_key) in SMART_FOLDERS.items():
            self._shared_library_albums[name] = PhotoAlbum(
                self, name, album_type="smart",
                smart_filter=query_filter, smart_count_key=count_key,
                zone_id=zone_id,
            )

        folders = []
        try:
            data = self._query_zone({
                "query": {"recordType": "CPLAlbumByPositionLive"},
                "resultsLimit": 500,
            }, zone_id)
            parsed = self._parse_album_records(data.get("records", []))
            parent_paths = _build_parent_paths(
                [(rn, name, is_folder, parent_rn)
                 for rn, _, name, is_folder, parent_rn in parsed])
            for rn, raw_name, name, is_folder, parent_rn in parsed:
                parent_path = parent_paths.get(rn, "")
                key = album_key(name, parent_path)
                self._shared_library_albums[key] = PhotoAlbum(
                    self, name, record_name=rn, zone_id=zone_id,
                    album_type="folder" if is_folder else "user",
                    parent_folder=parent_path or None,
                )
                self._legacy_shared_library_album_keys[raw_name] = key
                if is_folder:
                    folders.append((rn, key))
        except PyiCloudAPIResponseException as e:
            if e.code != "BAD_REQUEST":
                LOGGER.exception("Failed to fetch shared library user albums")
            else:
                # Apple has no album index in this Shared Library zone
                LOGGER.info("Shared Library has no albums to list (%s)", e)
            self._legacy_shared_library_album_keys = None
        except Exception:
            LOGGER.exception("Failed to fetch shared library user albums")
            self._legacy_shared_library_album_keys = None

        self._fetch_folder_children(
            folders, self._shared_library_albums, zone_id, self._query,
            self._legacy_shared_library_album_keys)

        return self._shared_library_albums

    def _get_shared_library_count(self):
        """Get photo count for the Shared Library zone."""
        zone_id = self._detect_shared_library_zone()
        if not zone_id:
            return 0
        try:
            url = "%s/internal/records/query/batch" % self._service_endpoint
            payload = {
                "batch": [{
                    "resultsLimit": 1,
                    "query": {
                        "filterBy": {
                            "fieldName": "indexCountID",
                            "fieldValue": {
                                "type": "STRING_LIST",
                                "value": ["CPLAssetByAssetDateWithoutHiddenOrDeleted"],
                            },
                            "comparator": "IN",
                        },
                        "recordType": "HyperionIndexCountLookup",
                    },
                    "zoneWide": True,
                    "zoneID": zone_id,
                }],
            }
            response = self.session.post(
                url,
                params=self.params,
                data=json.dumps(payload),
                headers={"Content-Type": "text/plain"},
            )
            data = response.json()
            records = data.get("batch", [{}])[0].get("records", [])
            if records:
                return records[0].get("fields", {}).get("itemCount", {}).get("value", 0)
        except Exception:
            LOGGER.exception("Failed to get shared library count")
        return 0

    def get_shared_library_photos(self, limit=200, offset=0, direction="ASCENDING"):
        """Fetch photos from the Shared Library zone."""
        zone_id = self._detect_shared_library_zone()
        if not zone_id:
            return []

        result = []
        current_offset = offset
        for _ in range(max(limit, 20)):
            if len(result) >= limit:
                break

            data = self._query_zone({
                "query": {
                    "filterBy": [
                        {"fieldName": "startRank",
                         "fieldValue": {"type": "INT64", "value": current_offset},
                         "comparator": "EQUALS"},
                        {"fieldName": "direction",
                         "fieldValue": {"type": "STRING", "value": direction},
                         "comparator": "EQUALS"},
                    ],
                    "recordType": "CPLAssetAndMasterByAssetDateWithoutHiddenOrDeleted",
                },
                "resultsLimit": max((limit - len(result)) * 2, 4),
            }, zone_id)

            masters = {}
            assets = {}
            for record in data.get("records", []):
                rt = record.get("recordType", "")
                rn = record.get("recordName", "")
                if rt == "CPLMaster":
                    masters[rn] = record
                elif rt == "CPLAsset":
                    ref = record.get("fields", {}).get(
                        "masterRef", {}
                    ).get("value", {}).get("recordName")
                    if ref:
                        assets[ref] = record

            batch = []
            for master_id, master in masters.items():
                asset = assets.get(master_id)
                batch.append(PhotoAsset(master, asset))

            if not batch:
                break

            result.extend(batch)
            step = len(batch) if direction == "ASCENDING" else -len(batch)
            current_offset += step
            if current_offset < 0:
                break

        return result[:limit]

    def refresh_shared_library_photo_url(self, photo):
        """Re-fetch a shared library photo's master record for fresh URLs."""
        zone_id = self._detect_shared_library_zone()
        if not zone_id:
            return None
        return self.refresh_photo_url(photo, zone_id=zone_id)

    # ── Shared Albums ──────────────────────────────────────────────

    def _shared_query(self, payload, path="records/query"):
        """Execute a CloudKit query against the shared database.

        Uses the raw requests session to avoid the pyicloud session's
        error-checking, which raises exceptions for CloudKit error
        responses (e.g. BAD_REQUEST on shared zones).  This lets
        callers inspect the response instead of having to catch.
        """
        url = "%s/%s" % (self._shared_endpoint, path)
        params = {k: v for k, v in self.params.items()
                  if k != "getCurrentSyncToken"}
        def ask():
            return _RawSession.request(
                self.session, "POST", url,
                params=params,
                data=json.dumps(payload),
                headers={"Content-Type": "text/plain"},
            )

        response = ask()
        if response.status_code == 401:
            # The web cookies are short-lived, a sync can take hours. The
            # session renews them by itself, which is bypassed here
            LOGGER.info("Shared query: web session expired, renewing it")
            try:
                self.session.service.refresh_web_session()
            except Exception:
                LOGGER.warning("Web session refresh failed", exc_info=True)
            else:
                response = ask()
        try:
            data = response.json()
        except ValueError:
            LOGGER.error("Shared query: non-JSON response (HTTP %d)", response.status_code)
            return {"records": []}
        if response.status_code != 200:
            LOGGER.error("Shared query HTTP %d: %s", response.status_code, data)
        elif data.get("error") or data.get("reason"):
            LOGGER.error("Shared query CloudKit error: %s",
                         data.get("error") or data.get("reason"))
        for rec in data.get("records", []):
            if rec.get("serverErrorCode"):
                LOGGER.warning("Shared query record error: %s — %s",
                               rec.get("serverErrorCode"),
                               rec.get("reason", ""))
        return data

    def _shared_zones(self):
        """List all zones other people share with this account."""
        url = "%s/zones/list" % self._shared_endpoint
        params = {k: v for k, v in self.params.items()
                  if k != "getCurrentSyncToken"}
        response = _RawSession.request(
            self.session, "POST", url,
            params=params,
            data=json.dumps({}),
            headers={"Content-Type": "text/plain"},
        )
        try:
            data = response.json()
        except ValueError:
            LOGGER.error("Shared zones: non-JSON response (HTTP %d)", response.status_code)
            return {}
        if not data.get("zones") and data.get("error"):
            LOGGER.error("Shared zones API error: %s", data.get("error"))
        return data

    @property
    def shared_albums(self):
        """Shared Albums, own and joined ones, by an id that outlives renaming.

        There are two kinds: the classic ones (see shared_streams) and those
        that are a CloudKit zone "SharedCollection-<id>" with the original
        files. Own zones are in the private database, joined ones in the
        shared database. Raises if a list cannot be read, because an album
        missing here must not look like one that is gone.
        """
        if self._shared_albums is not None:
            return self._shared_albums
        albums, joined = {}, set()
        if self._shared_streams_url:
            from pyicloud_ipd.services.shared_streams import stream_albums
            for album in stream_albums(self, self._shared_streams_url):
                albums[album.record_name] = album
        for shared_db, data in ((False, self._private_zones()), (True, self._shared_zones())):
            if "zones" not in data:
                raise PyiCloudAPIResponseException("Shared albums not readable: %s" % (
                    data.get("reason") or data.get("error") or "no zones in the answer"))
            for zone in data["zones"]:
                zone_id = zone.get("zoneID", {})
                zone_name = zone_id.get("zoneName", "")
                if zone.get("deleted") or not zone_name.startswith("SharedCollection-"):
                    continue
                if shared_db:
                    joined.add(zone_name)
                    self._shared_db_zones = joined
                albums[zone_name] = PhotoAlbum(
                    self, self._shared_zone_title(zone_id), zone_id=zone_id,
                    album_type="shared" if shared_db else "all")
        LOGGER.info("Found %d shared album(s)", len(albums))
        self._shared_albums = albums
        return albums

    def _shared_zone_title(self, zone_id):
        """The name of a Shared Album is in the record that shares its zone."""
        for record in self._lookup_records(["cloudkit.zoneshare"], zone_id=zone_id).get("records", []):
            title = record.get("fields", {}).get("cloudkit.title", {}).get("value")
            if title:
                return unicodedata.normalize("NFC", title)
        LOGGER.warning("Shared album without a name: %s", zone_id.get("zoneName"))
        return zone_id.get("zoneName", "")

    def _shared_album_index_count(self, album):
        """Photo count from Apple's index, None if there is none for the zone."""
        data = self._shared_query({
            "batch": [{
                "resultsLimit": 1,
                "query": {
                    "filterBy": {
                        "fieldName": "indexCountID",
                        "fieldValue": {"type": "STRING_LIST",
                                       "value": ["CPLAssetByAssetDate"]},
                        "comparator": "IN",
                    },
                    "recordType": "HyperionIndexCountLookup",
                },
                "zoneWide": True,
                "zoneID": album.zone_id,
            }],
        }, "internal/records/query/batch")
        records = (data.get("batch") or [{}])[0].get("records") or [{}]
        return records[0].get("fields", {}).get("itemCount", {}).get("value")

    def _get_shared_album_count(self, album):
        """Get photo count for a shared album.

        The index normally has the count. Without one, the list
        is read and its CPLMaster records are counted, about 4 s per 100 photos.
        """
        try:
            total = self._shared_album_index_count(album)
            if total:
                LOGGER.info("Shared album '%s' count: %d", album.name, total)
                return total
            LOGGER.debug("Counting shared album '%s' zone=%s", album.name,
                         (album.zone_id or {}).get("zoneName", "?"))
            total = 0
            marker = None
            while True:
                records, marker = self._shared_album_page(album, marker)
                total += sum(1 for r in records if r.get("recordType") == "CPLMaster")
                if not marker:
                    break
            LOGGER.info("Shared album '%s' count: %d", album.name, total)
            return total
        except Exception:
            LOGGER.exception("Failed to count shared album %s", album.name)
            return 0

    _SHARED_EMPTY_PAGES = 5

    def _shared_album_page(self, album, marker):
        """One page of a shared zone: (records, marker of the next page or None).

        Raises if Apple did not answer properly. An error must not look like
        the end of the list, the rest of the photos would be missing silently.
        """
        for _ in range(self._SHARED_EMPTY_PAGES):
            payload = {
                "query": {"recordType": "CPLAssetAndMasterByAssetDate"},
                "resultsLimit": 200,
                "zoneID": album.zone_id,
            }
            if marker:
                payload["continuationMarker"] = marker
            data = self._shared_query(payload)
            if "records" not in data or data.get("error") or data.get("serverErrorCode"):
                raise PyiCloudAPIResponseException(
                    "Shared album page not readable: %s" % (
                        data.get("reason") or data.get("error") or data.get("serverErrorCode")
                        or "no records in the answer"))
            following = data.get("continuationMarker")
            if following == marker:
                following = None  # would go round in circles
            if data["records"] or not following:
                return data["records"], following
            marker = following
        return [], None

    def _get_shared_album_photos(self, album, limit=200, offset=0, direction="ASCENDING"):
        """Fetch photos from a shared album zone.

        A call that goes on where the last one ended reads only new pages.
        That keeps the download links fresh and the list complete, however
        long it is. If a call fails, it can be repeated.
        """
        if direction == "DESCENDING":
            photos = self._get_shared_album_photos(album, limit=float("inf"))
            photos.reverse()
            return photos[offset:offset + limit]

        cursor = getattr(album, "_shared_cursor", None)
        if not cursor or cursor["offset"] != offset:
            cursor = {"offset": 0, "ready": [], "masters": {}, "assets": {},
                      "marker": None, "end": False}
        skip = offset - cursor["offset"]

        while len(cursor["ready"]) < skip + limit and not cursor["end"]:
            records, marker = self._shared_album_page(album, cursor["marker"])
            # A photo is two records, which can be on different pages
            masters, assets = cursor["masters"], cursor["assets"]
            for record in records:
                rt = record.get("recordType", "")
                if rt == "CPLMaster":
                    masters[record.get("recordName", "")] = record
                elif rt == "CPLAsset":
                    ref = record.get("fields", {}).get(
                        "masterRef", {}
                    ).get("value", {}).get("recordName")
                    if ref:
                        assets[ref] = record
            for master_id in [m for m in masters if m in assets]:
                cursor["ready"].append(
                    PhotoAsset(masters.pop(master_id), assets.pop(master_id)))
            cursor["marker"] = marker
            if not marker:
                cursor["ready"].extend(PhotoAsset(m, None) for m in masters.values())
                masters.clear()
                cursor["end"] = True
            album._shared_cursor = cursor

        end = len(cursor["ready"]) if limit == float("inf") else skip + limit
        result = cursor["ready"][skip:end]
        cursor["ready"] = cursor["ready"][end:]
        cursor["offset"] = offset + len(result)
        album._shared_cursor = cursor
        return result

"""
Photo Space — free space check of the photo sync.

Apple gives the size of a photo only together with its list entry, and
reading the whole list takes long. So the space needed is an estimate made
before the first download: number of missing photos x average size. It only
warns. The sync goes on, and a volume that is really full still ends it
(see _DiskFullError in sync_engine).
"""
import json
import logging
import os
import sqlite3

import config_manager
import notifier
import sync_manifest

LOGGER = logging.getLogger("sync_engine")  # part of the sync, also for the log filter

WARNING = "About %s to download, but only %s free on the volume of the target folder"
_PREFIX = "About "

SPACE_RESERVE = 1024 ** 3  # stays free, as for iCloud Drive

# With fewer synced photos than this, the average comes from Apple's list
MIN_KNOWN = 500
SAMPLE = 100  # photos per place in the list, taken at three places
STATE_FILE = ".photo_space"
# A list this much shorter than Apple's count was not read completely. The
# count of the Shared Library includes some hidden and deleted photos.
LIST_TOLERANCE = 0.05

# A library and the albums whose photos it already contains
_LIBRARY_OF = {"albums": "photostream", "shared_library_albums": "shared_library"}


def size_text(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return "%.0f %s" % (n, unit)
        n /= 1024.0
    return "%.1f GB" % n if n < 1024 else "%.1f TB" % (n / 1024.0)


def _weight(filename, size, sync_config):
    """Bytes a photo takes on the NAS; "both" keeps a JPG next to a HEIC."""
    size = size or 0
    if sync_config.get("formats") == "both" and (filename or "").lower().endswith((".heic", ".heif")):
        return 2 * size
    return size


def _known(account_id, target_dir, shared_dir):
    """Manifest rows by (is the Shared Library's "All Photos", album key)."""
    shared_root = os.path.join(target_dir, shared_dir) + os.sep
    out = {}
    for row in sync_manifest.all_rows(account_id):
        # Both libraries use the album key "All Photos"
        shared = row["album"] == "All Photos" and (row["local_path"] or "").startswith(shared_root)
        out.setdefault((shared, row["album"]), []).append(row)
    return out


def _entry_rows(known, album_name, folder_key):
    return known.get((folder_key == "shared_library", album_name), [])


def _photos(rows):
    # Without "<record_id>#live" and the like, which belong to a photo
    return sum(1 for r in rows if "#" not in r["record_id"])


def _sample_average(album, count, sync_config):
    """Average size of some photos: from the start, middle and end of the list."""
    from pyicloud_ipd.services.photos import LiveVideoAsset
    total = 0
    seen = set()
    # Lists of the shared database can only be read from start to end
    offsets = {0} if album.sequential else {0, max(0, count // 2), max(0, count - SAMPLE)}
    for offset in sorted(offsets):
        for photo in album.photos(limit=SAMPLE, offset=offset, direction="ASCENDING") or []:
            if photo.id in seen:
                continue
            seen.add(photo.id)
            total += _weight(photo.filename, photo.size, sync_config)
            if sync_config.get("live_photos") and photo.is_live:
                total += LiveVideoAsset(photo._master, photo._asset).size or 0
    return total / len(seen) if seen else 0


def _album(photos_svc, album_name, folder_key):
    if folder_key == "photostream":
        return photos_svc.full_library
    if folder_key == "shared_library":
        return photos_svc.shared_library
    if folder_key == "shared_library_albums":
        return photos_svc.shared_library_albums.get(album_name)
    return photos_svc.albums.get(album_name)


def _state_path(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), STATE_FILE)


def _load_left(account_id):
    try:
        with open(_state_path(account_id)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _key(album_name, folder_key):
    return "%s/%s" % (folder_key, album_name)


def _difference(known, album_name, folder_key, count):
    """Apple's count minus synced photos. Negative if photos deleted in
    iCloud are still on the NAS."""
    return (count or 0) - _photos(_entry_rows(known, album_name, folder_key))


def estimate(account_id, photos_svc, plan, sync_config, target_dir, shared_dir, keep_local=True):
    """Estimated bytes this run will add to the target volume."""
    known = _known(account_id, target_dir, shared_dir)
    left = _load_left(account_id)
    libraries = {p[1] for p in plan}
    hardlinks = sync_config.get("albums", {}).get("deduplicate_hardlinks", True)
    needs = []
    for album_name, folder_key, _sub, count, _latest in plan:
        if hardlinks and _LIBRARY_OF.get(folder_key) in libraries:
            continue  # linked to the library's file, takes no space
        # The difference the last complete run left will not change now: names
        # already taken, entries Apple counts but does not list, photos
        # deleted in iCloud
        todo = (_difference(known, album_name, folder_key, count)
                - (left.get(_key(album_name, folder_key)) or 0))
        todo = min(todo, count or 0)
        if todo <= 0:
            continue
        rows = _entry_rows(known, album_name, folder_key)
        photos = _photos(rows)
        if photos >= MIN_KNOWN:
            average = sum(_weight(r["filename"], r["size"], sync_config) for r in rows) / photos
        else:
            average = _sample_average(_album(photos_svc, album_name, folder_key), count, sync_config)
        needs.append(int(todo * average))
    if not needs:
        return 0
    # Uploaded to Immich and deleted here after each album: never all at once
    return sum(needs) if keep_local else max(needs)


def check(account_id, photos_svc, plan, sync_config, target_dir, shared_dir, progress, keep_local=True):
    """Warn when the photos to download will probably not fit. Never raises:
    a failed estimate must not stop a sync."""
    try:
        need = estimate(account_id, photos_svc, plan, sync_config, target_dir, shared_dir, keep_local)
        st = os.statvfs(target_dir)
        free = st.f_bavail * st.f_frsize
        LOGGER.info("About %s to download, %s free", size_text(need), size_text(free))
        if need == 0 or need <= free - SPACE_RESERVE:
            notifier.clear_marker(account_id, "photo_space")
            return True
        LOGGER.warning(WARNING, size_text(need), size_text(free))
        progress.warnings = (progress.warnings or []) + [WARNING % (size_text(need), size_text(free))]
        progress.save()
        apple_id = (config_manager.get_account(account_id) or {}).get("apple_id", "")
        notifier.notify(account_id, "photo_space", "photo_space_title", "photo_space_msg",
                        args=[apple_id, size_text(need), size_text(free)],
                        throttle_hours=24, apple_id=apple_id)
        return False
    except Exception:
        LOGGER.warning("Free space check not possible", exc_info=True)
        return True


def finished(account_id, plan, target_dir, shared_dir, progress):
    """After a complete run: everything did fit, so the warning is outdated.
    Remember the difference that is left, for the next estimate."""
    progress.warnings = [w for w in progress.warnings or []
                         if not (isinstance(w, str) and w.startswith(_PREFIX))]
    if progress.failed_photos:
        return  # those are tried again and do need space
    try:
        known, left = _known(account_id, target_dir, shared_dir), _load_left(account_id)
        for album_name, folder_key, _sub, count, _latest in plan:
            listed = progress.listed.get((folder_key, album_name))
            if listed is None or listed < (count or 0) * (1 - LIST_TOLERANCE):
                continue  # list not read to its end: the rest is still to come
            left[_key(album_name, folder_key)] = _difference(known, album_name, folder_key, count)
        config_manager.atomic_write_json(_state_path(account_id), left)
    except (OSError, sqlite3.Error):
        LOGGER.warning("Could not remember the missing photos", exc_info=True)

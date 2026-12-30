"""
A made-up iCloud account for the tests of the photo sync.

Service, albums and photos run through the real sync engine; only the
download, the sign-in and the free space are replaced. Needs no DSM, no
network and no iCloud account.
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import types

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "spk", "icloudsync", "src")
sys.path[:0] = [os.path.join(SRC, "lib"), os.path.join(SRC, "lib", "vendor")]
sys.dont_write_bytecode = True
# In memory if possible: the manifest is written once per photo
TMP = tempfile.mkdtemp(prefix="icloudsync-test-", dir="/dev/shm" if os.access("/dev/shm", os.W_OK) else None)
os.environ["SYNOPKG_PKGVAR"] = os.path.join(TMP, "config")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)

import log_utils
log_utils.LOG_DIR = os.path.join(TMP, "log")
os.makedirs(log_utils.LOG_DIR)

import config_manager as cm, sync_engine as se, sync_manifest as sm, icloud_client, notifier

GB = 1024**3
MB = 1024**2


def photo(i, size=10 * MB, name=None, live=0, zone=""):
    from pyicloud_ipd.services.photos import PhotoAsset
    import base64

    name = name or "IMG_%05d.JPG" % i
    f = {
        "filenameEnc": {"value": base64.b64encode(name.encode()).decode()},
        "itemType": {"value": "public.jpeg"},
        "resOriginalRes": {
            "value": {
                "size": size,
                "fileChecksum": "c%s%d" % (zone, i),
                "downloadURL": "https://x/%s%d?s=%d" % (zone, i, size),
            }
        },
    }
    if live:
        f["resOriginalVidComplRes"] = {
            "value": {
                "size": live,
                "fileChecksum": "v%s%d" % (zone, i),
                "downloadURL": "https://x/v%s%d?s=%d" % (zone, i, live),
            }
        }
    return PhotoAsset(
        {"recordName": "%sr%d" % (zone, i), "fields": f},
        {"recordName": "a%d" % i, "fields": {"assetDate": {"value": 1700000000000 + i * 1000}}},
    )


class Album:
    album_type = "album"
    record_name = None
    parent_folder = ""
    zone_id = None
    sequential = False

    def __init__(s, name, photos, count=None):
        s.name = name
        s.p = photos
        s.photo_count = len(photos) if count is None else count
        s.calls = 0

    def photos(s, limit=100, offset=0, direction="ASCENDING"):
        s.calls += 1
        if direction == "ASCENDING":
            return s.p[offset : offset + limit]
        return s.p[max(0, offset - limit + 1) : offset + 1][::-1]

    def refresh_urls(s, photos):
        return s.svc.batch_refresh_photo_urls(photos, zone_id=s.zone_id)


class Svc:
    def __init__(s, lib, albums=None, shared=None, shared_albums=None):
        s.full_library = lib
        s.albums = albums or {}
        s.shared_library = shared
        s.has_shared_library = shared is not None
        s.shared_library_albums = shared_albums or {}
        s.legacy_album_keys = {}
        s.legacy_shared_library_album_keys = {}
        for album in (lib, shared, *s.albums.values(), *s.shared_library_albums.values()):
            if album:
                album.svc = s

    def refresh_primary_zone(s):
        pass

    def refresh_albums(s):
        pass

    def _detect_shared_library_zone(s):
        return None


SYNC_CONFIG = cm.get_sync_config  # run() replaces it
DOWNLOAD = se._download_file  # so does it


class Box:
    n = 0

    def __init__(s, svc, **cfg):
        Box.n += 1
        s.id = "acc%05d" % Box.n
        s.dir = tempfile.mkdtemp(dir=TMP)
        s.svc = svc
        s.notes = []
        s.free = 100 * GB
        s.fail = set()
        s.bad = set()
        c = cm.load_config()
        c.setdefault("accounts", []).append(
            {"id": s.id, "apple_id": "a@example.com", "status": "authenticated"}
        )
        cm.save_config(c)
        sc = SYNC_CONFIG(s.id)
        sc["target_dir"] = s.dir
        sc["conflict"] = "skip"
        sel = cfg.pop("selected", None)
        if sel is not None:
            sc["albums"]["selected"] = sel
        sc.update(cfg)
        s.cfg = sc
        s.immich = None
        s.onfile = None

    def run(s):
        s.get = 0
        se._resolve_target_dir = lambda p, a=None: p
        cm.get_sync_config = lambda a: json.loads(json.dumps(s.cfg))
        icloud_client.get_client = lambda *a: types.SimpleNamespace(
            restore_session=lambda: True,
            transient_error=False,
            api=types.SimpleNamespace(photos=s.svc, session=None),
        )

        def dl(url, dest, root, session=None, mtime=None):
            if s.onfile:
                s.onfile(url)
            if url.split("?")[0] in s.fail:
                return False
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.lexists(dest):
                os.remove(dest)  # replaced like in the real download, links keep the old file
            with open(dest, "wb") as f:
                f.truncate(int(url.split("s=")[1]))
            s.get += 1
            return True

        se._download_file = dl
        notifier.notify = lambda a, k, *x, **y: s.notes.append((k, y.get("args")))
        real = os.statvfs
        os.statvfs = lambda p: types.SimpleNamespace(f_bavail=s.free // 4096, f_frsize=4096)
        try:
            return se.run_sync(s.id)
        finally:
            os.statvfs = real


def lib(n, **k):
    return [photo(i, **k) for i in range(n)]

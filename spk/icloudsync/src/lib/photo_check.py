"""
Photo Check — is everything from iCloud on the NAS, and are the files intact?

Two parts, both only report and never change a file:

  RunCheck     after a complete sync: compares what Apple listed with what
               was saved, photo by photo
  check_files  on request: compares every synced file with the size iCloud
               gave for it
"""
import fcntl
import json
import logging
import os
import time

import config_manager
import sync_manifest

LOGGER = logging.getLogger("photo_check")

MISSING = "%d of %d photos are missing on the NAS: %s"

# Apple's count and its list differ slightly even when nothing is missing.
# The count of the Shared Library also includes hidden and deleted photos.
TOLERANCE = 0.01
TOLERANCE_SHARED = 0.05
TOLERANCE_MIN = 5

RESULT_FILE = "photo_check.json"
LOCK_FILE = ".check.lock"
LISTED_FILE = ".photos_listed.json"  # what iCloud contained in the last complete run
MAX_LOGGED = 200
START_GRACE = 15  # seconds a new process may take until it holds the lock


# --- after a sync -------------------------------------------------------------

class _Album:
    """What Apple listed for one album in this run."""

    def __init__(self, name, folder_key, count):
        self.name, self.folder_key, self.count = name, folder_key, count or 0
        self.listed = {}      # record_id -> filename
        self.blocked = set()  # name taken by a file the sync did not create
        self.expunged = set()  # deleted for good, but still in Apple's list

    def add(self, photo):
        self.listed[photo.id] = photo.filename

    def add_expunged(self, photo):
        """Nothing that could be missing, but Apple did list it."""
        self.expunged.add(photo.id)

    @property
    def short(self):
        """True if Apple's list was clearly shorter than its count."""
        shared = self.folder_key.startswith("shared_library")
        allowed = max(TOLERANCE_MIN, self.count * (TOLERANCE_SHARED if shared else TOLERANCE))
        return self.count - len(self.listed) - len(self.expunged) > allowed

    @property
    def label(self):
        return "Shared Library" if self.folder_key == "shared_library" else self.name


class RunCheck:
    def __init__(self, account_id):
        self.account_id = account_id
        self.albums = []

    def album(self, name, folder_key, count):
        self.albums.append(_Album(name, folder_key, count))
        return self.albums[-1]

    def finish(self, progress):
        """Call after a complete run. Never raises."""
        try:
            self._save_listed()
            warning = self._warning()
        except Exception:
            LOGGER.warning("Completeness check not possible", exc_info=True)
            return
        if warning:
            progress.warnings = (progress.warnings or []) + [warning]

    def _save_listed(self):
        """For check_files: a file that is gone here and in iCloud is not
        missing. None: the list was not complete, so nobody knows."""
        listed = {}
        for a in self.albums:
            # Both libraries use the album key "All Photos" in the manifest
            if a.short or listed.get(a.name, ()) is None:
                listed[a.name] = None
            else:
                listed[a.name] = listed.get(a.name, []) + list(a.listed)
        config_manager.atomic_write_json(_path(self.account_id, LISTED_FILE), listed)

    def _warning(self):
        """Photos not saved because of a file with the same name have a
        warning of their own (see foreign_skips in sync_engine)."""
        missing, seen, labels = set(), set(), []  # by record: an album photo is also in the library
        for a in self.albums:
            saved = sync_manifest.get_synced_ids(self.account_id, a.name)
            gone = {r: n for r, n in a.listed.items() if r not in saved and r not in a.blocked}
            seen.update(a.listed)
            LOGGER.info("%s: Apple reports %d photos and listed %d", a.label, a.count, len(a.listed))
            if gone:
                missing.update(gone)
                labels.append(a.label)
                LOGGER.warning("%s: %d photo(s) not on the NAS: %s", a.label, len(gone), _some(gone.values()))
        if missing:
            return MISSING % (len(missing), len(seen), _names(labels))
        return None


def _some(names):
    names = list(names)
    return ", ".join(names[:20]) + (" …" if len(names) > 20 else "")


def _names(labels):
    return ", ".join(labels[:5]) + (" …" if len(labels) > 5 else "")


# --- on request ---------------------------------------------------------------

def _path(account_id, name):
    return os.path.join(config_manager.get_account_dir(account_id), name)


def _save(account_id, state):
    config_manager.atomic_write_json(_path(account_id, RESULT_FILE), state)


def _running(account_id):
    try:
        with open(_path(account_id, LOCK_FILE)) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def load(account_id):
    """Result of the last check, or the state of the running one."""
    try:
        with open(_path(account_id, RESULT_FILE)) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return {"status": "never"}
    if (state.get("status") == "running" and time.time() - state.get("started_at", 0) > START_GRACE
            and not _running(account_id)):
        state["status"] = "error"  # crashed or killed
    return state


def mark_started(account_id):
    _save(account_id, {"status": "running", "started_at": int(time.time()), "checked": 0, "total": 0})


def _converted(rows):
    """Records saved as JPG instead of HEIC: iCloud's size does not apply,
    neither to the file itself nor to links to it in album folders."""
    return {r["record_id"] for r in rows
            if os.path.splitext(r["filename"] or "")[1].lower()
            != os.path.splitext(r["local_path"] or "")[1].lower()}


def _load_listed(account_id):
    try:
        with open(_path(account_id, LISTED_FILE)) as f:
            return {album: None if ids is None else set(ids) for album, ids in json.load(f).items()}
    except (OSError, ValueError, AttributeError):
        return None


def _still_wanted(row, listed):
    """False if the last complete sync did not find the photo in iCloud any
    more or its album is not selected: no sync will download it again."""
    if listed is None:
        return True
    ids = listed.get(row["album"], ())
    # "<record_id>#live" and the like belong to the photo
    return ids is None or row["record_id"].split("#")[0] in ids


def check_files(account_id):
    """Compare every synced file with the database. Returns the result."""
    with open(_path(account_id, LOCK_FILE), "w") as lock:
        for _attempt in range(20):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                time.sleep(0.1)  # a status request looks at the lock for a moment
        else:
            return load(account_id)
        state = {"status": "running", "started_at": int(time.time()),
                 "checked": 0, "total": 0, "missing": 0, "empty": 0, "size": 0, "gone": 0}
        try:
            _check_rows(account_id, state)
            state["status"] = "done"
        except Exception:
            LOGGER.exception("File check failed")
            state["status"] = "error"
        state["finished_at"] = int(time.time())
        _save(account_id, state)
    return state


def _check_rows(account_id, state):
    rows = sync_manifest.all_rows(account_id)
    state["total"] = len(rows)
    _save(account_id, state)
    immich = config_manager.get_immich_settings(account_id)
    uploaded = (sync_manifest.immich_done(account_id)
                if immich["mode"] == "upload" and not immich.get("keep_local_copy", True) else {})
    converted = _converted(rows)
    listed = _load_listed(account_id)
    jpg_only = config_manager.get_sync_config(account_id).get("formats") == "jpg_only"
    logged, last = 0, time.time()
    for row in rows:
        path, record_id = row["local_path"], row["record_id"]
        problem = None
        try:
            size = os.stat(path).st_size
        except (FileNotFoundError, NotADirectoryError):
            if record_id not in uploaded:  # else deleted here after the upload
                problem = "missing" if _still_wanted(row, listed) else "gone"
        else:
            if size == 0:
                problem = "empty"
            elif (row["size"] and size != row["size"] and record_id not in converted
                  and not (jpg_only and path.lower().endswith(".jpg"))):
                problem = "size"
        state["checked"] += 1
        if problem:
            state[problem] += 1
            if problem != "gone" and logged < MAX_LOGGED:
                logged += 1
                LOGGER.warning("File check: %s: %s", {
                    "missing": "missing", "empty": "empty",
                    "size": "size differs from iCloud"}[problem], path)
        if time.time() - last > 2:
            last = time.time()
            _save(account_id, state)
    LOGGER.info("File check: %d file(s), %d missing, %d empty, %d with a different size, "
                "%d deleted here and no longer synced from iCloud",
                state["checked"], state["missing"], state["empty"], state["size"], state["gone"])

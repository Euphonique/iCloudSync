"""
Drive Engine — mirrors iCloud Drive into a local folder.

Stage 1: iCloud -> NAS only. A run reads the CloudKit change feed to find
the folders that changed (or walks the whole tree on the first run, after
an expired token and once a day), lists them via drivews, diffs them
against the manifest and applies the result locally: folder moves, local
recycle bin for deletions, new folders, file moves, downloads.

Safety rules (docs/internal/icloud-drive-plan.md):
- A folder that could not be listed never counts as empty.
- A locally modified file is never overwritten or deleted: it is kept as
  a conflict copy (changed in iCloud) or left in place (deleted there).
- Deletions go to the share's #recycle (or .icloudsync-trash) and are
  held back when a run would delete unusually much.
"""
import calendar
import contextlib
import errno
import fcntl
import json
import logging
import os
import threading
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed

import config_manager
import fs_mode
import icloud_client
import notifier
import overdue
import path_guard
from drive_client import (ROOT, ZONE, DriveClient, DownloadStopped, NotDownloadable, TokenExpired,
                          content_tag, folder_id, full_name, unlistable)
import drive_guard
from drive_manifest import DriveManifest

LOGGER = logging.getLogger("drive_engine")

# NAS layout below the target folder
DRIVE_DIR = "iCloud Drive"
APPS_DIR = "Apps"
TMP_DIR = ".icloudsync-tmp"
TRASH_DIR = ".icloudsync-trash"
FULL_SCAN_SECONDS = 24 * 3600
# Deletions are held back when a run would remove more than this many files
# AND this share of all synced files (e.g. iCloud answered oddly)
BRAKE_MIN_FILES = 50
BRAKE_RATIO = 0.10
# Downloads are held back when they would leave less than this free on the
# target volume, until the user confirms or frees space
SPACE_RESERVE = 1024 ** 3
RANSOM_MSG = ("Possible ransomware: files that look encrypted were found (%s). The sync is stopped "
              "until you have checked them.")
PARALLEL_DOWNLOADS = 4  # default of the "parallel" setting
URL_PREFETCH = 100     # download URLs fetched per request
_FOLDER_TYPES = ("FOLDER", "APP_LIBRARY")


def _package_copy(path, item):
    """A package (iWork document, .rtfd, 1Password keychain …) is a folder
    in iCloud and comes down as a ZIP of another size than listed: a ZIP
    here for a file that is no .zip there is such a download."""
    import zipfile
    if (item.get("extension") or "").lower() == "zip":
        return False
    try:
        return zipfile.is_zipfile(path)
    except OSError:
        return False


class _Stat:
    """A stored local state in the shape of os.stat() for put_file."""

    def __init__(self, row):
        self.st_mtime = row.get("local_mtime") or 0
        self.st_size = row.get("local_size") or 0
        self.st_ino = row.get("local_inode")


def _size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return "%.0f %s" % (n, unit) if unit == "B" else "%.1f %s" % (n, unit)
        n /= 1024.0
    return "%.1f TB" % n


# --- progress, lock, stop ---------------------------------------------------

class DriveProgress:
    FIELDS = ("status", "phase", "current", "folders_scanned", "files_total", "files_done",
              "bytes_total", "bytes_done", "failed", "moved", "deleted", "conflicts",
              "pending_deletes", "full_scan", "started_at", "finished_at", "error", "warnings",
              "uploaded", "upload_total", "trashed", "pending_local_deletes", "space_need", "space_free",
              "pending_changes", "pending_local_changes", "unavailable")

    def __init__(self, account_id):
        self.account_id = account_id
        self.status = "idle"  # idle, starting, syncing, complete, stopped, error, skipped
        self.phase = ""       # scan, apply, download, upload
        self.current = ""
        self.folders_scanned = self.files_total = self.files_done = 0
        self.bytes_total = self.bytes_done = 0
        self.failed = self.moved = self.deleted = self.conflicts = self.pending_deletes = 0
        self.uploaded = self.upload_total = self.trashed = self.pending_local_deletes = 0
        self.space_need = self.space_free = 0
        self.pending_changes = self.pending_local_changes = 0
        self.unavailable = 0  # listed, but iCloud cannot give them out (#8)
        self.full_scan = False
        self.started_at = self.finished_at = 0
        self.error = ""
        self.warnings = []
        self._last_save = 0.0

    @staticmethod
    def path(account_id):
        return os.path.join(config_manager.get_account_dir(account_id), "drive_progress.json")

    def to_dict(self):
        return {k: getattr(self, k) for k in self.FIELDS}

    def save(self):
        try:
            config_manager.atomic_write_json(self.path(self.account_id), self.to_dict())
            self._last_save = time.time()
        except Exception:
            LOGGER.exception("DriveProgress.save failed for %s", self.account_id)

    def save_throttled(self):
        if time.time() - self._last_save >= 1.0:
            self.save()

    @classmethod
    def load(cls, account_id):
        p = cls(account_id)
        try:
            with open(cls.path(account_id), "r") as f:
                for k, v in json.load(f).items():
                    if k in cls.FIELDS:
                        setattr(p, k, v)
        except (OSError, ValueError):
            pass
        return p


def _lock_path(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), ".drive.lock")


@contextlib.contextmanager
def _drive_lock(account_id):
    """Own lock, not the photo sync's: both may run side by side (separate
    manifests, targets and progress files)."""
    path = _lock_path(account_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    acquired = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            pass
        yield acquired
    finally:
        if acquired:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


@contextlib.contextmanager
def paused(account_id, timeout=60):
    """Stop a running Drive sync and hold its lock, so no run starts while
    the caller changes what it works on. Yields False on timeout."""
    deadline = time.time() + timeout
    asked = False
    while True:
        with _drive_lock(account_id) as acquired:
            if acquired:
                yield True
                return
        if time.time() > deadline:
            yield False
            return
        if not asked:
            request_stop(account_id)
            asked = True
        time.sleep(0.5)


def runner_alive(account_id):
    """True while a Drive run holds the lock (any process)."""
    if not os.path.isdir(config_manager.get_account_dir(account_id)):
        return False
    with _drive_lock(account_id) as acquired:
        return not acquired


def heal_stale_progress(progress):
    """A "syncing" progress without a lock holder came from a crashed run."""
    if progress.status in ("syncing", "starting") and not runner_alive(progress.account_id):
        try:
            age = time.time() - os.path.getmtime(DriveProgress.path(progress.account_id))
        except OSError:
            age = 0
        if progress.status == "starting" and age < 30:
            return False  # runner process is still starting up
        progress.status = "stopped"
        progress.finished_at = progress.finished_at or int(time.time())
        progress.error = progress.error or "Drive sync not running (crashed or killed)"
        progress.save()
        return True
    return False


_stop_flags = {}


def _stop_file(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), ".stop_drive")


def request_stop(account_id):
    _stop_flags[account_id] = True
    try:
        with open(_stop_file(account_id), "w") as f:
            f.write(str(int(time.time())))
    except OSError:
        pass


def should_stop(account_id):
    if _stop_flags.get(account_id):
        return True
    if os.path.exists(_stop_file(account_id)):
        _stop_flags[account_id] = True
        try:
            os.remove(_stop_file(account_id))
        except OSError:
            pass
        return True
    return False


def first_run_done(account_id):
    return os.path.isfile(os.path.join(config_manager.get_account_dir(account_id), ".drive_first_done"))


# --- helpers ----------------------------------------------------------------

def _iso_ts(value):
    """drivews date "2026-12-19T13:56:10Z" -> unix seconds (0 if missing)."""
    if not value:
        return 0
    try:
        return calendar.timegm(time.strptime(value[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0


def _join(base, rel):
    """base/rel, refusing anything that leaves base. iCloud names may hold
    any character except "/" (probed), so only traversal needs a guard — and
    links on the NAS that lead out of base."""
    if not rel:
        return base
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError("Unsafe path %r" % rel)
    return path_guard.check_parent(base, os.path.join(base, *parts))


def _unique(path):
    """path, or "name (2).ext", "name (3).ext"… if it is taken."""
    if not os.path.lexists(path):
        return path
    base, ext = os.path.splitext(path)
    if os.path.isdir(path):
        base, ext = path, ""
    i = 2
    while os.path.lexists("%s (%d)%s" % (base, i, ext)):
        i += 1
    return "%s (%d)%s" % (base, i, ext)


def _conflict_path(path):
    base, ext = os.path.splitext(path)
    return _unique("%s (conflict NAS %s)%s" % (base, time.strftime("%Y-%m-%d"), ext))


def _share_root(path):
    """/volume1/share/sub -> /volume1/share"""
    parts = os.path.realpath(path).split("/")
    return "/".join(parts[:3]) if len(parts) >= 3 and parts[1].startswith("volume") else None


def _children(folder):
    return folder.get("items") or []


# --- the run ----------------------------------------------------------------

def run_drive(account_id, full=False):
    """Run one Drive sync for an account. Returns DriveProgress."""
    with _drive_lock(account_id) as acquired:
        if not acquired:
            LOGGER.info("Drive sync for %s skipped: already running", account_id)
            p = DriveProgress.load(account_id)
            if p.status not in ("syncing", "starting"):
                p.status = "skipped"
            return p
        # A stop request only ever targets a running sync: a leftover one
        # must not end this run before it starts
        _clear_stop(account_id)
        try:
            return _run_locked(account_id, full)
        finally:
            _clear_stop(account_id)


def _clear_stop(account_id):
    _stop_flags.pop(account_id, None)
    try:
        os.remove(_stop_file(account_id))
    except OSError:
        pass


def _fail(progress, msg):
    progress.status = "error"
    progress.error = msg
    progress.finished_at = int(time.time())
    progress.save()
    return progress


def _run_locked(account_id, full):
    import sync_engine  # target resolution + permission diagnostics live there

    progress = DriveProgress(account_id)
    progress.status = "syncing"
    progress.phase = "scan"
    progress.started_at = int(time.time())
    progress.save()

    account = config_manager.get_account(account_id)
    settings = config_manager.get_drive_settings(account_id)
    if not account:
        return _fail(progress, "Account not found")
    if not settings["enabled"] or not settings["target_dir"]:
        return _fail(progress, "iCloud Drive sync is not set up for this account")

    target = sync_engine._resolve_target_dir(settings["target_dir"], account_id)
    if target.startswith("__"):
        return _fail(progress, "The Drive target folder %r cannot be resolved. "
                               "Please choose it again." % settings["target_dir"])
    if not sync_engine._writable(target):
        return _fail(progress, "Drive target folder %r is not writable by the package user "
                               "'iCloudSync'. Choose it again in the iCloud Drive tab — "
                               "permissions are granted automatically." % target)

    # A new target folder chosen with "Move": bring the synced files over
    # first. Until that is done nothing is synced, so a half-moved folder
    # never reads as "deleted here".
    manifest = DriveManifest(account_id)
    try:
        move_from = manifest.get("move_from")
        if move_from:
            if not _move_target(account_id, manifest, move_from, target, progress):
                return progress
    finally:
        manifest.close()

    client = icloud_client.get_client(account_id, account["apple_id"])
    if not client.restore_session():
        if client.transient_error:
            return _fail(progress, "Could not reach Apple's iCloud servers. "
                                   "The sync will be retried automatically.")
        config_manager.update_account(account_id, {"status": "re_auth_needed"})
        return _fail(progress, "Not authenticated -- re-login required")

    manifest = DriveManifest(account_id)
    try:
        drive = DriveClient(client.api)
        _DriveSync(account_id, drive, manifest, target, settings, progress).run(full)
    except Exception as e:
        LOGGER.exception("Drive sync failed for %s", account_id)
        from pyicloud_ipd.exceptions import PyiCloudSessionExpiredException
        if isinstance(e, PyiCloudSessionExpiredException):
            config_manager.update_account(account_id, {"status": "re_auth_needed"})
        if icloud_client._is_transient_error(e):
            msg = "Could not reach Apple's iCloud servers. The sync will be retried automatically."
        else:
            msg = str(e)
        _fail(progress, msg)
    finally:
        manifest.close()

    if progress.status != "skipped":
        acc_dir = config_manager.get_account_dir(account_id)
        try:
            open(os.path.join(acc_dir, ".drive_first_done"), "a").close()
        except OSError:
            LOGGER.exception("Could not write the Drive first-run marker")
    return progress


def _reflink_tree(src, dst):
    """Copy a tree sharing the data blocks (btrfs, same volume). False if
    that is not possible here; a partial copy is removed again."""
    import shutil
    import subprocess
    try:
        r = subprocess.run(["cp", "-a", "--reflink=always", src, dst], capture_output=True, timeout=3600)
    except (OSError, subprocess.SubprocessError):
        r = None
    if r is not None and r.returncode == 0:
        return True
    shutil.rmtree(dst, ignore_errors=True)
    return False


def _move_target(account_id, m, old, new, progress):
    """Move "iCloud Drive/" and "Apps/" from the old target to the new one.
    Same volume: one rename each (another shared folder: a reflink copy,
    just as quick). Otherwise, or if the new target already
    holds such a folder: file by file (copy + delete across volumes),
    skipping files that are there already — the sync compares those.
    Stoppable and resumable. True when done."""
    import shutil
    progress.phase = "move"
    tops = [(os.path.join(old, t), os.path.join(new, t)) for t in (DRIVE_DIR, APPS_DIR)]
    try:
        for path in (p for pair in tops for p in pair):
            path_guard.check(os.path.dirname(path), path)
        for src, dst in tops:
            if os.path.isdir(src) and not os.path.lexists(dst):
                try:
                    os.rename(src, dst)
                    LOGGER.info("iCloud Drive: moved %s -> %s", src, dst)
                except OSError as e:
                    if e.errno != errno.EXDEV:
                        raise
                    # Every shared folder is a btrfs subvolume of its own: no
                    # rename between them, but a reflink copy on the same
                    # volume is instant and takes no space
                    if _reflink_tree(src, dst):
                        shutil.rmtree(src, ignore_errors=True)
                        LOGGER.info("iCloud Drive: moved %s -> %s (reflink copy)", src, dst)
        files = [(os.path.join(dp, f), os.path.join(dst, os.path.relpath(dp, src), f))
                 for src, dst in tops if os.path.isdir(src)
                 for dp, _dn, fn in os.walk(src) for f in fn]
        progress.files_total = len(files)
        progress.bytes_total = sum(os.path.getsize(f) for f, _ in files if os.path.isfile(f))
        progress.save()
        if files and os.stat(old).st_dev != os.stat(new).st_dev:
            st = os.statvfs(new)
            if progress.bytes_total > st.f_bavail * st.f_frsize - SPACE_RESERVE:
                _fail(progress, "Not enough free space in the new target folder to move the "
                                "synced files (%s needed)" % _size(progress.bytes_total))
                return False
        for f, t in files:
            if should_stop(account_id):
                progress.status = "stopped"
                break
            size = os.path.getsize(f) if os.path.isfile(f) else 0
            if not os.path.lexists(t) and not os.path.islink(f):
                path_guard.check_parent(new, t)
                os.makedirs(os.path.dirname(t), exist_ok=True)
                try:
                    os.rename(f, t)
                except OSError as e:
                    if e.errno != errno.EXDEV:
                        raise
                    part = t + ".icloudsync-part"
                    shutil.copy2(f, part)
                    os.replace(part, t)
                    os.remove(f)
            progress.files_done += 1
            progress.bytes_done += size
            progress.current = os.path.relpath(t, new)
            progress.save_throttled()
        else:
            # Done: what is left in the old place are empty folders, and
            # files that were already in the new place (compared by the sync)
            for src, _dst in tops:
                for dp, _dn, _fn in os.walk(src, topdown=False):
                    try:
                        os.rmdir(dp)
                    except OSError:
                        pass
            m.set("move_from", None)
            LOGGER.info("iCloud Drive: synced files moved to the new target folder %s%s", new,
                        " (%d one by one)" % len(files) if files else "")
            progress.files_total = progress.files_done = progress.bytes_total = progress.bytes_done = 0
            progress.phase = "scan"
            progress.current = ""
            progress.save()
            return True
    except OSError as e:
        problem = {errno.ENOSPC: "full", errno.EDQUOT: "full", errno.EROFS: "readonly"}.get(e.errno)
        LOGGER.error("Moving to the new target folder failed: %s", e)
        _fail(progress, "Moving the synced files to the new target folder failed%s: %s"
              % (" (volume full)" if problem == "full" else "", e))
        return False
    progress.finished_at = int(time.time())
    progress.phase = ""
    progress.save()
    LOGGER.info("iCloud Drive: moving to the new target folder stopped, it continues with the next sync")
    return False


def poll(account_id):
    """True if a Drive run is due: changes in the feed, changes on the NAS
    (two-way mode), or a full scan."""
    settings = config_manager.get_drive_settings(account_id)
    manifest = DriveManifest(account_id)
    try:
        token = manifest.get("sync_token")
        if (not token or manifest.get("needs_full") or manifest.get("move_from")
                or time.time() - float(manifest.get("last_full", 0)) >= FULL_SCAN_SECONDS):
            return True
        # Failed downloads are retried hourly, not on every poll
        if manifest.get("retry_folders") and \
                time.time() - DriveProgress.load(account_id).finished_at >= 3600:
            return True
        if settings.get("mode") == "two_way" and _local_changes(account_id, settings, manifest):
            return True
    finally:
        manifest.close()
    account = config_manager.get_account(account_id)
    client = icloud_client.get_client(account_id, account["apple_id"])
    if not client.is_authenticated() and not client.restore_session():
        return False
    try:
        changed = DriveClient(client.api).has_changes(token)
    except TokenExpired:
        return True
    # Nothing new is a successful sync too, unless the last run failed
    if not changed and DriveProgress.load(account_id).status != "error":
        overdue.succeeded(account_id, "drive")
    return changed


def _local_changes(account_id, settings, manifest):
    """Settled new/changed/moved files in the synced folders on the NAS."""
    import sync_engine
    from drive_local import scan
    target = sync_engine._resolve_target_dir(settings["target_dir"], account_id)
    if not target or target.startswith("__") or not os.path.isdir(target):
        return False
    try:
        return scan(manifest, Selection.of(settings, manifest), target, dry=True).any()
    except Exception:
        LOGGER.exception("Local change check failed for %s", account_id)
        return False


SYNC, TRANSIT, SKIP = "sync", "transit", "skip"


class Selection:
    """Which folders a run covers (see config_manager.get_drive_settings).

    sync    — files and subfolders are synced
    transit — not ticked, but a ticked folder or file lies below: read and
              created locally so the sync can reach it, its other files
              stay out
    skip    — neither

    A file mark (settings "files") beats its folder: an unticked file in a
    synced folder stays out, a ticked file in an unsynced one comes in.
    """

    def __init__(self, settings, folders, file_parents=None):
        self.root = bool(settings.get("root", True))
        marks = settings.get("marks") or {}
        self.marks = {f: bool(v.get("on") if isinstance(v, dict) else v) for f, v in marks.items()}
        files = settings.get("files") or {}
        self.file_marks = {d: bool(v.get("on")) for d, v in files.items() if isinstance(v, dict)}
        # drivewsid -> parent, from the manifest; listings update it
        self.parent = {f: v["parent"] for f, v in folders.items()}
        self.transit = set()
        reach = [(self.parent.get(f), (v.get("ancestors") if isinstance(v, dict) else None))
                 for f, v in marks.items() if self.marks[f]]
        # A ticked file needs its folder read, not only the ones above it;
        # where the manifest has it now wins over where it was ticked
        file_parents = file_parents or {}
        reach += [(file_parents.get(d) or v.get("parent"), (v.get("ancestors") or []) + [v.get("parent")])
                  for d, v in files.items() if isinstance(v, dict) and v.get("on")]
        for p, ancestors in reach:
            self.transit.update(a for a in (ancestors or []) if a)
            # The manifest knows where a ticked folder is now, even if it
            # was moved since it was ticked
            depth = 0
            while p and depth < 200:
                self.transit.add(p)
                p, depth = self.parent.get(p), depth + 1
        self.transit.discard(ROOT)

    @classmethod
    def of(cls, settings, manifest):
        return cls(settings, manifest.all_folders(), manifest.file_parents(list(settings.get("files") or {})))

    def file_on(self, parent, docwsid):
        """True if this file is synced."""
        if docwsid in self.file_marks:
            return self.file_marks[docwsid]
        return self.on(parent)

    def on(self, fid):
        """True if the folder's files are synced."""
        depth = 0
        while fid and depth < 200:
            if fid == ROOT:
                return self.root
            if fid in self.marks:
                return self.marks[fid]
            fid, depth = self.parent.get(fid), depth + 1
        return False

    def state(self, fid):
        if self.on(fid):
            return SYNC
        return TRANSIT if fid in self.transit else SKIP


class _DriveSync:
    def __init__(self, account_id, drive, manifest, target, settings, progress):
        self.account_id = account_id
        self.drive = drive
        self.m = manifest
        self.target = target
        self.settings = settings
        self.sel = Selection.of(settings, manifest)
        self.progress = progress
        self.tmp_dir = os.path.join(target, TMP_DIR)
        self.list_failed = False
        # Folders with a failed download/move; read again on the next run
        self.retry_folders = set()
        # Set when the target cannot be written at all (volume full or gone):
        # the run ends as an error instead of failing file by file
        self.abort = ""
        # The user looked at files flagged as encrypted and let them through
        # (one run); see drive_guard
        self.allow_suspicious = bool(manifest.get("allow_suspicious"))
        # {docwsid: etag} of files iCloud lists but answers NOT_FOUND for
        # (folders another Apple ID shares, #8): asked again only once they
        # change, and never counted as failed
        try:
            self.unavailable = json.loads(manifest.get("unavailable") or "{}")
        except ValueError:
            self.unavailable = {}

    def stopped(self):
        return bool(self.abort) or should_stop(self.account_id)

    _WRITE_PROBLEMS = {
        "full": "The volume of the Drive target folder is full",
        "readonly": "The volume of the Drive target folder is read-only (crashed or mounted read-only)",
        "gone": "The Drive target folder is no longer available (volume removed or unmounted?)",
    }

    def _write_problem(self, e):
        """Why no file can be written to the target any more, or None."""
        if isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT):
            return "full"
        if isinstance(e, OSError) and e.errno == errno.EROFS:
            return "readonly"
        if not os.path.isdir(self.target):
            return "gone"
        return None

    def _abort(self, problem):
        if self.abort:
            return
        self.abort = self._WRITE_PROBLEMS[problem]
        LOGGER.error("iCloud Drive sync stopped: %s (%s)", self.abort, self.target)
        apple_id = (config_manager.get_account(self.account_id) or {}).get("apple_id", "")
        notifier.notify(self.account_id, "drive_write", "drive_write_title", "drive_write_%s_msg" % problem,
                        args=[apple_id, self.target], throttle_hours=24, apple_id=apple_id)

    # --- top level ---

    def ransom(self, direction, files):
        """Files that look encrypted by ransomware: stop syncing in both
        directions until the user has looked (drive handler release_hold)."""
        self.m.set("ransom_hold", json.dumps({"direction": direction, "files": files[:20], "at": int(time.time())}))
        LOGGER.error("iCloud Drive sync stopped — files look encrypted by ransomware (%s): %s",
                     "on the NAS" if direction == "nas" else "in iCloud", ", ".join(files[:10]))
        apple_id = (config_manager.get_account(self.account_id) or {}).get("apple_id", "")
        notifier.notify(self.account_id, "drive_ransom", "drive_ransom_title",
                        "drive_ransom_msg_nas" if direction == "nas" else "drive_ransom_msg_icloud",
                        args=[apple_id, ", ".join(files[:5])], throttle_hours=6, apple_id=apple_id)
        self.abort = RANSOM_MSG % ("NAS" if direction == "nas" else "iCloud")

    def run(self, full):
        m, p = self.m, self.progress
        if m.get("ransom_hold"):
            # Nothing moves in either direction until the user has looked
            self.abort = RANSOM_MSG % ("NAS" if json.loads(m.get("ransom_hold")).get("direction") == "nas" else "iCloud")
            return self._finish()
        token = m.get("sync_token")
        full = (full or not token or bool(m.get("needs_full"))
                or time.time() - float(m.get("last_full", 0)) >= FULL_SCAN_SECONDS)
        records = []
        if not full:
            try:
                records, new_token = self.drive.changes(token)
            except TokenExpired as e:
                LOGGER.info("Drive change token expired (%s) — full scan", e)
                full = True
        if full:
            # Taken before the walk: whatever changes meanwhile comes in
            # through the feed on the next run
            new_token = self.drive.sync_token()
        p.full_scan = full

        if not full and not records and not m.get("retry_folders"):
            LOGGER.info("iCloud Drive: no changes in iCloud")
            m.set("sync_token", new_token)
            if self._two_way():
                self._local()
                if self.retry_folders:
                    # e.g. a replace held back: read those folders again
                    m.set("retry_folders", json.dumps(sorted(self.retry_folders)))
            return self._finish()

        LOGGER.info("iCloud Drive: %s", "full scan" if full else "%d change record(s)" % len(records))
        dirty = None
        if not full:
            dirty = self._dirty_folders(records)
            dirty |= set(json.loads(m.get("retry_folders", "[]")))
        listed = self._scan(dirty)
        if self.stopped():
            return self._finish()
        p.phase = "apply"
        p.save()
        self._apply(listed, full)
        if self.stopped():
            return self._finish()
        # NAS -> iCloud after iCloud -> NAS: edits made on both sides are
        # conflict copies by now, so nothing in iCloud gets overwritten
        if self._two_way():
            self._local()
            if self.stopped():
                return self._finish()

        m.set("sync_token", new_token)
        # A selection saved during this run (needs_full = its time) still
        # needs its walk over the whole tree
        pending = float(m.get("needs_full") or 0)
        if self.list_failed:
            m.set("needs_full", 1)
        elif pending < self.progress.started_at:
            m.set("needs_full", None)
        m.set("retry_folders", json.dumps(sorted(self.retry_folders)) if self.retry_folders else None)
        if full and not self.list_failed:
            m.set("last_full", int(time.time()))
        return self._finish()

    def _two_way(self):
        """Re-read mode and NAS deletes as saved now (they may change while
        this run lists and downloads); the selection stays the one this run
        started with."""
        if self.abort or not os.path.isdir(self.target):
            # A missing target must never read as "everything was deleted here"
            return False
        fresh = config_manager.get_drive_settings(self.account_id)
        self.settings["mode"] = fresh["mode"]
        self.settings["local_delete"] = fresh["local_delete"]
        self.settings["keep_versions"] = fresh.get("keep_versions", True)
        return fresh["mode"] == "two_way"

    def _local(self):
        from drive_local import LocalSync
        try:
            LocalSync(self).run()
        except Exception:
            LOGGER.exception("iCloud Drive: NAS -> iCloud part failed")
            self.progress.failed += 1

    def _finish(self):
        p = self.progress
        if self.abort:
            p.status = "error"
            p.error = self.abort
        elif self.stopped():
            p.status = "stopped"
        elif p.status == "syncing":
            p.status = "complete"
        p.phase = ""
        p.current = ""
        if p.status == "complete":
            overdue.succeeded(self.account_id, "drive")
        p.finished_at = int(time.time())
        p.save()
        # Survives the reset of the progress file when the next run starts
        self.m.set("last_run", p.finished_at)
        LOGGER.info("iCloud Drive %s: %d downloaded, %d uploaded, %d moved, %d deleted, %d deleted in iCloud, "
                    "%d conflict(s), %d failed%s",
                    p.status, p.files_done, p.uploaded, p.moved, p.deleted, p.trashed, p.conflicts, p.failed,
                    ", %d deletion(s) held back" % p.pending_deletes if p.pending_deletes else "")
        return p

    # --- which folders to read ---

    def _dirty_folders(self, records):
        """Folders whose listing may have changed: new and old parent of
        every changed item. A renamed folder shows up in its parent's
        listing, a new one is walked completely by _scan."""
        known = self.m.all_folders()
        dirty = set()
        file_ids = set()
        for rec in records:
            name = rec.get("recordName", "")
            kind, _, rid = name.partition("/")
            parent = ((rec.get("fields") or {}).get("parent") or {}).get("value") or {}
            if parent.get("recordName", "").startswith("directory/"):
                dirty.add(folder_id(parent["recordName"]))
            if kind == "directory":
                fid = folder_id(name)
                if fid in known and known[fid]["parent"]:
                    dirty.add(known[fid]["parent"])
            elif kind in ("documentStructure", "documentContent"):
                file_ids.add(rid)
        dirty.update(self.m.file_parents(file_ids).values())
        # Folders outside the synced tree (e.g. the trash) are not ours to read
        return {f for f in dirty if f in known or f == ROOT}

    def _included(self, parent, item):
        """Folders: synced or passed through to a ticked subfolder or file.
        Files: inside synced folders, or ticked themselves."""
        if item.get("type") in _FOLDER_TYPES:
            self.sel.parent[item["drivewsid"]] = parent
            return self.sel.state(item["drivewsid"]) != SKIP and not unlistable(item)
        return self.sel.file_on(parent, item["docwsid"])

    def _scan(self, dirty):
        """List folders: everything (dirty=None) or the dirty ones plus every
        folder that is new to us. Returns {drivewsid: listing}."""
        known = self.m.all_folders()
        queue = [ROOT] if dirty is None else sorted(dirty)
        listed = {}
        while queue and not self.stopped():
            batch, queue = queue[:20], queue[20:]
            batch = [f for f in batch if f not in listed]
            self.progress.current = ""
            res = self.drive.folders(batch)
            self.list_failed |= len(res) < len(batch)
            for fid, folder in res.items():
                listed[fid] = folder
                self.progress.folders_scanned += 1
                for it in _children(folder):
                    if it.get("type") in _FOLDER_TYPES and self._included(fid, it):
                        cid = it["drivewsid"]
                        if cid not in listed and (dirty is None or cid not in known):
                            queue.append(cid)
            self.progress.save_throttled()
        return listed

    # --- diff + apply ---

    def _apply(self, listed, full):
        m, p = self.m, self.progress
        old = m.all_folders()
        new = dict(old)
        seen_folders, seen_files, excluded = set(), {}, set()
        shared_subs = []
        for fid, folder in listed.items():
            for it in _children(folder):
                is_folder = it.get("type") in _FOLDER_TYPES
                if not self._included(fid, it):
                    excluded.add(it["drivewsid"] if is_folder else it["docwsid"])
                    if unlistable(it):
                        shared_subs.append((it, fid))
                elif is_folder:
                    seen_folders.add(it["drivewsid"])
                    new[it["drivewsid"]] = {"parent": fid, "name": full_name(it),
                                            "docwsid": it.get("docwsid"), "kind": it.get("type")}
                else:
                    seen_files[it["docwsid"]] = (it, fid)

        # Children of a listed folder that are gone and not seen elsewhere.
        # Their subtrees go with them, except entries moved out first.
        gone_folders = [f for f, v in old.items() if v["parent"] in listed and f not in seen_folders]
        removed = set()
        for f in gone_folders:
            removed |= self._subtree(old, f) - seen_folders
        for f in removed:
            new.pop(f, None)
        gone_files = [row for fid in set(listed) | removed for row in m.files_in(fid)
                      if row["docwsid"] not in seen_files]
        # Deselected top-level entries are forgotten, their local copy stays
        forget = set()
        for f in gone_folders:
            if f in excluded:
                forget |= self._subtree(old, f)
        forget_files = [r for r in gone_files if r["parent"] in forget or r["docwsid"] in excluded]
        gone_files = [r for r in gone_files if r not in forget_files]

        old_path = self._path_fn(old)
        new_path = self._path_fn(new)
        cur = {f: old_path(f) for f in old}
        cur[ROOT] = old_path(ROOT)

        # 1. moved/renamed folders, top-down so parents move first
        moved = [f for f in seen_folders if f in old and old_path(f) is not None
                 and new_path(f) is not None and old_path(f) != new_path(f)]
        for f in sorted(moved, key=lambda x: new_path(x).count("/")):
            self._move_folder(f, cur, new_path(f), new[f])

        # 2. new folders
        for f in sorted((f for f in seen_folders if f not in old),
                        key=lambda x: (new_path(x) or "").count("/")):
            rel = new_path(f)
            if rel is None:
                continue
            try:
                os.makedirs(_join(self.target, rel), exist_ok=True)
                m.put_folder(f, new[f]["docwsid"], new[f]["parent"], new[f]["name"], new[f].get("kind"))
                cur[f] = rel
            except (OSError, ValueError) as e:
                LOGGER.error("Could not create folder %s: %s", rel, e)
                self._failed(new[f]["parent"])
        m.commit()

        # 3. file moves — before deletions, so a file moved out of a folder
        # deleted in the same run is not recycled with it
        downloads = []
        for docwsid, (item, parent) in seen_files.items():
            parent_rel = new_path(parent)
            if parent_rel is None or parent not in cur:
                continue
            name = full_name(item)
            rel = parent_rel + "/" + name if parent_rel else name
            item["_mtime"] = _iso_ts(item.get("dateModified"))
            row = m.file(docwsid)
            if self.unavailable.get(docwsid) == item.get("etag"):
                p.unavailable += 1
                continue
            if row is None:
                downloads.append((item, parent, name, rel, None))
                continue
            cur_parent = cur.get(row["parent"])
            if cur_parent is not None:
                cur_rel = cur_parent + "/" + row["name"] if cur_parent else row["name"]
                if cur_rel != rel:
                    if not self._move_file(cur_rel, rel):
                        self._failed(parent)
                        continue
                    m.move_file(docwsid, parent, name, row["etag"])
                    row.update(parent=parent, name=name)
            if content_tag(row["etag"]) != content_tag(item.get("etag")):
                downloads.append((item, parent, name, rel, row))
            elif row["etag"] != item.get("etag"):
                m.move_file(docwsid, parent, name, item.get("etag"))
        m.commit()

        # 4. deletions
        self._delete(gone_folders, removed - forget, gone_files, old, cur)
        for f in forget:
            if f in old and old[f]["parent"] == ROOT:
                LOGGER.info("No longer selected, local copy kept: %s", cur.get(f))
            m.delete_folder(f)
        for row in forget_files:
            # The NAS copy stays; parked, so ticking it again later can tell
            # which side changed meanwhile
            m.park_file(row)
        # Subfolders of shared folders cannot be listed: never synced, and
        # parked so a NAS folder of the same name is not uploaded either
        for it, fid in shared_subs:
            if not m.parked(it["drivewsid"]):
                LOGGER.info("Folder inside a shared folder skipped (not supported yet): %s/%s",
                            new_path(fid) or "", full_name(it))
                m.park_file({"docwsid": it["drivewsid"], "parent": fid, "name": full_name(it)})
        m.commit()

        # 5. downloads — replacing many synced files at once is held back
        # like mass deletions (ransomware on a Mac encrypting iCloud Drive)
        replacing = [d for d in downloads if d[4] is not None]
        total = m.stats()["files"]
        if len(replacing) > BRAKE_MIN_FILES and len(replacing) > total * BRAKE_RATIO and not m.get("allow_changes"):
            n = len(replacing)
            LOGGER.warning("iCloud Drive: %d of %d files were changed in iCloud — held back "
                           "(confirm in the iCloud Drive tab)", n, total)
            p.pending_changes = n
            p.warnings.append("%d changes from iCloud held back" % n)
            m.set("pending_changes", n)
            for d in replacing:
                self.retry_folders.add(d[1])
            downloads = [d for d in downloads if d[4] is None]
            apple_id = (config_manager.get_account(self.account_id) or {}).get("apple_id", "")
            notifier.notify(self.account_id, "drive_changes", "drive_changes_title", "drive_changes_msg",
                            args=[apple_id, n], throttle_hours=24, apple_id=apple_id)
        elif replacing:
            m.set("allow_changes", None)
            m.set("pending_changes", None)
            notifier.clear_marker(self.account_id, "drive_changes")
        if not self.stopped():
            self._download_all(downloads)
        if full:
            # forget files that are gone from iCloud
            self.unavailable = {d: e for d, e in self.unavailable.items() if d in seen_files}
        m.set("unavailable", json.dumps(self.unavailable) if self.unavailable else None)
        m.set("allow_suspicious", None)

    def _failed(self, parent):
        """Count a failure; its folder is read again on the next run."""
        self.progress.failed += 1
        self.retry_folders.add(parent)

    @staticmethod
    def _subtree(folders, top):
        children = {}
        for f, v in folders.items():
            children.setdefault(v["parent"], []).append(f)
        out, stack = set(), [top]
        while stack:
            f = stack.pop()
            if f in out:
                continue
            out.add(f)
            stack.extend(children.get(f, []))
        return out

    @staticmethod
    def _path_fn(folders):
        """f -> its path below the target folder. iCloud Drive goes into
        "iCloud Drive/", app folders into "Apps/<app>/": both names are
        ours, so a folder of the user can never meet an app folder of the
        same name. Apps with the same name get their id appended."""
        memo = {ROOT: DRIVE_DIR}
        apps = sorted(f for f, v in folders.items() if v["parent"] == ROOT and v.get("kind") == "APP_LIBRARY")
        taken = set()
        for f in apps:
            name = folders[f]["name"]
            if name in taken:
                name = "%s (%s)" % (name, folders[f].get("docwsid") or f.rsplit(":", 1)[-1])
            taken.add(name)
            memo[f] = APPS_DIR + "/" + name

        def path(f, depth=0):
            if f in memo:
                return memo[f]
            v = folders.get(f)
            if not v or depth > 200:
                return None
            parent = path(v["parent"], depth + 1)
            res = None if parent is None else parent + "/" + v["name"]
            memo[f] = res
            return res
        return path

    def _move_folder(self, f, cur, dst_rel, info):
        src_rel = cur[f]
        try:
            src, dst = _join(self.target, src_rel), _join(self.target, dst_rel)
            if os.path.isdir(src) and not os.path.lexists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.rename(src, dst)
                LOGGER.info("Folder moved: %s -> %s", src_rel, dst_rel)
                self.progress.moved += 1
            elif not os.path.isdir(dst):
                os.makedirs(dst, exist_ok=True)
        except OSError as e:
            LOGGER.error("Could not move folder %s -> %s: %s", src_rel, dst_rel, e)
            self._failed(info["parent"])
            return
        prefix = src_rel + "/"
        for k, v in list(cur.items()):
            if v == src_rel:
                cur[k] = dst_rel
            elif v and v.startswith(prefix):
                cur[k] = dst_rel + v[len(src_rel):]
        self.m.put_folder(f, info["docwsid"], info["parent"], info["name"], info.get("kind"))

    def _move_file(self, src_rel, dst_rel):
        try:
            src, dst = _join(self.target, src_rel), _join(self.target, dst_rel)
        except ValueError as e:
            LOGGER.error("Could not move %s -> %s: %s", src_rel, dst_rel, e)
            return False
        if not os.path.lexists(src):
            return True  # nothing local to move (deleted here or moved already)
        if os.path.lexists(dst):
            dst = _conflict_path(dst)
            self.progress.conflicts += 1
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(src, dst)
            LOGGER.info("Moved: %s -> %s", src_rel, os.path.relpath(dst, self.target))
            self.progress.moved += 1
            return True
        except OSError as e:
            LOGGER.error("Could not move %s -> %s: %s", src_rel, dst_rel, e)
            return False

    # --- deletions ---

    def _local_unchanged(self, path, row):
        try:
            st = os.stat(path)
        except OSError:
            return True
        return (row.get("local_size") == st.st_size
                and abs((row.get("local_mtime") or 0) - st.st_mtime) < 2)

    def _delete(self, gone_folders, removed, gone_files, old, cur):
        m, p = self.m, self.progress
        tops = [f for f in gone_folders if f in removed]
        count = len(gone_files)
        if not count and not tops:
            return
        total = m.stats()["files"]
        allow = bool(m.get("allow_deletes"))
        if count > BRAKE_MIN_FILES and count > total * BRAKE_RATIO and not allow:
            LOGGER.warning("iCloud Drive: %d of %d files would be deleted locally — held back "
                           "(confirm in the iCloud Drive tab)", count, total)
            p.pending_deletes = count
            p.warnings.append("%d deletions held back" % count)
            m.set("needs_full", 1)
            m.set("pending_deletes", count)
            # Otherwise the held-back deletions sit unnoticed in the status
            apple_id = (config_manager.get_account(self.account_id) or {}).get("apple_id", "")
            notifier.notify(self.account_id, "drive_brake", "drive_brake_title", "drive_brake_msg",
                            args=[apple_id, count], throttle_hours=24, apple_id=apple_id)
            return
        m.set("allow_deletes", None)
        m.set("pending_deletes", None)
        # Deletions went through: the next brake must notify right away
        notifier.clear_marker(self.account_id, "drive_brake")
        keep = config_manager.get_drive_settings(self.account_id)["remote_delete"] == "keep"

        for f in sorted(tops, key=lambda x: (cur.get(x) or "").count("/")):
            rel = cur.get(f)
            if rel is None:
                continue
            try:
                path = _join(self.target, rel)
            except ValueError as e:
                LOGGER.warning("Deleted in iCloud, kept here: %s: %s", rel, e)
                continue
            if keep or not os.path.isdir(path) or os.path.islink(path):
                continue
            # Only files we synced and nobody changed may go; anything else
            # in the folder (local files, conflict copies, edits) stays
            ours = set()
            for sub in self._subtree(old, f):
                sub_rel = cur.get(sub)
                if sub_rel is None:
                    continue
                for r in m.files_in(sub):
                    try:
                        fp = _join(self.target, sub_rel + "/" + r["name"])
                    except ValueError:
                        continue  # not counted as ours: the folder stays
                    if os.path.lexists(fp) and self._local_unchanged(fp, r):
                        ours.add(fp)
            local = {os.path.join(dp, n) for dp, _dn, fn in os.walk(path) for n in fn}
            if local <= ours:
                if self._recycle(path, rel):
                    self.progress.deleted += len(ours)
                    LOGGER.info("Deleted in iCloud, moved to recycle bin: %s/", rel)
                continue
            LOGGER.warning("Deleted in iCloud, but %s/ holds files changed or added here — "
                           "those are kept", rel)
            for fp in sorted(ours):
                self._recycle(fp, os.path.relpath(fp, self.target))
        for row in gone_files:
            parent_rel = cur.get(row["parent"])
            if parent_rel is not None and row["parent"] not in removed:
                rel = parent_rel + "/" + row["name"] if parent_rel else row["name"]
                try:
                    path = _join(self.target, rel)
                except ValueError as e:
                    LOGGER.warning("Deleted in iCloud, kept here: %s: %s", rel, e)
                    path = None
                if keep or not path or not os.path.lexists(path):
                    pass
                elif not self._local_unchanged(path, row):
                    LOGGER.warning("Deleted in iCloud but changed here, kept: %s", rel)
                elif self._recycle(path, rel):
                    LOGGER.info("Deleted in iCloud, moved to recycle bin: %s", rel)
            m.delete_file(row["docwsid"])
        for f in removed:
            m.delete_folder(f)
        m.commit()

    def _recycle(self, path, rel, count=True):
        """Move to the share's #recycle (keeping the path inside the share),
        or to .icloudsync-trash/<date>/ when the recycle bin is off."""
        share = _share_root(self.target)
        if share and os.path.isdir(os.path.join(share, "#recycle")):
            inside = os.path.relpath(os.path.realpath(path), share)
            trash = os.path.join(share, "#recycle")
            dst = os.path.join(trash, inside)
        else:
            trash = self.target
            dst = os.path.join(self.target, TRASH_DIR, time.strftime("%Y-%m-%d"), rel)
        dst = _unique(dst)
        try:
            path_guard.check_parent(trash, dst)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(path, dst)
        except OSError as e:
            LOGGER.error("Could not move %s to the recycle bin: %s", rel, e)
            self.progress.failed += 1
            return False
        if count and not os.path.isdir(dst):
            self.progress.deleted += 1
        return True

    # --- downloads ---

    def _download_all(self, downloads):
        p = self.progress
        if not downloads:
            return
        p.phase = "download"
        p.files_total = len(downloads)
        p.bytes_total = sum(d[0].get("size") or 0 for d in downloads)
        p.save()
        path_guard.drop_link(self.tmp_dir)
        os.makedirs(self.tmp_dir, exist_ok=True)
        lock = threading.Lock()

        def on_bytes(n):
            with lock:
                p.bytes_done += n

        # Asking for each file's download URL costs ~0.5 s, more than most
        # small files take to load: the first worker to need one fetches it
        # for the next 100 files in one request
        urls, url_lock = {}, threading.Lock()
        order, pos = [], {}  # the files really downloaded, filled below

        def url_for(item):
            with url_lock:
                if item["docwsid"] not in urls:
                    i = pos[item["docwsid"]]
                    batch = [it for it in order[i:i + URL_PREFETCH]
                             if it["docwsid"] not in urls and (it.get("zone") or ZONE) == ZONE]
                    try:
                        urls.update(self.drive.download_urls(batch))
                    except Exception as e:
                        LOGGER.info("Download URLs in one request failed (%s), asking one by one", e)
                    for it in batch:
                        urls.setdefault(it["docwsid"], None)
                return urls.pop(item["docwsid"], None)

        def work(d):
            item, _parent, _name, rel, _row = d
            part = os.path.join(self.tmp_dir, "%s.%s.part" % (item["docwsid"], content_tag(item.get("etag"))))
            path_guard.drop_link(part)
            self.drive.download(item, part, should_stop=self.stopped, on_bytes=on_bytes, url=url_for(item))
            return part

        todo = []
        for d in downloads:
            item, parent, name, rel, row = d
            try:
                dest = _join(self.target, rel)
            except ValueError as e:
                LOGGER.error("Skipped %s: %s", rel, e)
                p.failed += 1
                continue
            if os.path.lexists(dest) and not self._make_room(dest, rel, item, parent, name, row):
                continue
            todo.append(d)
        if not self._space_ok(todo):
            return
        order.extend(d[0] for d in todo)
        pos.update((it["docwsid"], i) for i, it in enumerate(order))
        # Copies already there were adopted above: count real downloads only
        p.files_total = len(todo)
        p.bytes_total = sum(d[0].get("size") or 0 for d in todo)
        p.save()

        try:
            workers = max(1, min(8, int(self.settings.get("parallel") or PARALLEL_DOWNLOADS)))
        except (TypeError, ValueError):
            workers = PARALLEL_DOWNLOADS
        suspects = []
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="drive-%s" % self.account_id) as pool:
            futures = {pool.submit(work, d): d for d in todo}
            cancelled = False
            for fut in as_completed(futures):
                item, parent, name, rel, _row = futures[fut]
                try:
                    part = fut.result()
                    # Encrypted by ransomware in iCloud? Then it stays out
                    reason = None if self.allow_suspicious else drive_guard.suspicious(part, name)
                    if reason:
                        os.remove(part)
                        suspects.append(rel)
                        self.retry_folders.add(parent)
                        LOGGER.warning("Not put on the NAS, looks encrypted (%s): %s", reason, rel)
                        if len(suspects) >= drive_guard.SUSPECT_LIMIT and not self.abort:
                            self.ransom("icloud", suspects)
                        continue
                    self._install(part, item, parent, name, rel, keep_old=_row is not None)
                    p.files_done += 1
                except (DownloadStopped, CancelledError):
                    # stopped mid-file, or cancelled before it started
                    pass
                except NotDownloadable:
                    p.unavailable += 1
                    self.unavailable[item["docwsid"]] = item.get("etag")
                    LOGGER.warning("Cannot be downloaded from iCloud (in a folder another Apple ID shares?), "
                                   "skipped until it changes: %s", rel)
                except Exception as e:
                    problem = self._write_problem(e)
                    if problem:
                        self.retry_folders.add(parent)
                        self._abort(problem)
                    else:
                        LOGGER.error("Download failed: %s: %s", rel, e)
                        self._failed(parent)
                p.current = rel
                p.save_throttled()
                if not cancelled and self.stopped():
                    # Once: the loop goes on through every cancelled future,
                    # and cancelling all of them each time took hours with
                    # 300,000 queued files (#15)
                    cancelled = True
                    for other in futures:
                        other.cancel()
        self._clean_tmp()

    def _space_ok(self, todo):
        """Hold all downloads back when they would fill the target volume
        (less than SPACE_RESERVE left), until the user frees space, changes
        the selection or confirms. Their folders are read again later."""
        m, p = self.m, self.progress
        need = 0
        for item, _parent, _name, _rel, _row in todo:
            part = os.path.join(self.tmp_dir, "%s.%s.part" % (item["docwsid"], content_tag(item.get("etag"))))
            try:
                have = os.path.getsize(part)
            except OSError:
                have = 0
            need += max(0, (item.get("size") or 0) - have)
        try:
            st = os.statvfs(self.target)
            free = st.f_bavail * st.f_frsize
        except OSError:
            return True  # unknown: the write errors will tell
        if need <= free - SPACE_RESERVE:
            m.set("space_short", None)
            m.set("allow_low_space", None)
            notifier.clear_marker(self.account_id, "drive_space")
            return True
        if m.get("allow_low_space"):
            LOGGER.warning("iCloud Drive: %s to download, %s free — continuing as confirmed",
                           _size(need), _size(free))
            return True
        LOGGER.warning("iCloud Drive: %d file(s) with %s to download, but only %s free on the target "
                       "volume — downloads held back (confirm in the iCloud Drive tab)",
                       len(todo), _size(need), _size(free))
        p.space_need, p.space_free = need, free
        p.files_total = p.bytes_total = 0
        m.set("space_short", json.dumps({"need": need, "free": free}))
        for d in todo:
            self.retry_folders.add(d[1])
        apple_id = (config_manager.get_account(self.account_id) or {}).get("apple_id", "")
        notifier.notify(self.account_id, "drive_space", "drive_space_title", "drive_space_msg",
                        args=[apple_id, _size(need), _size(free)], throttle_hours=24, apple_id=apple_id)
        return False

    def _make_room(self, dest, rel, item, parent, name, row):
        """A file is already at dest. True = download over it (after moving
        a locally changed one aside), False = nothing to download."""
        st = os.stat(dest)
        parked = self.m.parked(item["docwsid"]) if row is None else None
        if parked and (parked["parent"], parked["name"]) == (parent, name):
            # Ticked again: the copy kept when it was unticked. Compare both
            # sides with the state they had then.
            same_here = parked.get("local_size") == st.st_size and                 abs((parked.get("local_mtime") or 0) - st.st_mtime) < 2
            same_there = content_tag(parked.get("etag")) == content_tag(item.get("etag"))
            if same_here and same_there:
                self.m.put_file(item, parent, name, st)
                self.m.commit()
                return False
            if same_here:
                self.m.unpark(item["docwsid"])
                return True  # only iCloud changed: replace the old copy
            if same_there:
                # Only the NAS copy changed: keep it. The row holds the state
                # from before, so it counts as changed here (two-way uploads it)
                self.m.put_file(item, parent, name, _Stat(parked))
                self.m.commit()
                LOGGER.info("Selected again, changed here meanwhile — kept: %s", rel)
                return False
            self.m.unpark(item["docwsid"])  # both changed: conflict copy below
        elif row is None:
            # Unknown to us: a copy from an earlier, interrupted run or one
            # the user put there. Same size and date -> adopt it.
            if abs(st.st_mtime - item["_mtime"]) < 2 and (
                    st.st_size == item.get("size") or _package_copy(dest, item)):
                self.m.put_file(item, parent, name, st)
                self.m.commit()
                return False
        elif self._local_unchanged(dest, row):
            return True
        aside = _conflict_path(dest)
        try:
            os.rename(dest, aside)
            LOGGER.warning("Changed in iCloud and here — local version kept as %s",
                           os.path.relpath(aside, self.target))
            self.progress.conflicts += 1
            return True
        except OSError as e:
            LOGGER.error("Could not keep the local version of %s: %s", rel, e)
            self.progress.failed += 1
            return False

    def _install(self, part, item, parent, name, rel, keep_old=False):
        dest = _join(self.target, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if keep_old and os.path.isfile(dest):
            # The version it replaces goes to the recycle bin, not lost
            # (also when iCloud brings an unwanted change)
            self._recycle(dest, rel, count=False)
        if item["_mtime"]:
            os.utime(part, (item["_mtime"], item["_mtime"]))
        fs_mode.ensure_readable(part)
        os.replace(part, dest)
        self.m.put_file(item, parent, name, os.stat(dest))
        self.m.commit()

    def _clean_tmp(self):
        """Drop part files nobody resumed for a week."""
        try:
            for n in os.listdir(self.tmp_dir):
                path = os.path.join(self.tmp_dir, n)
                if time.time() - os.path.getmtime(path) > 7 * 86400:
                    os.remove(path)
            if not os.listdir(self.tmp_dir):
                os.rmdir(self.tmp_dir)
        except OSError:
            pass

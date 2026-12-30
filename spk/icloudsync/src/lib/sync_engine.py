"""
Sync Engine — downloads photos from iCloud to local storage.

Uses the sync manifest (SQLite) for deduplication and the config
for folder structure. Always fetches the live photo list from Apple
(never relies on cached album counts).
"""
import contextlib
import errno
import fcntl
import logging
import os
import stat
import time
import json
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from queue import Queue
import requests

import album_relations
import config_manager
import fs_mode
import photo_outcome
import icloud_client
import path_guard
import photo_check
import space_saver
import sync_manifest
import xmp_sidecar
import heic_converter
import photo_space

LOGGER = logging.getLogger("sync_engine")


def migrate_album_keys(account_id, legacy_keys, selected=None, library=None):
    """Move name-keyed album selections and manifest rows to path keys (#81).

    `selected` (an in-memory copy of the selection) is updated as well.
    """
    try:
        moved = config_manager.migrate_album_keys(
            account_id, legacy_keys, library=library)
    except Exception:
        LOGGER.exception("Album key migration failed")
        return {}
    for old, new in moved.items():
        if selected is not None and old in selected:
            selected.setdefault(new, selected.pop(old))
        try:
            rows = sync_manifest.rename_album(account_id, old, new)
        except Exception:
            LOGGER.exception("Manifest migration failed for album %r", old)
            rows = 0
        LOGGER.info("Migrated album %r -> %r (%d manifest rows)", old, new, rows)
    return moved


def _remove_album_from_cache(account_id, album_name):
    """Remove a stale album from the album_cache.json."""
    try:
        cache_path = os.path.join(config_manager.get_account_dir(account_id), "album_cache.json")
        with open(cache_path, "r") as f:
            cache = json.load(f)
        changed = False
        for key in ("counts", "types", "parents", "names"):
            if album_name in cache.get(key, {}):
                cache[key].pop(album_name)
                changed = True
        if changed:
            cache["updated"] = int(time.time())
            with open(cache_path, "w") as f:
                json.dump(cache, f)
            LOGGER.info("Removed stale album %r from cache", album_name)
    except Exception:
        pass


SHARED_DIR = "Shared"
SHARED_ALBUMS_DIR = "Shared Albums"

_OLD_DIR_NAMES = {
    "Meine Mediathek": "",
    "Geteilte Mediathek": SHARED_DIR,
    "Personal Library": "",
    "Shared Library": SHARED_DIR,
}


def _cached_album_name(account_id, cache_key):
    """Name of an album as the Albums tab showed it last, or None."""
    try:
        with open(os.path.join(config_manager.get_account_dir(account_id), "album_cache.json")) as f:
            return json.load(f)["names"].get(cache_key)
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def _plan_shared_albums(account_id, photos_svc, sync_config, plan, progress):
    """Add the ticked Shared Albums to the plan. Returns {key: album name}.

    Their key is an id, because the names are chosen by other people: they can
    be the same as those of own albums, and they can change.
    """
    selected = [k for k, on in sync_config.get("shared_albums", {}).get("selected", {}).items() if on]
    if not selected:
        return {}
    titles, problems = {}, []
    try:
        albums = photos_svc.shared_albums
    except Exception as e:
        LOGGER.warning("Shared albums could not be read", exc_info=True)
        problems.append("The shared albums could not be read: %s" % e)
        selected = []
    for key in selected:
        album = albums.get(key)
        if not album:
            # The tick stays: files that are no longer updated should not go
            # unnoticed, and Apple's list can be wrong for once
            name = _cached_album_name(account_id, "sa:" + key) or key
            LOGGER.warning("Shared album %r (%s) is not in iCloud any more", name, key)
            problems.append("Shared album not found in iCloud: %s" % name)
            continue
        try:
            count = album.photo_count or 0
        except Exception as e:
            LOGGER.warning("Shared album %r could not be read", album.name, exc_info=True)
            problems.append("The shared albums could not be read: %s" % e)
            continue
        titles[key] = album.name
        plan.append((key, "shared_albums", _sanitize_path_component(album.name), count, 0))
    if problems:
        progress.warnings = (progress.warnings or []) + problems
    return titles


def _migrate_manifest_paths(account_id, target_dir):
    """One-time migration: rewrite old library-subfolder paths to flat layout."""
    marker = os.path.join(config_manager.get_account_dir(account_id), ".paths_migrated")
    if os.path.exists(marker):
        return
    try:
        conn = sync_manifest._connect(account_id)
        try:
            rows = conn.execute(
                "SELECT rowid, local_path FROM synced_photos"
            ).fetchall()
            updates = []
            for row in rows:
                path = row["local_path"]
                if not path.startswith(target_dir):
                    continue
                rel = path[len(target_dir):].lstrip(os.sep)
                parts = rel.split(os.sep)
                if len(parts) >= 2 and parts[0] in _OLD_DIR_NAMES:
                    replacement = _OLD_DIR_NAMES[parts[0]]
                    if replacement:
                        new_rel = os.path.join(replacement, *parts[1:])
                    else:
                        new_rel = os.path.join(*parts[1:])
                    new_path = os.path.join(target_dir, new_rel)
                    if new_path != path:
                        updates.append((new_path, row["rowid"]))
            if updates:
                conn.executemany(
                    "UPDATE synced_photos SET local_path=? WHERE rowid=?",
                    updates
                )
                conn.commit()
                LOGGER.info("Manifest migration: updated %d paths", len(updates))
        finally:
            conn.close()
    except Exception:
        LOGGER.exception("Manifest migration failed")
    try:
        with open(marker, "w") as f:
            f.write("migrated\n")
    except Exception:
        pass


def _sanitize_path_component(name):
    """Remove path traversal and dangerous characters from a single path component."""
    if not name:
        return "unknown"
    name = name.replace("/", "_").replace("\\", "_")
    name = name.replace("\x00", "").replace("\r", "").replace("\n", "")
    while ".." in name:
        name = name.replace("..", "")
    name = name.strip(". ")
    return name or "unknown"


def _safe_join(base, *parts):
    """Join paths and verify the result stays inside base."""
    result = os.path.join(base, *parts)
    result = os.path.realpath(result)
    base = os.path.realpath(base)
    if not result.startswith(base + os.sep) and result != base:
        raise ValueError("Path traversal detected: %s escapes %s" % (result, base))
    return result


# Folders a download was refused in because the package user may not write
# there: subfolders made by other programs, without the rights the target
# folder gives (#34). The UI can apply the rights to them.
NO_WRITE = "%d folder(s) below %s cannot be written by iCloud Sync"
_no_write_lock = threading.Lock()
_no_write_dirs = set()


def _note_no_write(path):
    with _no_write_lock:
        _no_write_dirs.add(path)


def _take_no_write(target_dir):
    """The folders below target_dir noted in this run, forgotten afterwards."""
    root = os.path.normpath(target_dir) + os.sep
    with _no_write_lock:
        found = {d for d in _no_write_dirs if d.startswith(root)}
        _no_write_dirs.difference_update(found)
    return found


def _makedirs_safe(path, mode=0o755):
    """Create directories without following symlinks in intermediate components.

    Raises _DiskFullError on ENOSPC/EDQUOT so callers can abort early.
    """
    parts = []
    head = path
    while True:
        head, tail = os.path.split(head)
        if not tail:
            break
        parts.append(tail)
        if os.path.isdir(head):
            break
    parts.reverse()
    current = head
    for part in parts:
        current = os.path.join(current, part)
        if os.path.islink(current):
            os.remove(current)
        if not os.path.isdir(current):
            try:
                os.mkdir(current, mode)
            except FileExistsError:
                # A parallel download created it a moment ago
                if not os.path.isdir(current) or os.path.islink(current):
                    raise
            except OSError as e:
                if _is_disk_full_error(e):
                    raise _DiskFullError(str(e)) from e
                raise


class _UrlExpiredError(Exception):
    """Raised when an iCloud CDN URL returns 410 Gone (expired)."""
    pass


_URL_EXPIRY_BUFFER = 300  # refresh URLs expiring within 5 minutes


def _url_expiry_time(url):
    """Extract the expiry unix timestamp from an iCloud CDN URL's 'e=' param.

    Returns the timestamp as int, or 0 if not parseable.
    """
    if not url:
        return 0
    try:
        start = url.find("&e=")
        if start < 0:
            start = url.find("?e=")
        if start < 0:
            return 0
        start += 3
        end = url.find("&", start)
        return int(url[start:end] if end > start else url[start:])
    except (ValueError, IndexError):
        return 0


# Network retry settings
_NET_RETRY_MAX = 5           # max pause/retry cycles per album batch run
_NET_RETRY_INTERVAL = 30     # seconds between connectivity checks
_NET_CONSECUTIVE_FAIL = 30   # consecutive download failures before pausing


def _check_connectivity():
    """Return True if we can reach Apple's CDN (lightweight HEAD request)."""
    try:
        r = requests.head("https://www.apple.com", timeout=10)
        return r.status_code < 500
    except Exception:
        return False


class _DiskFullError(Exception):
    """Raised when ENOSPC is detected during download."""
    pass


_DISK_FULL_ERRNOS = frozenset([
    errno.ENOSPC,    # 28 — No space left on device
    errno.EDQUOT,    # 122 — Disk quota exceeded
])


def _is_disk_full_error(exc):
    """Return True if the exception indicates disk/quota exhaustion."""
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in _DISK_FULL_ERRNOS:
        return True
    return False


def _is_permanent_api_error(exc):
    """Return True if the exception is a permanent API error (don't retry)."""
    from pyicloud_ipd.exceptions import PyiCloudAPIResponseException
    if isinstance(exc, PyiCloudAPIResponseException):
        return getattr(exc, "code", "") in ("BAD_REQUEST",)
    return False


def _is_connection_error(exc):
    """Return True if the exception indicates a real connectivity problem."""
    if isinstance(exc, requests.exceptions.ConnectionError):
        return True
    if isinstance(exc, requests.exceptions.Timeout):
        return True
    if isinstance(exc, OSError):
        if getattr(exc, "errno", None) in _DISK_FULL_ERRNOS:
            return False
        if isinstance(exc, (ConnectionRefusedError, ConnectionResetError,
                            ConnectionAbortedError, BrokenPipeError)):
            return True
    return False


def _wait_for_connectivity(account_id, max_cycles=_NET_RETRY_MAX):
    """Block until network is available or max_cycles exhausted.

    Checks connectivity immediately first — if the network is fine,
    returns True without any delay.
    Returns True if connectivity is available, False if we gave up.
    """
    if _check_connectivity():
        LOGGER.info("Network check: connectivity OK, resuming immediately")
        return True
    for cycle in range(max_cycles):
        LOGGER.info("Network check %d/%d — waiting %ds...",
                    cycle + 1, max_cycles, _NET_RETRY_INTERVAL)
        time.sleep(_NET_RETRY_INTERVAL)
        if should_stop(account_id):
            return False
        if _check_connectivity():
            LOGGER.info("Network restored after %d checks", cycle + 1)
            return True
    LOGGER.warning("Network still down after %d checks, giving up", max_cycles)
    return False

# Map folder structure config values to strftime-like path builders
FOLDER_BUILDERS = {
    "year_month_day": lambda ts: _ts_path(ts, "%Y/%m/%d"),
    "year_month": lambda ts: _ts_path(ts, "%Y/%m"),
    "year": lambda ts: _ts_path(ts, "%Y"),
    "flat": lambda ts: "",
}


def _ts_path(timestamp_ms, fmt):
    """Convert CloudKit assetDate (ms since Unix epoch) to a folder path."""
    if not timestamp_ms:
        return "unknown"
    return time.strftime(fmt, time.localtime(timestamp_ms / 1000.0))


def _build_filename(photo, config):
    """Build the filename for a photo based on config."""
    if config.get("filenames") == "date_based" and photo.created:
        raw_ext = os.path.splitext(photo.filename)[1]
        ext = ("." + _sanitize_path_component(raw_ext)) if raw_ext else ".jpg"
        return time.strftime("%Y-%m-%d_%H%M%S", time.localtime(photo.created / 1000.0)) + ext
    return _sanitize_path_component(photo.filename)


def _name_taken(path, dir_cache=None):
    """True if path exists, or a name differing only in case does.

    btrfs is case-sensitive, but SMB/AFP clients and Synology Drive are not:
    writing IMG_1.heic next to IMG_1.HEIC makes Drive rename ours to
    *_Conflict, the next sync finds it missing and downloads it again —
    every run, forever (see #85).

    dir_cache maps directory -> set of lowercased entry names, so large
    flat folders are listed once per sync instead of once per photo.
    """
    if os.path.lexists(path):
        return True
    d, name = os.path.split(path)
    if dir_cache is None:
        dir_cache = {}
    names = dir_cache.get(d)
    if names is None:
        try:
            names = {n.lower() for n in os.listdir(d)}
        except OSError:
            names = set()
        dir_cache[d] = names
    return name.lower() in names


def _remember_name(path, dir_cache):
    """Record a path we are about to create in the _name_taken cache."""
    if dir_cache is None:
        return
    d, name = os.path.split(path)
    if d in dir_cache:
        dir_cache[d].add(name.lower())


def _output_paths(path, extra_exts=()):
    """path plus the sibling files a download will produce (e.g. the .jpg
    written by HEIC conversion)."""
    base = os.path.splitext(path)[0]
    return [path] + [base + e for e in extra_exts]


def _resolve_conflict(path, config, synced_this_run=None, dir_cache=None,
                      extra_exts=()):
    """Handle file conflicts. Returns final path or None to skip.

    synced_this_run: set of paths downloaded in this sync run.
    If a conflict is with a file we just created (same name, different photo),
    always rename regardless of config to avoid data loss.

    extra_exts: extensions of files the download will also create next to
    path — HEIC→JPG conversion writes <base>.jpg, which must be free too.

    Names are compared case-insensitively (see _name_taken).
    """
    def taken(p):
        return any(_name_taken(o, dir_cache) for o in _output_paths(p, extra_exts))

    if not taken(path):
        return path

    conflict = config.get("conflict", "skip")

    # If the existing file was created in this same sync run,
    # always rename to avoid losing a different photo with the same name
    if synced_this_run and any(o in synced_this_run
                               for o in _output_paths(path, extra_exts)):
        conflict = "rename"

    if conflict == "overwrite":
        # Only overwrite exact matches — a case variant is a different
        # file on disk and writing next to it would create the clash.
        if not any(_name_taken(o, dir_cache) and not os.path.lexists(o)
                   for o in _output_paths(path, extra_exts)):
            return path
        conflict = "rename"
    if conflict == "skip":
        return None
    if conflict == "rename":
        base, ext = os.path.splitext(path)
        i = 1
        while taken("%s_%d%s" % (base, i, ext)):
            i += 1
        return "%s_%d%s" % (base, i, ext)
    return None


def _download_file(url, dest_path, root, session=None, mtime=None):
    """Download a file from URL to dest_path, which must lie inside root.

    Writes to dest_path + ".part" first, then atomically renames on success.
    A partial download therefore can never be mistaken for a complete file
    by the next sync's existence check. mtime (seconds), the photo's date,
    is set before the rename: Synology Photos may read the file the moment
    it appears, and its shared space never picks up a later change (#4).

    Raises _DiskFullError immediately on ENOSPC/EDQUOT (no retry).
    """
    dest_dir = os.path.dirname(dest_path)
    path_guard.check_parent(root, dest_path)
    try:
        _makedirs_safe(dest_dir)
    except PermissionError as e:
        _note_no_write(dest_dir)
        LOGGER.error("Download failed for %s: %s", dest_path, e)
        return False
    # Readable for File Station — without dropping the share's ACL
    fs_mode.ensure_readable(dest_dir, folder=True)
    tmp_path = dest_path + ".part"
    # (connect, read) — a read timeout makes iter_content() give up when
    # the stream goes silent, so a rate-limited/stalled chunk can't pin
    # a worker thread forever and block the whole batch.
    timeout = (15, 30)
    last_err = None
    for attempt in range(3):
        try:
            r = (session or requests).get(url, timeout=timeout, stream=True)
            if r.status_code == 410:
                raise _UrlExpiredError("410 Gone for url: %s" % url)
            r.raise_for_status()
            path_guard.check_parent(root, tmp_path)
            path_guard.drop_link(tmp_path)
            with open(tmp_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            path_guard.check(root, tmp_path)
            fs_mode.ensure_readable(tmp_path)
            if mtime:
                try:
                    os.utime(tmp_path, (mtime, mtime))
                except OSError:
                    pass  # _apply_photo_date tries again; the photo matters more
            os.replace(tmp_path, dest_path)
            return True
        except _UrlExpiredError:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise
        except Exception as e:
            if _is_disk_full_error(e):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
                raise _DiskFullError(str(e)) from e
            last_err = e
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            if isinstance(e, PermissionError):
                _note_no_write(dest_dir)  # trying again does not help
                break
            time.sleep(1 + attempt * 2)
    LOGGER.error("Download failed for %s after retries: %s", dest_path, last_err)
    return False


def _apply_photo_date(path, created_ms, root, current_mtime=None):
    """Set a file's mtime to the photo's iCloud date.

    Photos without EXIF date (screenshots, WhatsApp images) otherwise show
    the download day in Synology Photos and Immich (#91). Skipped when
    `current_mtime` already matches, so existing files cost no write.
    """
    if not created_ms:
        return False
    ts = created_ms / 1000.0
    if current_mtime is not None and abs(current_mtime - ts) < 1:
        return False
    try:
        path_guard.check(root, path)
        os.utime(path, (ts, ts))
        return True
    except OSError as e:
        # Existing files are retried on every sync — don't warn each time
        log = LOGGER.debug if current_mtime is not None else LOGGER.warning
        log("Could not set file date for %s: %s", path, e)
        return False


def _writable(path):
    """Return True if the current user can create files under `path`.

    Creates the directory if missing (best-effort); a failure at any stage
    means the sync cannot proceed against this target.
    """
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".icloudphotos_write_test")
        path_guard.drop_link(probe)
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except OSError as e:
        LOGGER.error("Write test failed for %s: %s", path, e)
        _log_path_diagnostics(path)
        return False


def _get_mount_info(path):
    """Return (mountpoint, fstype, mount_options) for the given path, or Nones."""
    try:
        real = os.path.realpath(path)
        best_mp, best_fs, best_opts = "/", "unknown", ""
        with open("/proc/mounts", "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 4:
                    continue
                mp, fs, opts = parts[1], parts[2], parts[3]
                if real == mp or real.startswith(mp.rstrip("/") + "/"):
                    if len(mp) > len(best_mp):
                        best_mp, best_fs, best_opts = mp, fs, opts
        return best_mp, best_fs, best_opts
    except Exception:
        return None, None, None


def _log_path_diagnostics(path):
    """Log detailed permission info so support requests are actionable."""
    import grp
    import pwd
    try:
        uid = os.getuid()
        try:
            uname = pwd.getpwuid(uid).pw_name
        except KeyError:
            uname = str(uid)
        gids = os.getgroups()
        gnames = []
        for g in gids:
            try:
                gnames.append(grp.getgrgid(g).gr_name)
            except KeyError:
                gnames.append(str(g))
        LOGGER.error("  Running as: uid=%s(%s) groups=%s", uid, uname, ",".join(gnames))
    except Exception:
        pass

    # Log filesystem type and mount options
    mp, fs, opts = _get_mount_info(path)
    if mp:
        LOGGER.error("  Filesystem: mountpoint=%s type=%s opts=%s", mp, fs, opts)

    # Walk up the path tree to find where permissions diverge.
    parts = path.rstrip("/")
    while parts and parts != "/":
        try:
            st = os.stat(parts)
            try:
                owner = pwd.getpwuid(st.st_uid).pw_name
            except (KeyError, Exception):
                owner = str(st.st_uid)
            try:
                group = grp.getgrgid(st.st_gid).gr_name
            except (KeyError, Exception):
                group = str(st.st_gid)
            mode = oct(st.st_mode)[-3:]
            r = os.access(parts, os.R_OK)
            w = os.access(parts, os.W_OK)
            x = os.access(parts, os.X_OK)
            LOGGER.error("  %s  owner=%s:%s mode=%s access=r%s/w%s/x%s",
                         parts, owner, group, mode, r, w, x)
        except OSError:
            LOGGER.error("  %s  does not exist", parts)
        parts = os.path.dirname(parts)


def _volume_exists(vol_mount):
    """Return True if /volumeN is a real data volume.

    The point of this check is to prevent writing to the root filesystem
    (system partition overflow) when the volume doesn't exist. ismount()
    alone is too strict: it returns False for symlinked volumes (e.g.
    /volume1 -> /volume2 after a pool migration) and can fail on exotic
    setups even though the volume is perfectly valid (see issue #67).
    A device comparison against / covers those cases — anything that
    lives on a different device than the system partition is safe.
    """
    if not os.path.isdir(vol_mount):
        return False
    if os.path.ismount(vol_mount):
        return True
    try:
        return os.stat(vol_mount).st_dev != os.stat("/").st_dev
    except OSError:
        # Cannot verify — let the later writability check decide instead
        # of locking the user out on a stat error.
        return True


def _resolve_target_dir(path, account_id=None):
    """Resolve a DSM FileChooser path to the actual filesystem path.

    FileChooser returns virtual share paths:
      /home/Test     -> <volume>/homes/<user>/Test  (special: "home" share = "homes" dir)
      /photo/iCloud  -> <volume>/photo/iCloud
      /volume1/...   -> already absolute, pass through
    """
    if not path:
        return path
    if path.startswith("/volume"):
        # Verify the volume actually exists to prevent writing to the
        # root filesystem (system partition).
        parts = path.split("/")
        volume_mount = "/" + parts[1]  # e.g. "/volume1"
        if not _volume_exists(volume_mount):
            return "__INVALID_VOLUME__:" + path
        return path

    # /home/... is a per-user virtual share -- maps to <volume>/homes/<user>/...
    if path.startswith("/home/") or path == "/home":
        sub = path[5:].lstrip("/")
        dsm_user = ""
        if account_id:
            acc = config_manager.get_account(account_id) or {}
            dsm_user = acc.get("dsm_user", "")
        if not dsm_user:
            dsm_user = os.environ.get("REMOTE_USER", "") or os.environ.get("HTTP_X_SYNO_USER", "")
        if dsm_user:
            return os.path.join(config_manager.DEFAULT_VOLUME, "homes", dsm_user, sub)
        return "__UNRESOLVED_HOME__:" + path

    # Other shared folders: look up which volume the share lives on
    parts = path.strip("/").split("/", 1)
    share_name = parts[0]
    sub_path = parts[1] if len(parts) > 1 else ""
    try:
        import subprocess
        result = subprocess.run(
            ["/usr/syno/sbin/synoshare", "--get", share_name],
            capture_output=True, text=True, timeout=5
        )
        for line in result.stdout.splitlines():
            if line.strip().startswith("Path"):
                real_share = line.split("[", 1)[-1].rstrip("]").strip()
                if real_share:
                    return os.path.join(real_share, sub_path) if sub_path else real_share
    except Exception:
        pass
    return config_manager.DEFAULT_VOLUME + path


class SyncProgress:
    """Tracks sync progress for status reporting."""

    def __init__(self, account_id):
        self.account_id = account_id
        self.status = "idle"  # idle, syncing, error, complete
        self.current_album = ""
        self.total_photos = 0
        self.synced_photos = 0
        self.skipped_photos = 0
        self.failed_photos = 0
        # Photos Apple listed: {(folder_key, album_name): number}
        self.listed = {}
        self.started_at = 0
        self.finished_at = 0
        self.sidecars = None  # xmp_sidecar.Collector if switched on, not saved
        self.error = ""
        self.warnings = []
        # While files go to Immich: see _UploadMeter
        self.immich = None
        # Existing files whose date was corrected — tells the Immich scan
        # trigger that a run changed something even without downloads
        self.files_changed = 0
        # For photo_outcome, not saved
        self.transient = False  # the error: network or Apple not reachable
        self.unread = ""  # the first list that could not be read, as a warning
        self._last_save_ts = 0.0

    def list_unread(self, warning):
        """A list could not be read: its photos are neither saved nor counted
        as failed, so the run must not pass for a success."""
        self.warnings = (self.warnings or []) + [warning]
        self.unread = self.unread or warning

    def to_dict(self):
        d = {
            "status": self.status,
            "current_album": self.current_album,
            "total_photos": self.total_photos,
            "synced_photos": self.synced_photos,
            "skipped_photos": self.skipped_photos,
            "failed_photos": self.failed_photos,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
        }
        if self.warnings:
            d["warnings"] = self.warnings
        if self.immich:
            d["immich"] = self.immich
        return d

    def save(self):
        """Persist progress to a JSON file for status queries.

        Atomic write because the UI polls this file while the sync writes
        it ~once per second; without atomicity the poll occasionally hits
        a half-written file and crashes the status handler.
        """
        path = os.path.join(config_manager.get_account_dir(self.account_id), "sync_progress.json")
        try:
            config_manager.atomic_write_json(path, self.to_dict())
            self._last_save_ts = time.time()
        except Exception:
            LOGGER.exception("SyncProgress.save failed for %s", self.account_id)

    def save_throttled(self, min_interval=1.0):
        """Save only if more than min_interval seconds since last save.
        Use in tight loops (per-photo dedup) to avoid thousands of writes.
        The UI polls at ~2s intervals, so 1s granularity is plenty."""
        if time.time() - self._last_save_ts >= min_interval:
            self.save()

    @staticmethod
    def load(account_id):
        path = os.path.join(config_manager.get_account_dir(account_id), "sync_progress.json")
        try:
            with open(path, "r") as f:
                data = json.load(f)
            p = SyncProgress(account_id)
            for k, v in data.items():
                if hasattr(p, k):
                    setattr(p, k, v)
            return p
        except (FileNotFoundError, json.JSONDecodeError):
            return SyncProgress(account_id)


def runner_alive(account_id):
    """Return True if a sync is currently running for this account.

    Probes the per-account flock: if it can be acquired non-blocking, no
    one is syncing; if not, a sync holds it (regardless of whether that's
    a sync_runner.py subprocess or a scheduler thread in our own process).
    This replaces a prior /proc cmdline scan which only matched
    sync_runner.py and mis-flagged scheduler-run syncs as crashed.

    Fails closed (returns False) when the lock file cannot be opened so
    that a permission error or missing file never permanently blocks the
    user from changing settings.  The caller (heal_stale_progress) will
    then reset the stale progress, which is the safer default: a
    false-negative here at most allows a concurrent config write during
    the rare window of an active sync, whereas a false-positive locks
    the user out entirely (see #32).
    """
    lock_path = os.path.join(config_manager.get_account_dir(account_id), ".sync.lock")
    if not os.path.exists(os.path.dirname(lock_path)):
        return False
    fd = None
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True  # lock held → sync is running
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        return False
    except OSError:
        LOGGER.warning("Cannot probe sync lock for %s — assuming no runner", account_id)
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


_STALE_PROGRESS_SECONDS = 600  # 10 minutes without a heartbeat → stale


def heal_stale_progress(progress):
    """If progress claims syncing/starting but no runner exists, flip to
    'stopped' and persist. Returns True if a heal was applied. Use this
    everywhere progress.status is read for gating decisions, not just in
    the status poll -- otherwise a crashed runner blocks all writes until
    the UI polls.

    Two independent checks:
    1. flock probe (runner_alive) — fast and reliable when the filesystem
       cooperates.
    2. Staleness timeout — if started_at is >10 min ago and the progress
       file hasn't been updated (the sync loop calls save_throttled every
       ~1s), the runner is dead regardless of what flock says.  This
       catches edge cases where the lock probe fails (NFS, permissions).
    """
    if progress.status not in ("syncing", "starting"):
        return False

    stale_by_time = (
        progress.started_at
        and (int(time.time()) - progress.started_at) > _STALE_PROGRESS_SECONDS
        and not progress.finished_at
        and _progress_file_stale(progress.account_id)
    )

    if not runner_alive(progress.account_id) or stale_by_time:
        progress.status = "stopped"
        if not progress.finished_at:
            progress.finished_at = int(time.time())
        progress.error = progress.error or "Sync process not running (crashed or killed)"
        progress.save()
        return True
    return False


def _progress_file_stale(account_id):
    """True if sync_progress.json hasn't been modified in >_STALE_PROGRESS_SECONDS."""
    path = os.path.join(config_manager.get_account_dir(account_id), "sync_progress.json")
    try:
        mtime = os.path.getmtime(path)
        return (time.time() - mtime) > _STALE_PROGRESS_SECONDS
    except OSError:
        return True


# Global flag to signal stop
_stop_flags = {}


def _unplanned_albums(photos_svc, sync_config, plan):
    """True if a ticked album is not in the plan, e.g. because Apple's list
    could not be read."""
    planned = {(p[1], p[0]) for p in plan}
    for section, folder_key in (("albums", "albums"), ("shared_library", "shared_library_albums")):
        for name, on in sync_config.get(section, {}).get("selected", {}).items():
            if on and name != "All Photos" and (folder_key, name) not in planned:
                album = getattr(photos_svc, folder_key).get(name)
                if album is None or album.album_type != "folder":
                    return True
    return False


def request_stop(account_id):
    _stop_flags[account_id] = True
    # Also leave a file marker so other processes (scheduler daemon,
    # detached sync_runner) see the stop request.
    try:
        stop_file = os.path.join(config_manager.get_account_dir(account_id), ".stop_sync")
        os.makedirs(os.path.dirname(stop_file), exist_ok=True)
        with open(stop_file, "w") as f:
            f.write(str(int(time.time())))
    except OSError:
        pass


def stop_scheduled(account_id):
    """Stop a sync that runs in this process. Without the file marker: if the
    sync just ended by itself, that would stop the next one."""
    _stop_flags[account_id] = True


def clear_stop(account_id):
    _stop_flags.pop(account_id, None)
    stop_file = os.path.join(config_manager.get_account_dir(account_id), ".stop_sync")
    try:
        os.remove(stop_file)
    except OSError:
        pass


def should_stop(account_id):
    if _stop_flags.get(account_id, False):
        return True
    # File-based signal written by the stop handler / request_stop() so
    # that syncs started in another process can also be stopped. We remove
    # the file on read AND set the in-memory flag in the same step: the
    # per-account lock guarantees only one process is in run_sync, so the
    # in-memory flag is the durable signal for the rest of this run. The
    # file is the cross-process channel and self-cleans, which avoids
    # stale .stop_sync files surviving a crash and blocking future syncs.
    stop_file = os.path.join(config_manager.get_account_dir(account_id), ".stop_sync")
    if os.path.exists(stop_file):
        _stop_flags[account_id] = True
        try:
            os.remove(stop_file)
        except OSError:
            pass
        return True
    return False


@contextlib.contextmanager
def _account_lock(account_id):
    """Per-account exclusive lock to prevent concurrent run_sync().

    Uses fcntl.flock on a file in the account dir. The lock is advisory
    but honored by us across processes (scheduler daemon + manual
    sync_runner subprocess). Yields True if acquired, False if another
    process holds it.
    """
    lock_path = os.path.join(config_manager.get_account_dir(account_id), ".sync.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    fd = None
    acquired = False
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            acquired = False
        yield acquired
    finally:
        if fd is not None:
            try:
                if acquired:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(fd)


def run_sync(account_id):
    """Run a full sync for an account. Returns SyncProgress.

    Holds a per-account flock for the duration so a manually-triggered
    sync (sync_runner.py subprocess) can't race with the scheduler's
    in-process call for the same account. Without this, both would write
    to the manifest DB and progress JSON in parallel.
    """
    with _account_lock(account_id) as acquired:
        if not acquired:
            # Don't return SyncProgress.load() — the caller would see an
            # idle/complete state and think we ran. Reflect the actual
            # outcome: skipped because another sync holds the lock.
            LOGGER.info("Sync for %s skipped: another sync is already running", account_id)
            existing = SyncProgress.load(account_id)
            existing.status = existing.status if existing.status == "syncing" else "skipped"
            existing.error = "Sync already running for this account"
            return existing
        try:
            progress = _run_sync_locked(account_id)
        except Exception as e:
            progress = SyncProgress(account_id)
            progress.status, progress.error = "error", str(e)
            photo_outcome.record(account_id, progress)
            raise
        photo_outcome.record(account_id, progress)
        return progress


def _run_sync_locked(account_id):
    progress = SyncProgress(account_id)
    # Clear any leftover in-memory flag from a previous run in this same
    # process (e.g. scheduler that ran a sync, was stopped, and is now
    # starting the next one). Don't remove the .stop_sync file here —
    # should_stop will pick it up and self-clean it on first check, so a
    # stop request that arrived just before this sync starts is honored.
    _stop_flags.pop(account_id, None)

    # Load config
    account = config_manager.get_account(account_id)
    if not account:
        progress.status = "error"
        progress.error = "Account not found"
        progress.save()
        return progress

    sync_config = config_manager.get_sync_config(account_id)
    if config_manager.get_immich_settings(account_id)["mode"] == "upload":
        # Immich gets the originals: it shows HEIC itself, and only
        # byte-identical files are recognised as duplicates
        sync_config["formats"] = "original"
    raw_target = sync_config.get("target_dir", config_manager.DEFAULT_TARGET_DIR)
    target_dir = _resolve_target_dir(raw_target, account_id)

    if isinstance(target_dir, str) and target_dir.startswith("__INVALID_VOLUME__:"):
        volume_path = target_dir.split(":", 1)[1]
        progress.status = "error"
        progress.error = (
            "The volume in %r does not exist on this NAS. "
            "Please go to Settings and select a valid target folder "
            "(e.g. %s). Syncing to a non-existent volume "
            "would write to the system partition and fill it up."
        ) % (volume_path, config_manager.DEFAULT_TARGET_DIR)
        LOGGER.error("Target volume does not exist: %s", volume_path)
        progress.save()
        return progress

    if isinstance(target_dir, str) and target_dir.startswith("__UNRESOLVED_HOME__:"):
        progress.status = "error"
        progress.error = (
            "Could not resolve the DSM user of the home folder %r. "
            "Choose another target folder (e.g. %s)." % (raw_target, config_manager.DEFAULT_TARGET_DIR)
        )
        progress.save()
        return progress

    # Fail loudly if we cannot write to the configured target, rather than
    # silently redirecting — the user needs to know their pick doesn't work.
    if not _writable(target_dir):
        progress.status = "error"
        progress.error = (
            "Target directory %r is not writable by the package user "
            "'iCloudSync'. Re-select the folder in Settings — "
            "permissions are granted automatically.\n\n"
            "If the problem persists:\n"
            "1. Open Control Panel → Shared Folder\n"
            "2. Select the target share → Edit → Permissions tab\n"
            "3. Change the dropdown from 'Local Users' to "
            "'System internal user'\n"
            "4. Check 'Read/Write' for the 'iCloudSync' user\n"
            "5. Click Save"
        ) % target_dir
        progress.save()
        return progress

    # One-time migration: rewrite old German folder names in manifest
    _migrate_manifest_paths(account_id, target_dir)

    # Authenticate
    client = icloud_client.get_client(account_id, account["apple_id"])
    if not client.restore_session():
        progress.status = "error"
        if client.transient_error:
            # Network/Apple outage (e.g. nightly ISP reconnect). The session
            # is likely still valid — keep the account active so the next
            # scheduled run retries instead of pausing sync (see #76).
            LOGGER.warning("Apple unreachable for %s — sync skipped, will retry "
                           "in some minutes", account_id)
            progress.transient = True
            progress.error = ("Could not reach Apple's iCloud servers. "
                              "The sync will be retried automatically.")
        else:
            progress.error = "Not authenticated -- re-login required"
            config_manager.update_account(account_id, {"status": "re_auth_needed"})
        progress.save()
        return progress

    progress.status = "syncing"
    progress.started_at = int(time.time())
    progress.save()

    try:
        photos_svc = client.api.photos
        # Probe CloudKit once up front. Later calls (album counts, zone
        # detection) swallow errors, so a rejected web session would
        # otherwise end as a "complete" sync with nothing synced (#87).
        # The service outlives a sync in the scheduler, so this must not be
        # a cached value.
        photos_svc.refresh_primary_zone()
    except Exception as e:
        from pyicloud_ipd.exceptions import (
            PyiCloudADPProtectionException,
            PyiCloudServiceNotActivatedException,
            PyiCloudSessionExpiredException,
        )
        if isinstance(e, PyiCloudSessionExpiredException):
            LOGGER.error("CloudKit rejected the session for %s: %s", account_id, e)
            progress.status = "error"
            progress.error = str(e)
            progress.save()
            config_manager.update_account(account_id, {"status": "re_auth_needed"})
            return progress
        if icloud_client._is_transient_error(e):
            LOGGER.warning("Apple unreachable for %s: %s", account_id, e)
            progress.status = "error"
            progress.transient = True
            progress.error = ("Could not reach Apple's iCloud servers. "
                              "The sync will be retried automatically.")
            progress.save()
            return progress
        if isinstance(e, PyiCloudADPProtectionException):
            LOGGER.error(
                "iCloud Advanced Data Protection (ADP) appears to be enabled "
                "for account %s. ADP encrypts iCloud Photos end-to-end, "
                "blocking web-API access. Disable ADP or enable temporary "
                "web access at icloud.com.", account_id)
            progress.status = "error"
            progress.error = str(e)
            progress.save()
            return progress
        if isinstance(e, PyiCloudServiceNotActivatedException):
            LOGGER.error(
                "iCloud Photos is not available for account %s. "
                "Make sure iCloud Photos is enabled in the Apple ID "
                "settings for this account.", account_id)
            progress.status = "error"
            progress.error = str(e)
            progress.save()
            return progress
        LOGGER.exception("Could not access iCloud Photos for account %s", account_id)
        progress.status = "error"
        progress.error = str(e)
        progress.finished_at = int(time.time())
        progress.save()
        return progress

    try:
        # Invalidate album cache so we fetch fresh data from iCloud,
        # preventing "Album not found" errors for recently changed albums.
        photos_svc.refresh_albums()

        # Build a plan with photo counts upfront so total_photos is a
        # stable denominator for the progress bar (no mid-run growth).
        plan = []  # (album_name, folder_key, subfolder, photo_count, latest_date)
        # The "All Photos" tick in the Albums tab (see _migrate_sources)
        if sync_config["albums"]["selected"].get("All Photos", True):
            try:
                ps_album = photos_svc.full_library
                ps_count = ps_album.photo_count if ps_album else 0
            except Exception as e:
                from pyicloud_ipd.exceptions import PyiCloudADPProtectionException
                if isinstance(e, PyiCloudADPProtectionException):
                    LOGGER.error(
                        "ADP blocks access to iCloud Photos for account %s: %s",
                        account_id, e)
                    progress.status = "error"
                    progress.error = str(e)
                    progress.save()
                    return progress
                LOGGER.exception("Failed to get photo_count for All Photos")
                ps_count = 0
            plan.append(("All Photos", "photostream", "", ps_count, 0))

        selected = sync_config["albums"]["selected"]
        # Must run before _album_meta, which deselects unknown names.
        migrate_album_keys(account_id, photos_svc.legacy_album_keys, selected)
        enabled_albums = [
            name for name, en in selected.items()
            if en and name != "All Photos"
        ]

        albums = photos_svc.albums

        def _first_reading():
            if album_relations.READING not in (progress.warnings or []):
                progress.warnings = (progress.warnings or []) + [album_relations.READING]
            progress.save()

        def _stopped():
            # Asked for every page. Without a sign of life the run would be
            # taken for a crashed one, see heal_stale_progress
            progress.save_throttled()
            return should_stop(account_id)

        unassigned = album_relations.prepare(
            account_id, photos_svc, [albums[name] for name in enabled_albums if name in albums],
            _stopped, _first_reading)
        progress.warnings = [w for w in progress.warnings or [] if w != album_relations.READING]
        if unassigned:
            progress.warnings = (progress.warnings or []) + [
                "Photos of the Shared Library could not be assigned to %d album(s)" % len(unassigned)]

        def _album_meta(name):
            try:
                alb = photos_svc.albums.get(name)
                if not alb:
                    LOGGER.warning(
                        "Album %r not found in iCloud — it may have been "
                        "renamed, deleted, or contains special characters "
                        "that changed during encoding. "
                        "Auto-removing from sync list.", name)
                    _remove_album_from_cache(account_id, name)
                    config_manager.set_album_sync(account_id, name, False)
                    return (0, 0)
                if alb.album_type == "folder":
                    return (0, 0)
                # CloudKit rejects resultsLimit<=2, photos() doubles
                # internally (asset+master pairing), so limit=2.
                first = alb.photos(limit=2, offset=0, direction="DESCENDING")
                latest = first[0].created if first else 0
                return (alb.photo_count or 0, latest)
            except Exception as e:
                if _is_permanent_api_error(e):
                    LOGGER.warning("Album %s: %s (skipping)", name, e)
                else:
                    LOGGER.exception("Failed to get meta for album %s", name)
                return (0, 0)

        album_metas = [(name,) + _album_meta(name) for name in enabled_albums]
        album_metas.sort(key=lambda t: t[2], reverse=True)
        for name, count, latest in album_metas:
            alb = photos_svc.albums.get(name)
            if alb is None:
                continue  # already reported and deselected by _album_meta
            # Folders are containers without their own record type —
            # querying their photos sends "recordType": null which Apple
            # rejects with BAD_REQUEST (see #63). Their sub-albums are
            # synced as separate entries, so skipping loses nothing.
            if alb is not None and alb.album_type == "folder":
                continue
            if alb and alb.parent_folder:
                parts = [_sanitize_path_component(p) for p in alb.parent_folder.split("/")]
                parts.append(_sanitize_path_component(alb.name))
                sub = os.path.join(*parts)
            else:
                sub = _sanitize_path_component(alb.name)
            plan.append((name, "albums", sub, count, latest))

        if photos_svc.has_shared_library:
            sl_selected = sync_config.get("shared_library", {}).get("selected", {})
            if any(n != "All Photos" for n in sl_selected):
                try:
                    migrate_album_keys(
                        account_id,
                        photos_svc.legacy_shared_library_album_keys,
                        sl_selected, library="shared")
                except Exception:
                    LOGGER.exception("Failed to load shared library albums")
            # The Albums tab's Shared Library "All Photos" checkbox was
            # ignored — the whole shared library always synced (#71).
            # Unset means "never touched": keep syncing like before.
            if sl_selected.get("All Photos", True):
                try:
                    sl_album = photos_svc.shared_library
                    if sl_album:
                        sl_count = sl_album.photo_count or 0
                        plan.append(("All Photos", "shared_library", "", sl_count, 0))
                except Exception:
                    LOGGER.exception("Failed to plan shared library")

            # Shared Library user albums
            sl_enabled = [name for name, en in sl_selected.items() if en and name != "All Photos"]
            if sl_enabled:
                try:
                    sl_albums = photos_svc.shared_library_albums
                    for name in sl_enabled:
                        alb = sl_albums.get(name)
                        if alb and alb.album_type != "folder":
                            try:
                                count = alb.photo_count or 0
                            except Exception:
                                count = 0
                            if alb.parent_folder:
                                parts = [_sanitize_path_component(p) for p in alb.parent_folder.split("/")]
                                parts.append(_sanitize_path_component(alb.name))
                                sub = os.path.join(*parts)
                            else:
                                sub = _sanitize_path_component(alb.name)
                            plan.append((name, "shared_library_albums", sub, count, 0))
                except Exception:
                    LOGGER.exception("Failed to plan shared library albums")

        titles = _plan_shared_albums(account_id, photos_svc, sync_config, plan, progress)

        progress.total_photos = sum(p[3] for p in plan)

        # Pre-seed skipped count from manifest so the progress bar starts
        # at the right percentage after a restart (instead of jumping to 0%).
        # Photos already in the manifest will not increment skipped_photos
        # again during dedup — see _dedup_preseeded flag in _sync_album.
        try:
            manifest_count = sync_manifest.count_unique_records(account_id)
            progress.skipped_photos = min(manifest_count, progress.total_photos)
        except Exception:
            LOGGER.debug("Could not pre-seed progress from manifest")
        if sync_config.get("xmp_sidecars"):
            progress.sidecars = xmp_sidecar.Collector(account_id, target_dir)

        progress.save()

        completeness = photo_check.RunCheck(account_id)
        heic_convert_failures = []
        uploader = None
        if config_manager.get_immich_settings(account_id)["mode"] == "upload":
            try:
                uploader = _ImmichUploader(
                    account_id, config_manager.get_immich_settings(account_id), progress, target_dir)
            except Exception as e:
                LOGGER.warning("Immich: upload not possible: %s", e)
                progress.warnings = progress.warnings or []
                progress.warnings.append("Immich upload not possible: %s" % e)
        photo_space.check(account_id, photos_svc, plan, sync_config, target_dir, SHARED_DIR,
                          progress, keep_local=not uploader or uploader.keep_local)
        for album_name, folder_key, subfolder, _count, _latest in plan:
            if should_stop(account_id):
                break
            to_immich = uploader and (folder_key != "shared_albums" or uploader.shared_albums)
            album_meta = {} if to_immich else None
            # Without a local copy, "already synced" comes from the database.
            # Re-read per album: earlier albums of this run deleted files.
            immich_done = (sync_manifest.immich_done(account_id)
                           if to_immich and not uploader.keep_local else None)
            failures = _sync_album(
                account_id, photos_svc, album_name,
                target_dir, sync_config, progress,
                folder_key=folder_key,
                subfolder=subfolder,
                client=client,
                meta=album_meta,
                immich_done=immich_done,
                listed=completeness.album(album_name, folder_key, _count)
            )
            if folder_key == "albums":
                album_relations.forget_gone(account_id, albums.get(album_name))
            if failures:
                heic_convert_failures.extend(failures)
            if to_immich:
                uploader.album(album_name, folder_key, album_meta, titles.get(album_name))
        if uploader:
            uploader.finish()

        # Without local copies there is nothing to put a sidecar next to
        if (progress.sidecars and not progress.error and not should_stop(account_id)
                and (not uploader or uploader.keep_local)):
            if _unplanned_albums(photos_svc, sync_config, plan):
                progress.sidecars.incomplete = True
            progress.sidecars.write(progress)
        no_write = _take_no_write(target_dir)
        if no_write:
            LOGGER.warning("Not writable for iCloud Sync: %s", ", ".join(sorted(no_write)[:20]))
            progress.warnings = (progress.warnings or []) + [NO_WRITE % (len(no_write), target_dir)]
        if sync_config.get("save_space") and not should_stop(account_id) and not progress.error:
            progress.current_album = space_saver.PROGRESS
            progress.save()
            try:
                space_saver.after_sync(account_id, target_dir, _stopped)
            except Exception:  # never a failed sync
                LOGGER.exception("The files could not share their space")

        if should_stop(account_id):
            progress.status = "stopped"
        elif progress.error:
            # e.g. "Disk full — sync aborted": reporting "complete" hid the
            # abort behind a green status
            progress.status = "error"
            progress.transient = progress.error.startswith("Waiting for network")
        else:
            progress.status = "complete"
            photo_space.finished(account_id, plan, target_dir, SHARED_DIR, progress)
            if heic_convert_failures:
                LOGGER.warning(
                    "%d HEIC file(s) could not be converted to JPG. "
                    "Check that heif-convert or ImageMagick is properly "
                    "installed. Failed files: %s",
                    len(heic_convert_failures),
                    ", ".join(heic_convert_failures[:20]))
                progress.warnings = progress.warnings or []
                progress.warnings.append(
                    "%d HEIC->JPG conversion(s) failed" % len(heic_convert_failures))
            completeness.finish(progress)
        _trigger_immich_scan(account_id, progress)
        progress.finished_at = int(time.time())
        progress.save()

    except Exception as e:
        LOGGER.exception("Sync failed for account %s", account_id)
        progress.status = "error"
        progress.transient = icloud_client._is_transient_error(e)
        progress.error = ("Could not reach Apple's iCloud servers. "
                          "The sync will be retried automatically."
                          if progress.transient else str(e))
        progress.finished_at = int(time.time())
        progress.save()
        from pyicloud_ipd.exceptions import PyiCloudSessionExpiredException
        if isinstance(e, PyiCloudSessionExpiredException):
            config_manager.update_account(account_id, {"status": "re_auth_needed"})

    clear_stop(account_id)
    return progress


class _UploadMeter:
    """Progress of the Immich upload of one album, for the status page.

    The remaining time comes from the speed of the last minutes. An average
    since the start would be far off: files Immich already has take no time.
    """

    WINDOW = 300   # seconds
    MIN_TIME = 30  # no estimate before that

    def __init__(self, album, rows):
        self.album = album
        self.total = len(rows)
        self.bytes_total = sum(r["size"] or 0 for r in rows)
        self.done = self.bytes_done = 0
        self._marks = deque([(time.monotonic(), 0)])

    def add(self, row):
        """One file is finished, whether uploaded, already there or failed."""
        self.done += 1
        self.bytes_done += row["size"] or 0
        now = time.monotonic()
        # One mark per second is enough; the oldest one stays until another
        # one is older than the window, a big video can take longer than that
        if now - self._marks[-1][0] >= 1:
            self._marks.append((now, self.bytes_done))
        while len(self._marks) > 2 and now - self._marks[1][0] >= self.WINDOW:
            self._marks.popleft()

    def seconds_left(self):
        start, before = self._marks[0]
        spent, sent = time.monotonic() - start, self.bytes_done - before
        if spent < self.MIN_TIME or sent <= 0:
            return None
        return int((self.bytes_total - self.bytes_done) * spent / sent)

    def to_dict(self):
        return {"album": self.album, "done": self.done, "total": self.total,
                "bytes_done": self.bytes_done, "bytes_total": self.bytes_total,
                "seconds_left": self.seconds_left()}


class _ImmichUploader:
    """Uploads the files an album pass left in the target folder to Immich.

    Works from the manifest, not from what was downloaded in this run: a
    file whose upload failed or was interrupted is simply picked up again
    next time, and files synced before the upload mode was switched on go
    up on the first run. The local copy is kept (2.0 beta).
    """

    # Errors that concern the server or key, not a single file
    _FATAL = ("connection", "auth", "permission")
    # Immich restarting or a dropped connection must not end the upload
    _RETRY_WAITS = (5, 30, 120)

    def __init__(self, account_id, settings, progress, target_dir):
        import immich_client
        self.ic = immich_client
        key = config_manager.decrypt_secret(immich_client.SECRET_LABEL, settings["api_key_enc"])
        self.client = immich_client.ImmichClient(settings["url"], key)
        self.client.retry_waits = self._RETRY_WAITS
        self.client.pause = self._pause
        self.account_id = account_id
        self.progress = progress
        self.albums = settings.get("sync_albums", True)
        self.favorites = settings.get("sync_favorites", True)
        self.locations = settings.get("sync_location", True)
        self.keep_local = settings.get("keep_local_copy", True)
        self.shared_albums = settings.get("upload_shared_albums", False)
        self.target_dir = target_dir
        self.uploaded = self.duplicates = self.failed = 0
        self.favorited = self.located = self.deleted = 0
        self.broken = None
        self.offline = False  # broken, but only because Immich is away
        self.missed = []      # albums to do when it is back

    def _pause(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if should_stop(self.account_id):
                return False
            time.sleep(1)
        return True

    def _reachable(self):
        """One attempt, without waiting."""
        self.client.retry_waits = ()
        try:
            self.client.server_version()
            return True
        except Exception:
            return False
        finally:
            self.client.retry_waits = self._RETRY_WAITS

    def album(self, album_name, folder_key, meta=None, title=None):
        """meta: {record_id: (is_favorite, (lat, lon) or None)} of this pass.
        title: name of the album if album_name is only an id."""
        self.missed.append((album_name, folder_key, meta, title or album_name))
        self._work()

    def _work(self):
        if should_stop(self.account_id):
            return
        if self.offline and self._reachable():
            LOGGER.info("Immich: reachable again, going on with the upload")
            self.broken, self.offline = None, False
        while self.missed and not self.broken and not should_stop(self.account_id):
            self._album(*self.missed[0])
            if not self.broken:
                self.missed.pop(0)

    def _album(self, album_name, folder_key, meta, title):
        try:
            self._upload_pending(album_name, title)
            self._extras(meta or {})
            if self.albums and folder_key in ("albums", "shared_library_albums", "shared_albums"):
                self._album_membership(album_name, title)
            self._cleanup_local(album_name)
        except self.ic.ImmichError as e:
            if e.kind in self._FATAL:
                self.broken = str(e)
                self.offline = e.kind == "connection"
                LOGGER.warning("Immich: upload stopped%s: %s",
                               " until Immich is reachable" if self.offline else " for this run", e)
            else:
                LOGGER.warning("Immich: album %r: %s", title, e)

    def _fail(self, row, error, sha1=None):
        self.failed += 1
        sync_manifest.immich_mark(self.account_id, row["record_id"], "error", sha1=sha1, error=error)
        LOGGER.warning("Immich: %s not uploaded: %s", row["local_path"], error)

    def _upload_pending(self, album_name, title):
        rows = sync_manifest.immich_pending(self.account_id, album_name)
        if not rows:
            return
        LOGGER.info("Immich: uploading %d file(s) of %r", len(rows), title)
        self.progress.current_album = "%s → Immich" % title
        meter = _UploadMeter(title, rows)
        self.progress.immich = meter.to_dict()
        self.progress.save()
        try:
            self._upload_rows(rows, meter)
        finally:
            self.progress.immich = None
            self.progress.save()

    def _upload_rows(self, rows, meter):
        def finished(row):
            meter.add(row)
            self.progress.immich = meter.to_dict()
            self.progress.save_throttled()

        for i in range(0, len(rows), 100):
            batch = []
            for row in rows[i:i + 100]:
                try:
                    path_guard.check(self.target_dir, row["local_path"])
                    if os.path.getsize(row["local_path"]) == 0:
                        raise OSError("empty file")
                    batch.append((row, self.ic.sha1_file(row["local_path"])))
                except OSError as e:
                    self._fail(row, "local file: %s" % e)
                    finished(row)
            if not batch:
                continue
            checks = self.client.bulk_upload_check([(r["record_id"], sha) for r, sha in batch])
            for row, sha in batch:
                if should_stop(self.account_id):
                    return
                self._upload_one(row, sha, checks.get(row["record_id"]))
                finished(row)

    def _upload_one(self, row, sha, check):
        record_id = row["record_id"]
        action, asset_id, _reason = check or ("accept", None, None)
        if action == "reject" and asset_id:
            # Already in Immich (same bytes) — just remember where
            sync_manifest.immich_mark(self.account_id, record_id, "duplicate", sha1=sha,
                                      asset_id=asset_id, icloud_checksum=row["checksum"])
            self.duplicates += 1
            return
        live_id = None
        if not record_id.endswith(sync_manifest.LIVE_SUFFIX):
            video = record_id + sync_manifest.LIVE_SUFFIX
            live_id = sync_manifest.immich_asset_ids(self.account_id, [video]).get(video)
        try:
            path_guard.check(self.target_dir, row["local_path"])
            asset_id, status = self.client.upload(
                row["local_path"], row["filename"], row["created"], sha, live_video_id=live_id)
        except self.ic.ImmichError as e:
            # If only this file fails to get through, the others can go on
            if e.kind in self._FATAL and not (
                    e.kind == "connection" and not should_stop(self.account_id)
                    and self._reachable()):
                raise
            self._fail(row, str(e), sha)
            return
        except OSError as e:
            self._fail(row, "local file: %s" % e, sha)
            return
        if status == "duplicate":
            self.duplicates += 1
        else:
            self.uploaded += 1
        sync_manifest.immich_mark(self.account_id, record_id,
                                  "duplicate" if status == "duplicate" else "uploaded",
                                  sha1=sha, asset_id=asset_id, icloud_checksum=row["checksum"])

    def _extras(self, meta):
        """Favorite and location from iCloud, each applied once per photo.

        A favorite is only ever set (unfavoring in Immich sticks). A
        location is only filled in where Immich has none after reading the
        file's metadata; until Immich has read it, the photo is retried
        next run.
        """
        if not meta or not (self.favorites or self.locations):
            return
        todo = sync_manifest.immich_extras_todo(self.account_id, list(meta))
        if self.favorites:
            fav = [(r, a) for r, (a, done, _) in todo.items() if not done and meta[r][0]]
            for i in range(0, len(fav), 500):
                chunk = fav[i:i + 500]
                self.client.set_favorite([a for _, a in chunk])
                sync_manifest.immich_mark_flag(self.account_id, [r for r, _ in chunk], "favorite_synced")
                self.favorited += len(chunk)
        if self.locations:
            checked = []
            for r, (a, _, done) in todo.items():
                if done or not meta[r][1] or should_stop(self.account_id):
                    continue
                extracted, lat, lon = self.client.asset_location(a)
                if not extracted:
                    continue
                if lat is None or lon is None:
                    self.client.set_location(a, *meta[r][1])
                    self.located += 1
                checked.append(r)
            sync_manifest.immich_mark_flag(self.account_id, checked, "location_synced")

    def _cleanup_local(self, album_name):
        """Delete local files whose current version Immich has confirmed.

        Only after the asset id is committed to the database, only both
        halves of a Live Photo together, and only inside the target folder.
        Every copy goes (hardlinks in other album folders too); the next
        sync knows from the database that nothing needs downloading.
        """
        if self.keep_local:
            return
        candidates = sync_manifest.immich_cleanup_candidates(self.account_id, album_name)
        root = os.path.realpath(self.target_dir)
        # Not uploaded, so their copy stays, also of a photo in the library
        kept = None if self.shared_albums else os.path.join(root, SHARED_ALBUMS_DIR) + os.sep
        suffix = sync_manifest.LIVE_SUFFIX
        dirs = set()
        for record_id, paths in candidates.items():
            base = record_id[:-len(suffix)] if record_id.endswith(suffix) else record_id
            partner = base if record_id != base else base + suffix
            if partner not in candidates and sync_manifest.has_record(self.account_id, partner):
                continue  # the other half of the Live Photo is not in Immich yet
            removed = False
            for path in paths:
                real = os.path.realpath(path)
                if not real.startswith(root + os.sep):
                    LOGGER.warning("Immich: not deleting %s — outside the target folder", path)
                    continue
                if kept and real.startswith(kept):
                    continue
                try:
                    os.remove(real)
                    removed = True
                    dirs.add(os.path.dirname(real))
                except FileNotFoundError:
                    pass
                except OSError as e:
                    LOGGER.warning("Immich: could not delete local copy %s: %s", path, e)
            if removed:
                self.deleted += 1
        # Drop folders the deletion emptied, up to (not including) the target
        for d in sorted(dirs, key=len, reverse=True):
            while d != root and d.startswith(root + os.sep):
                try:
                    os.rmdir(d)
                except OSError:
                    break
                d = os.path.dirname(d)

    def _album_membership(self, album_key, title):
        """Add the album's photos to the Immich album of the same name.

        Only ever adds: an existing album of that name is reused, nothing
        is renamed, removed or deleted. The mapping is kept by id, so a
        rename in Immich does not create a second album.
        """
        missing = [(r, a) for r, a in sync_manifest.immich_album_missing(self.account_id, album_key)
                   if not r.endswith(sync_manifest.LIVE_SUFFIX)]
        if not missing:
            return
        album_id = sync_manifest.immich_album_id(self.account_id, album_key)
        for attempt in (1, 2):
            if not album_id:
                album_id = self.client.find_album(title) or self.client.create_album(title)
                sync_manifest.immich_set_album_id(self.account_id, album_key, album_id)
            try:
                for i in range(0, len(missing), 500):
                    chunk = missing[i:i + 500]
                    self.client.add_to_album(album_id, [a for _, a in chunk])
                    sync_manifest.immich_mark_in_album(self.account_id, album_key, [r for r, _ in chunk])
                LOGGER.info("Immich: %d photo(s) added to album %r", len(missing), title)
                return
            except self.ic.ImmichError as e:
                if e.kind == "not_found" and attempt == 1:
                    album_id = None  # deleted in Immich — find or create it again
                    continue
                raise

    def finish(self):
        self._work()  # what was missed while Immich was away
        state = config_manager.get_immich_state(self.account_id)
        state.update({"last_upload_at": int(time.time()), "uploaded": self.uploaded,
                      "duplicates": self.duplicates, "failed": self.failed,
                      "favorited": self.favorited, "located": self.located,
                      "deleted_local": self.deleted,
                      "upload_error": self.broken or ""})
        try:
            config_manager.save_immich_state(self.account_id, state)
        except OSError:
            LOGGER.exception("Could not save Immich state")
        LOGGER.info("Immich: %d uploaded, %d already there, %d failed, "
                    "%d marked favorite, %d location(s) added, %d local cop(ies) deleted",
                    self.uploaded, self.duplicates, self.failed,
                    self.favorited, self.located, self.deleted)
        if self.broken or self.failed:
            self.progress.warnings = self.progress.warnings or []
            if self.broken:
                self.progress.warnings.append("Immich upload stopped: %s" % self.broken)
            else:
                self.progress.warnings.append(
                    "%d file(s) could not be uploaded to Immich" % self.failed)


def _trigger_immich_scan(account_id, progress):
    """Let Immich rescan its external library after a run that wrote files.

    A failed scan is a warning, never a failed sync.
    """
    settings = config_manager.get_immich_settings(account_id)
    if settings["mode"] != "scan":
        return
    if not (progress.synced_photos or progress.files_changed):
        LOGGER.info("Immich: nothing changed, no library scan needed")
        return
    import immich_client
    state = {"last_scan_at": int(time.time())}
    try:
        key = config_manager.decrypt_secret(immich_client.SECRET_LABEL, settings["api_key_enc"])
        immich_client.ImmichClient(settings["url"], key).scan_library(settings["library_id"])
        state["last_scan_ok"] = True
        LOGGER.info("Immich: library scan started (%d new, %d updated files)",
                    progress.synced_photos, progress.files_changed)
    except Exception as e:
        state["last_scan_ok"] = False
        state["last_scan_error"] = str(e)
        LOGGER.warning("Immich: library scan failed: %s", e)
        progress.warnings = progress.warnings or []
        progress.warnings.append("Immich library scan failed: %s" % e)
    try:
        config_manager.save_immich_state(account_id, state)
    except OSError:
        LOGGER.exception("Could not save Immich state")


def _sync_album(account_id, photos_svc, album_name, target_dir, sync_config, progress, folder_key, subfolder, client=None, meta=None, immich_done=None, listed=None):
    """Sync a single album.

    meta: if a dict, filled with {record_id: (is_favorite, location)} of
    every photo seen, for the Immich upload.
    immich_done: {record_id: iCloud checksum} of photos already in Immich
    when the local copy is deleted after upload — they need no download.
    listed: photo_check album that notes every photo seen or blocked.
    """

    def _in_immich(record_id, checksum):
        return (immich_done is not None and bool(checksum)
                and immich_done.get(record_id) == checksum)
    heic_convert_failures = []
    title = album_name
    progress.current_album = title
    progress.save()

    if folder_key == "photostream":
        album = photos_svc.full_library
    elif folder_key == "shared_library":
        album = photos_svc.shared_library
    elif folder_key == "shared_library_albums":
        album = photos_svc.shared_library_albums.get(album_name)
    elif folder_key == "shared_albums":
        album = photos_svc.shared_albums.get(album_name)
        if album:
            title = progress.current_album = album.name
    else:
        album = photos_svc.albums.get(album_name)
    if not album:
        LOGGER.warning("Album not found: %s", album_name)
        return heic_convert_failures

    sidecars = progress.sidecars
    if sidecars is not None:
        sidecars.album(folder_key, album)

    # Get folder structure config for this type (shared library uses photostream settings)
    if folder_key in ("shared_library", "shared_library_albums"):
        folder_config = sync_config.get("photostream", {})
    elif folder_key == "shared_albums":
        folder_config = sync_config.get("albums", {})
    else:
        folder_config = sync_config.get(folder_key, {})
    folder_structure = folder_config.get("folder_structure", "year_month" if folder_key in ("photostream", "shared_library", "shared_library_albums") else "flat")
    folder_builder = FOLDER_BUILDERS.get(folder_structure, FOLDER_BUILDERS["flat"])

    # total_photos is set upfront in run_sync from the plan — don't
    # grow it here or the progress bar denominator shifts mid-run.

    # Track paths created in this run to handle same-name conflicts.
    # Lock guards both _resolve_conflict's read and the .add() write since
    # the download pool below mutates this set from multiple worker threads.
    synced_this_run = set()
    synced_lock = threading.Lock()
    # Different photos with the same name are common: several cameras,
    # restarted numbering, a Shared Library. Whose file is where, from this
    # and earlier runs (lower case path -> photo ids): a name taken by
    # another photo gets a suffix. The setting for conflicts is only about
    # files the sync did not create (#14; from Netzwerkfreunde/iCloudSync).
    file_owners = {}
    foreign_skips = [0]
    adopted = [0]

    def _adopt(path, asset):
        """A file not in the sync database has the name and size of the
        original in iCloud: record it instead of skipping it on every sync.
        After a lost or reset database, or files of iCloud Photo Sync whose
        records were missing, it would otherwise never be ours again (#52).
        Name and size are no proof of the same content, but the file is not
        changed, and Overwrite still replaces it."""
        try:
            st = os.lstat(path)
        except OSError:
            return False
        if not (stat.S_ISREG(st.st_mode) and asset.size and st.st_size == asset.size
                and path_guard.inside(target_dir, path)):
            return False
        if not sync_manifest.mark_synced(account_id, asset.manifest_id, album_name,
                                         os.path.basename(path), path, checksum=asset.checksum,
                                         size=asset.size, created=asset.created):
            return False
        LOGGER.info("Recorded an existing file with the same name and size: %s", path)
        adopted[0] += 1
        return True

    def _own_file(path, record_id):
        for suffix in (sync_manifest.LIVE_SUFFIX, sync_manifest.EDITED_SUFFIX, sync_manifest.PAIR_SUFFIX):
            if record_id.endswith(suffix):
                record_id = record_id[:-len(suffix)]
        file_owners.setdefault(path.lower(), set()).add(record_id)

    for r in sync_manifest.all_rows(account_id):
        _own_file(r["local_path"], r["record_id"])
        if heic_converter.is_heic(r["local_path"]):
            _own_file(os.path.splitext(r["local_path"])[0] + ".jpg", r["record_id"])  # its converted copy
    # Lowercased directory listings for case-insensitive conflict checks
    dir_cache = {}
    # Also save the video part of Live Photos as <name>.MOV
    from pyicloud_ipd.services.photos import EditedAsset, LiveVideoAsset, PairAsset
    live_enabled = bool(sync_config.get("live_photos", False))
    # Also save the edited version of a photo or video as <name>_edited.*
    edited_enabled = bool(sync_config.get("edited_photos", False))
    # Also save the second file of RAW+JPEG pairs under its own extension
    pairs_enabled = bool(sync_config.get("raw_pairs", False))

    # Track record_ids processed in this run. CloudKit's paginated album
    # queries can return the same record in multiple batches (overlapping
    # ranks), which previously created _1/_2 suffixed duplicate hardlinks
    # because the DB-snapshot dedup below misses records added mid-run.
    seen_record_ids = set()

    # Get already synced records for dedup
    synced_checksums = sync_manifest.get_synced_checksums(account_id, album_name)

    # Fetch all photos from Apple (paginated). 400 is the largest size
    # CloudKit reliably honors; halves the number of HTTP roundtrips
    # versus 200 without triggering rate-limit responses in testing.
    batch_size = 400
    session = requests.Session()

    LOGGER.info("Syncing album '%s' (photo_count=%s)", title, album.photo_count)

    # Per-album perf accumulators (logged once at end of album).
    perf = {
        "fetch_wait": 0.0,   # time main thread blocked on Apple / queue
        "local": 0.0,        # time spent in dedup/exists/conflict loop
        "pairs": 0,          # total photos delivered by Apple
        "batches": 0,        # number of CloudKit batches consumed
        "exists_calls": 0,   # os.path.exists calls in dedup phase
        "exists_time": 0.0,  # cumulative time spent in those exists calls
    }
    progress_lock = threading.Lock()
    disk_full_abort = [False]

    def _process_batch(photos, offset_for_log):
        """Run dedup, conflict, hardlink, and download for one batch."""
        if not photos or disk_full_abort[0]:
            return
        perf["pairs"] += len(photos)
        perf["batches"] += 1
        LOGGER.info("Album '%s': batch at offset=%d, got %d photos",
                    title, offset_for_log, len(photos))

        _t_local = time.time()
        tasks = []

        def _queue_live(photo, image_path):
            """Queue the .MOV of a Live Photo next to its still image.

            Called wherever the still ends up on disk (already synced,
            hardlinked or about to download), so libraries synced before
            the option was enabled get their videos on the next run.
            """
            if not (live_enabled and getattr(photo, "is_live", False) and image_path):
                return
            vid = LiveVideoAsset(photo._master, photo._asset)
            if vid.manifest_id in seen_record_ids:
                return
            seen_record_ids.add(vid.manifest_id)
            vpath = os.path.splitext(image_path)[0] + os.path.splitext(vid.filename)[1]
            known = synced_checksums.get(vid.manifest_id)
            ours = bool(known) and known[1] == vpath
            if ours and known[0] == vid.checksum:
                try:
                    mtime = os.stat(vpath).st_mtime
                except OSError:
                    pass
                else:
                    # Same date fix as for the still image (#91)
                    if _apply_photo_date(vpath, vid.created, target_dir, mtime):
                        progress.files_changed += 1
                    return  # already synced
            if _in_immich(vid.manifest_id, vid.checksum):
                if not ours:
                    sync_manifest.mark_synced(account_id, vid.manifest_id, album_name,
                                              os.path.basename(vpath), vpath,
                                              checksum=vid.checksum, size=vid.size,
                                              created=vid.created)
                return
            with synced_lock:
                # Never clobber a file we don't own (a reservation made by
                # the still's conflict resolution counts as ours).
                if (not ours and vpath not in synced_this_run
                        and _name_taken(vpath, dir_cache)):
                    if not _adopt(vpath, vid):
                        LOGGER.info("Live Photo video skipped, name taken: %s", vpath)
                    return
                synced_this_run.add(vpath)
                _remember_name(vpath, dir_cache)
            if sync_config.get("albums", {}).get("deduplicate_hardlinks", True):
                existing = sync_manifest.find_any_synced_path(account_id, vid.manifest_id)
                if existing and existing != vpath and not os.path.lexists(vpath):
                    try:
                        path_guard.check(target_dir, existing)
                        path_guard.check_parent(target_dir, vpath)
                        os.link(existing, vpath)
                        if sync_manifest.mark_synced(
                                account_id, vid.manifest_id, album_name,
                                os.path.basename(vpath), vpath,
                                checksum=vid.checksum, size=vid.size,
                                created=vid.created):
                            return
                        os.remove(vpath)
                    except OSError as e:
                        LOGGER.info("Hardlink failed (%s); falling back to download", e)
            if not vid.original_url:
                return
            tasks.append((vid, vid.original_url, vpath, os.path.basename(vpath)))

        def _extra_path(extra, image_path, known, suffix, extra_exts):
            """Where to save one more file of a photo, None if the name is taken by
            a file the sync did not create.

            A saved one keeps its place, also after another edit. Unlike a
            Live Photo's video it needs a free name: IMG_1.HEIC and IMG_1.JPG
            can both be edited, and IMG_1.JPG can be the second file of a pair.
            """
            ext = os.path.splitext(extra.filename)[1]
            if known and path_guard.inside(target_dir, known[1]):  # else: a former target folder
                path = os.path.splitext(known[1])[0] + ext
                if os.path.lexists(known[1]) or not _name_taken(path, dir_cache):
                    return path
            path = os.path.splitext(image_path)[0] + suffix + ext
            config = sync_config
            if any(file_owners.get(o.lower())  # also the photo's own original
                   for o in _output_paths(path, extra_exts)):
                config = dict(sync_config, conflict="rename")
            return _resolve_conflict(path, config, synced_this_run, dir_cache, extra_exts)

        def _queue_edited(photo, image_path):
            """Queue the edited version of a photo next to its original.

            Called like _queue_live. If the edit is undone in iCloud, the
            file stays, like photos deleted there.
            """
            if not (edited_enabled and getattr(photo, "is_edited", False) and image_path):
                return
            _queue_extra(photo, EditedAsset(photo._master, photo._asset), image_path, "_edited")

        def _queue_pair(photo, image_path):
            """Queue the second file of a RAW+JPEG pair next to the first."""
            if pairs_enabled and getattr(photo, "is_pair", False) and image_path:
                _queue_extra(photo, PairAsset(photo._master, photo._asset), image_path, "")

        def _queue_extra(photo, extra, image_path, suffix):
            """Queue one more file of a photo, unless it is there already."""
            if extra.manifest_id in seen_record_ids:
                return
            seen_record_ids.add(extra.manifest_id)
            if meta is not None:
                meta[extra.manifest_id] = (photo.is_favorite, photo.location)

            def _save_row(path):
                return sync_manifest.mark_synced(
                    account_id, extra.manifest_id, album_name, extra.filename, path,
                    checksum=extra.checksum, size=extra.size, created=extra.created)

            known = synced_checksums.get(extra.manifest_id)
            current = bool(known) and known[0] == extra.checksum
            if current:
                try:
                    mtime = os.stat(known[1]).st_mtime
                except OSError:
                    pass
                else:
                    if _apply_photo_date(known[1], extra.created, target_dir, mtime):
                        progress.files_changed += 1
                    return  # already synced
            in_immich = _in_immich(extra.manifest_id, extra.checksum)
            if in_immich and current:
                return
            converts = (sync_config.get("formats", "original") in ("jpg_only", "both")
                        and heic_converter.is_heic(extra.filename) and heic_converter.can_convert())
            extra_exts = (".jpg",) if converts else ()
            with synced_lock:
                path = _extra_path(extra, image_path, known, suffix, extra_exts)
                if path is None and not converts and _adopt(
                        os.path.splitext(image_path)[0] + suffix + os.path.splitext(extra.filename)[1], extra):
                    return
                if path is None:
                    LOGGER.info("%s of %s not saved, a file iCloud Sync did not create has its name",
                                "Edited version" if suffix else "Second file", image_path)
                    foreign_skips[0] += 1
                    return
                for out in _output_paths(path, extra_exts):
                    synced_this_run.add(out)
                    _remember_name(out, dir_cache)
                    _own_file(out, photo.id)
            if in_immich:
                _save_row(path)
                return
            if sync_config.get("albums", {}).get("deduplicate_hardlinks", True):
                existing = sync_manifest.find_any_synced_path(
                    account_id, extra.manifest_id, extra.checksum)
                # The existing copy may be the converted .jpg
                link_path = (os.path.splitext(path)[0] + os.path.splitext(existing)[1]
                             if existing else path)
                if existing and not os.path.lexists(link_path):
                    try:
                        path_guard.check(target_dir, existing)
                        path_guard.check_parent(target_dir, link_path)
                        os.link(existing, link_path)
                        if _save_row(link_path):
                            return
                        os.remove(link_path)
                    except OSError as e:
                        LOGGER.info("Hardlink failed (%s); falling back to download", e)
            tasks.append((extra, extra.original_url, path, os.path.basename(path)))

        def _queue_companions(photo, image_path):
            _queue_live(photo, image_path)
            _queue_pair(photo, image_path)
            _queue_edited(photo, image_path)

        for photo in photos:
            if should_stop(account_id):
                break

            if sidecars is not None:
                sidecars.add(photo)
            if photo.id in seen_record_ids:
                # The same original: also a photo duplicated in Photos, which keeps it (#49)
                LOGGER.debug("Skipped (pagination duplicate): %s in %s (asset %s, original %s)", photo.filename, title,
                             (photo._asset or {}).get("recordName"), photo.id)
                if folder_key == "shared_albums":
                    progress.skipped_photos += 1  # posted twice: one file, but counted by Apple
                continue
            seen_record_ids.add(photo.id)
            if listed is not None:
                listed.add(photo)
            if meta is not None:
                meta[photo.manifest_id] = (photo.is_favorite, photo.location)

            redownload_path = None
            if photo.id in synced_checksums:
                existing_checksum, existing_path = synced_checksums[photo.id]
                if existing_checksum and photo.checksum and existing_checksum == photo.checksum:
                    _t_ex = time.time()
                    try:
                        _mtime = os.stat(existing_path).st_mtime
                        _exists = True
                    except OSError:
                        _exists = False
                    perf["exists_time"] += time.time() - _t_ex
                    perf["exists_calls"] += 1
                    if _exists:
                        LOGGER.debug("Skipped (dedup): %s in %s", photo.filename, album_name)
                        # Files synced before #91 still carry the download
                        # day as their date
                        if _apply_photo_date(existing_path, photo.created, target_dir, _mtime):
                            progress.files_changed += 1
                        # Don't increment skipped_photos — these are already
                        # counted in the manifest pre-seed at sync start.
                        progress.save_throttled()
                        _queue_companions(photo, existing_path)
                        continue
                    elif _in_immich(photo.id, photo.checksum):
                        # Local copy deleted after the upload — nothing to do
                        progress.save_throttled()
                        _queue_companions(photo, existing_path)
                        continue
                    elif _name_taken(existing_path, dir_cache):
                        # A case variant took the slot (e.g. Synology Drive
                        # renamed our copy to *_Conflict). Re-resolve the
                        # name instead of recreating the clash (#85).
                        LOGGER.info("File missing but name taken by a case "
                                    "variant, re-resolving: %s", existing_path)
                    elif not path_guard.inside(target_dir, existing_path):
                        # Recorded in a former target folder, e.g. because the
                        # file was already gone when the others were moved:
                        # save it in the present one
                        LOGGER.info("File missing in a former target folder, saving it again: %s", existing_path)
                    else:
                        LOGGER.info("Re-downloading (file missing): %s", existing_path)
                        redownload_path = existing_path
                # The manifest pre-seed already counted this record as
                # skipped, but it is processed again (file missing or photo
                # changed) and will be counted as synced/failed — take it out
                # so the progress can't read "149 of 99" and sit at 100%
                # while downloads still run.
                with progress_lock:
                    progress.skipped_photos = max(0, progress.skipped_photos - 1)

            # HEIC that will be converted also produces <base>.jpg
            converts = (sync_config.get("formats", "original") in ("jpg_only", "both")
                        and heic_converter.is_heic(photo.filename)
                        and heic_converter.can_convert())

            is_adopted = False
            if redownload_path:
                dest_path = redownload_path
                final_path = redownload_path
                if converts and not heic_converter.is_heic(redownload_path):
                    # jpg_only records the converted .jpg in the manifest.
                    # Download to the HEIC name so the converter recreates
                    # the .jpg — writing the original straight to the .jpg
                    # path stored HEIC bytes under a .jpg name.
                    final_path = (os.path.splitext(redownload_path)[0]
                                  + os.path.splitext(photo.filename)[1])
                filename = os.path.basename(final_path)
            else:
                date_subfolder = folder_builder(photo.created)
                filename = _build_filename(photo, sync_config)

                if folder_key == "shared_library":
                    dest_dir = os.path.join(target_dir, SHARED_DIR, date_subfolder)
                elif folder_key == "shared_albums":
                    dest_dir = os.path.join(target_dir, SHARED_ALBUMS_DIR, subfolder, date_subfolder)
                elif subfolder:
                    dest_dir = os.path.join(target_dir, "Albums", subfolder, date_subfolder)
                else:
                    dest_dir = os.path.join(target_dir, "Photostream", date_subfolder)

                if sync_config.get("format_folders"):
                    ext = os.path.splitext(filename)[1].upper().lstrip(".")
                    fmt_folder = ext if ext in ("HEIC", "JPG", "JPEG", "PNG", "MOV", "MP4") else "Other"
                    dest_dir = os.path.join(dest_dir, fmt_folder)

                dest_path = os.path.join(dest_dir, filename)

                if _in_immich(photo.id, photo.checksum):
                    # In Immich through another album and deleted locally:
                    # a manifest row is all this album needs to get the
                    # photo into its Immich album — no download
                    sync_manifest.mark_synced(
                        account_id, photo.manifest_id, album_name, filename, dest_path,
                        checksum=photo.checksum, size=photo.size, created=photo.created)
                    _queue_companions(photo, dest_path)
                    continue

                extra_exts = ((".jpg",) if converts else ()) +                     ((".MOV",) if live_enabled and photo.is_live else ())
                config = sync_config
                with synced_lock:
                    if any(file_owners.get(o.lower(), set()) - {photo.id}
                           for o in _output_paths(dest_path, extra_exts)):
                        config = dict(sync_config, conflict="rename")
                    final_path = _resolve_conflict(dest_path, config,
                                                   synced_this_run, dir_cache,
                                                   extra_exts)
                    is_adopted = final_path is None and not converts and _adopt(dest_path, photo)
                    if is_adopted:
                        _own_file(dest_path, photo.id)
                    elif final_path is None:
                        LOGGER.info("Not saved, a file iCloud Sync did not create has this name: %s", dest_path)
                        foreign_skips[0] += 1
                        if listed is not None:
                            listed.blocked.add(photo.id)
                        progress.skipped_photos += 1
                        progress.save_throttled()
                        continue
                    # Reserve final_path immediately so a parallel batch can't
                    # pick the same name and race us to the file. Was dest_path
                    # before — that was wrong: rename-resolved final_path is
                    # what actually gets written.
                    for out in _output_paths(final_path, extra_exts) if final_path else ():
                        synced_this_run.add(out)
                        _remember_name(out, dir_cache)
                        _own_file(out, photo.id)
                if is_adopted:  # outside the lock, the companions take it
                    progress.skipped_photos += 1
                    progress.save_throttled()
                    _queue_companions(photo, dest_path)
                    continue

            if sync_config.get("albums", {}).get("deduplicate_hardlinks", True) and not redownload_path:
                existing = sync_manifest.find_any_synced_path(account_id, photo.id)
                link_path = final_path
                if existing:
                    # The existing copy may be the converted .jpg — link it
                    # under its own extension, not as <name>.HEIC
                    link_ext = os.path.splitext(existing)[1]
                    if link_ext.lower() != os.path.splitext(final_path)[1].lower():
                        link_path = os.path.splitext(final_path)[0] + link_ext
                if existing and existing != link_path:
                    try:
                        path_guard.check(target_dir, existing)
                        path_guard.check_parent(target_dir, link_path)
                        os.makedirs(os.path.dirname(link_path), exist_ok=True)
                        fs_mode.ensure_readable(os.path.dirname(link_path), folder=True)
                        os.link(existing, link_path)
                        ok = sync_manifest.mark_synced(
                            account_id, photo.id, album_name,
                            os.path.basename(link_path), link_path,
                            checksum=photo.checksum, size=photo.size, created=photo.created
                        )
                        if not ok:
                            # Roll back the hardlink so the next sync sees a
                            # clean state (no orphan file without manifest row).
                            try:
                                os.remove(link_path)
                            except OSError:
                                pass
                            progress.failed_photos += 1
                            progress.save_throttled()
                            continue
                        with synced_lock:
                            synced_this_run.add(link_path)
                        progress.synced_photos += 1
                        progress.save_throttled()
                        LOGGER.debug("Hardlinked %s -> %s", existing, link_path)
                        _queue_companions(photo, link_path)
                        continue
                    except OSError as e:
                        LOGGER.info("Hardlink failed (%s); falling back to download", e)

            download_url = photo.original_url
            if not download_url:
                taken = time.strftime("%Y-%m-%d", time.gmtime(photo.created / 1000)) if photo.created else "unknown"
                LOGGER.warning("No download URL for %s (record %s, taken %s)",
                               photo.filename or "(no name)", photo.id, taken)
                progress.failed_photos += 1
                progress.save_throttled()
                continue

            # final_path is already in synced_this_run (reserved at conflict
            # resolution above for the non-redownload branch). For redownload
            # we add it now so a parallel task can't grab the same path.
            if redownload_path:
                with synced_lock:
                    synced_this_run.add(final_path)
            tasks.append((photo, download_url, final_path, filename))
            _queue_companions(photo, final_path)

        perf["local"] += time.time() - _t_local

        if not tasks:
            return

        workers = max(1, min(8, int(sync_config.get("parallel_downloads", 4) or 4)))
        formats = sync_config.get("formats", "original")
        jpg_quality = max(10, min(100, int(sync_config.get("jpg_quality", 85) or 85)))

        # One-shot warning per sync if the user requested JPG output but no
        # converter is available. Without this, sync silently leaves HEIC
        # files in place and the user thinks conversion is broken.
        if formats in ("jpg_only", "both") and not heic_converter.can_convert():
            LOGGER.warning(
                "HEIC->JPG conversion requested (formats=%s) but no backend is "
                "available. HEIC files will be saved as-is. Install the "
                "SynoCommunity imagemagick package or reinstall this app with "
                "bundled binaries included.", formats,
            )

        def _process(task):
            """Returns (photo, fname, fpath, ok, is_conn_error, is_url_expired, is_disk_full)."""
            photo, url, fpath, fname = task
            if should_stop(account_id):
                return (photo, fname, fpath, False, False, False, False)
            expiry = _url_expiry_time(url)
            if expiry and expiry < int(time.time()):
                return (photo, fname, fpath, False, False, True, False)
            try:
                ok = _download_file(url, fpath, target_dir, session=session,
                                    mtime=photo.created / 1000.0 if photo.created else None)
            except _UrlExpiredError:
                return (photo, fname, fpath, False, False, True, False)
            except _DiskFullError:
                return (photo, fname, fpath, False, False, False, True)
            except Exception as e:
                if _is_connection_error(e):
                    return (photo, fname, fpath, False, True, False, False)
                LOGGER.warning("Download of %s failed: %s", fname, e)
                return (photo, fname, fpath, False, False, False, False)
            if not ok:
                return (photo, fname, fpath, False, False, False, False)
            _apply_photo_date(fpath, photo.created, target_dir)
            if formats in ("jpg_only", "both") and heic_converter.is_heic(fname):
                if heic_converter.can_convert():
                    # The converter would write through a link of that name
                    path_guard.drop_link(os.path.splitext(fpath)[0] + ".jpg")
                    jpg_path = heic_converter.convert_to_jpg(
                        fpath, quality=jpg_quality,
                        mtime=photo.created / 1000.0 if photo.created else None)
                    if jpg_path:
                        _apply_photo_date(jpg_path, photo.created, target_dir)
                        # Its other images exist only in the HEIC
                        if formats == "jpg_only" and not heic_converter.has_more_images(fpath):
                            try:
                                os.remove(fpath)
                            except OSError:
                                pass
                            fpath = jpg_path
                    else:
                        LOGGER.warning("HEIC conversion failed for %s", fname)
                        heic_convert_failures.append(fname)
            return (photo, fname, fpath, True, False, False, False)

        # Proactive URL refresh: if URLs are expired or expiring within the
        # buffer window, refresh them BEFORE starting downloads to avoid a
        # cascade of 410 errors when a large album's URLs all share one expiry.
        now = int(time.time())
        expiring_tasks = []
        valid_tasks = []
        for task in tasks:
            photo, url, fpath, fname = task
            expiry = _url_expiry_time(url)
            if expiry and expiry < now + _URL_EXPIRY_BUFFER:
                expiring_tasks.append(task)
            else:
                valid_tasks.append(task)

        if expiring_tasks and not should_stop(account_id):
            LOGGER.info("Proactive refresh: %d/%d URLs expired or expiring soon",
                        len(expiring_tasks), len(tasks))
            refresh_photos = [t[0] for t in expiring_tasks]
            fresh_urls = {}
            try:
                fresh_urls = album.refresh_urls(refresh_photos)
            except Exception:
                LOGGER.warning("Proactive batch refresh failed, attempting re-auth...")
                try:
                    if client and client.restore_session():
                        photos_svc.session = client.api.session
                        fresh_urls = album.refresh_urls(refresh_photos)
                except Exception:
                    LOGGER.exception("Proactive refresh failed after re-auth")

            refreshed = 0
            kept_old = 0
            already_expired = 0
            now_check = int(time.time())
            for photo, old_url, fpath, fname in expiring_tasks:
                new_url = photo.original_url if photo.id in fresh_urls else None
                if new_url:
                    valid_tasks.append((photo, new_url, fpath, fname))
                    refreshed += 1
                else:
                    expiry = _url_expiry_time(old_url)
                    if expiry and expiry < now_check:
                        already_expired += 1
                        with progress_lock:
                            progress.failed_photos += 1
                    else:
                        valid_tasks.append((photo, old_url, fpath, fname))
                        kept_old += 1
            if refreshed:
                LOGGER.info("Proactively refreshed %d/%d expired URLs",
                            refreshed, len(expiring_tasks))
            if kept_old:
                LOGGER.warning("Proactive refresh: %d photos kept old URL "
                               "(will retry on 410 during download)", kept_old)
            if already_expired:
                LOGGER.warning("Proactive refresh: %d photos with already-expired "
                               "URLs counted as failed (refresh returned no new URL)",
                               already_expired)

        pending_tasks = list(valid_tasks)
        net_retries_used = 0
        url_refresh_used = 0
        _URL_REFRESH_MAX = 3

        while pending_tasks and not should_stop(account_id) and not disk_full_abort[0]:
            pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sync-%s" % account_id)
            conn_retry_tasks = []
            expired_tasks = []
            consecutive_fails = 0
            network_failed = False
            futures = []
            try:
                futures = [pool.submit(_process, t) for t in pending_tasks]
                for fut in as_completed(futures):
                    if should_stop(account_id) or disk_full_abort[0]:
                        for f in futures:
                            f.cancel()
                        break
                    photo, fname, fpath, ok, is_conn_err, is_url_expired, is_disk_full = fut.result()
                    with progress_lock:
                        if is_disk_full:
                            disk_full_abort[0] = True
                            progress.failed_photos += 1
                            LOGGER.error(
                                "Disk full (ENOSPC/EDQUOT) — aborting album '%s'. "
                                "Check available space, inode usage, and folder/user quotas.",
                                album_name)
                            progress.error = "Disk full — sync aborted"
                            for f in futures:
                                f.cancel()
                            break
                        elif ok:
                            consecutive_fails = 0
                            if sync_manifest.mark_synced(
                                account_id, photo.manifest_id, album_name, fname, fpath,
                                checksum=photo.checksum, size=photo.size, created=photo.created
                            ):
                                # These belong to a photo already counted
                                if not isinstance(photo, (LiveVideoAsset, EditedAsset, PairAsset)):
                                    progress.synced_photos += 1
                            else:
                                progress.failed_photos += 1
                        elif is_url_expired:
                            expired_tasks.append((photo, fpath, fname))
                        else:
                            if is_conn_err:
                                consecutive_fails += 1
                            else:
                                consecutive_fails = 0
                            if consecutive_fails >= _NET_CONSECUTIVE_FAIL and not network_failed:
                                LOGGER.warning(
                                    "Album '%s': %d consecutive connection errors — likely network outage",
                                    album_name, consecutive_fails)
                                network_failed = True
                            if network_failed and is_conn_err:
                                conn_retry_tasks.append((photo, photo.original_url, fpath, fname))
                            else:
                                progress.failed_photos += 1
                        progress.save_throttled()
            finally:
                pool.shutdown(wait=True)

            if disk_full_abort[0]:
                progress.save()
                return

            # Batch-refresh expired CDN URLs
            refresh_retry_tasks = []
            if expired_tasks and not should_stop(account_id):
                url_refresh_used += 1
                if url_refresh_used <= _URL_REFRESH_MAX:
                    refresh_photos = [t[0] for t in expired_tasks]
                    fresh_urls = {}
                    try:
                        fresh_urls = album.refresh_urls(refresh_photos)
                    except Exception:
                        LOGGER.warning("Batch URL refresh failed, attempting session re-auth...")
                        try:
                            if client and client.restore_session():
                                photos_svc.session = client.api.session
                                fresh_urls = album.refresh_urls(refresh_photos)
                            else:
                                LOGGER.error("Session re-auth failed")
                        except Exception:
                            LOGGER.exception("Batch refresh failed after re-auth")
                    refreshed = 0
                    for photo, fpath, fname in expired_tasks:
                        url = photo.original_url if photo.id in fresh_urls else None
                        if url:
                            refresh_retry_tasks.append((photo, url, fpath, fname))
                            refreshed += 1
                        else:
                            LOGGER.warning("No fresh download URL for %s — skipped this run", fname)
                            with progress_lock:
                                progress.failed_photos += 1
                    if refreshed:
                        LOGGER.info("Batch-refreshed %d/%d expired URLs",
                                    refreshed, len(expired_tasks))
                else:
                    LOGGER.warning("Max URL refresh retries (%d) exhausted, "
                                   "counting %d as failed",
                                   _URL_REFRESH_MAX, len(expired_tasks))
                    with progress_lock:
                        progress.failed_photos += len(expired_tasks)
                        progress.save()

            retry_tasks = refresh_retry_tasks + conn_retry_tasks

            if not retry_tasks or should_stop(account_id):
                break

            # Handle connection retries with network wait
            if conn_retry_tasks:
                net_retries_used += 1
                if net_retries_used > _NET_RETRY_MAX:
                    LOGGER.warning("Album '%s': max network retries exhausted, counting %d as failed",
                                   album_name, len(conn_retry_tasks))
                    with progress_lock:
                        progress.failed_photos += len(conn_retry_tasks)
                        progress.save()
                    retry_tasks = refresh_retry_tasks
                    if not retry_tasks:
                        break
                else:
                    LOGGER.info("Album '%s': pausing for network recovery (%d files to retry, attempt %d/%d)",
                                album_name, len(conn_retry_tasks), net_retries_used, _NET_RETRY_MAX)
                    progress.error = "Waiting for network... (attempt %d/%d)" % (net_retries_used, _NET_RETRY_MAX)
                    progress.save()

                    if not _wait_for_connectivity(account_id):
                        LOGGER.warning("Album '%s': network not restored, counting %d as failed",
                                       album_name, len(conn_retry_tasks))
                        with progress_lock:
                            progress.failed_photos += len(conn_retry_tasks)
                            progress.save()
                        retry_tasks = refresh_retry_tasks
                        if not retry_tasks:
                            break

            progress.error = ""
            progress.save()
            pending_tasks = retry_tasks

        progress.save()

    total = album.photo_count or 0
    MULTI_TRACK_THRESHOLD = 1000
    NUM_TRACKS = 4

    # Photostream ("All Photos") always uses ASCENDING from 0 because
    # some iCloud accounts return an unreliable CloudKit count (e.g. 49
    # instead of thousands).  ASCENDING + page-until-empty is count-
    # independent and guaranteed to enumerate the full library.
    # Multi-track is only used for album types with reliable counts.
    # Lists of the shared database can only be read from start to end.
    # So are albums with photos of the Shared Library: Apple's count can be
    # above its list, and ranks would then be skipped where both parts meet.
    if (folder_key not in ("photostream",) and not album.sequential
            and not getattr(album, "shared_assets", None)
            and total > MULTI_TRACK_THRESHOLD):
        # Multi-track: N producers fetch disjoint DESCENDING ranges in
        # parallel to hide Apple's ~13s/batch latency. Local processing
        # stays single-threaded on the main consumer (it's only ~3s total
        # compared to ~12min of fetch wait, so no point parallelizing it).
        q = Queue(maxsize=8)
        slice_size = (total + NUM_TRACKS - 1) // NUM_TRACKS
        ends_early = threading.Event()  # Apple did not hand out a part

        def _producer(slice_start, slice_end):
            try:
                off = slice_end - 1
                while off >= slice_start and not should_stop(account_id):
                    limit = min(batch_size, off - slice_start + 1)
                    photos = None
                    for _retry in range(_NET_RETRY_MAX):
                        try:
                            photos = album.photos(limit=limit, offset=off, direction="DESCENDING")
                            break
                        except Exception as e:
                            if _is_permanent_api_error(e):
                                LOGGER.warning("Producer fetch failed at offset=%d: %s (permanent, not retrying)", off, e)
                                break
                            LOGGER.exception("Producer fetch failed at offset=%d (attempt %d)", off, _retry + 1)
                            if _is_connection_error(e):
                                if not _wait_for_connectivity(account_id, max_cycles=3):
                                    break
                            else:
                                time.sleep(2 + _retry * 3)
                    if should_stop(account_id):
                        break
                    if photos is None:
                        ends_early.set()
                        break
                    if not photos:
                        break
                    q.put((off, photos))
                    off -= len(photos)
            finally:
                q.put(None)

        threads = []
        for i in range(NUM_TRACKS):
            s_start = i * slice_size
            s_end = min((i + 1) * slice_size, total)
            if s_start >= s_end:
                continue
            t = threading.Thread(target=_producer, args=(s_start, s_end), daemon=True)
            t.start()
            threads.append(t)

        LOGGER.info("Multi-track fetch: %d producers over %d photos", len(threads), total)
        remaining = len(threads)
        while remaining > 0 and not should_stop(account_id) and not disk_full_abort[0]:
            _t_wait = time.time()
            item = q.get()
            perf["fetch_wait"] += time.time() - _t_wait
            if item is None:
                remaining -= 1
                continue
            off, photos = item
            _process_batch(photos, off)
        if ends_early.is_set():
            progress.list_unread("%s: the photo list could not be read completely" % title)
    else:
        # Single-track with one-batch-ahead prefetch.  Photostream always
        # lands here (ASCENDING from 0, pages until empty — count-independent).
        direction = "ASCENDING"
        offset = 0

        def _fetch_with_retry(lim, off, dirn):
            for _retry in range(_NET_RETRY_MAX):
                try:
                    return album.photos(limit=lim, offset=off, direction=dirn)
                except Exception as e:
                    if _is_permanent_api_error(e):
                        LOGGER.warning("Fetch failed at offset=%d: %s (permanent, not retrying)", off, e)
                        return None
                    LOGGER.exception("Fetch failed at offset=%d (attempt %d)", off, _retry + 1)
                    if _is_connection_error(e):
                        if not _wait_for_connectivity(account_id, max_cycles=3):
                            return None
                    else:
                        time.sleep(2 + _retry * 3)
            return None

        fetch_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sync-%s" % account_id)
        next_future = fetch_pool.submit(_fetch_with_retry, batch_size, offset, direction)

        while not should_stop(account_id) and not disk_full_abort[0]:
            _t_wait = time.time()
            photos = next_future.result()
            perf["fetch_wait"] += time.time() - _t_wait
            if photos is None and not should_stop(account_id):
                if sidecars is not None:
                    sidecars.incomplete = True
                # Not the end of the list: Apple did not hand out the rest
                LOGGER.warning("Album '%s': list ends early at offset=%d, "
                               "the rest follows with the next sync", title, offset)
                progress.list_unread("%s: the photo list could not be read completely" % title)
            if not photos:
                break

            actual_step = len(photos) if direction == "ASCENDING" else -len(photos)
            next_offset = offset + actual_step
            if direction == "DESCENDING" and next_offset < 0:
                next_future = fetch_pool.submit(lambda: [])
            else:
                next_future = fetch_pool.submit(_fetch_with_retry, batch_size, next_offset, direction)

            _process_batch(photos, offset)

            if should_stop(account_id) or disk_full_abort[0]:
                break
            offset = next_offset

        fetch_pool.shutdown(wait=False)

    if foreign_skips[0]:
        progress.warnings = progress.warnings or []
        progress.warnings.append("%d photo(s) of %s not saved: a file iCloud Sync did not create has the same name"
                                 % (foreign_skips[0], title))
    LOGGER.info(
        "PERF album='%s' batches=%d pairs=%d fetch_wait=%.1fs local=%.1fs exists_calls=%d exists_time=%.1fs",
        album_name, perf["batches"], perf["pairs"],
        perf["fetch_wait"], perf["local"], perf["exists_calls"], perf["exists_time"]
    )
    progress.listed[(folder_key, album_name)] = perf["pairs"]

    return heic_convert_failures

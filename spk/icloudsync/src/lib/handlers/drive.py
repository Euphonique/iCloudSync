"""
Drive Handler — iCloud Drive sync of one account.

Actions:
  get      — Settings, progress of the current/last run and manifest stats
  set      — Save settings (not while a Drive sync runs)
  list     — Subfolders and files of one folder (parent=drivewsid, default root)
  app_info — Subfolder flag and file count of app folders (ids=JSON list)
  start    — Start a Drive sync in the background (full=1: full scan)
  stop     — Ask a running Drive sync to stop
  confirm_deletes — Release deletions held back by the safety brake
  rename   — Rename a file in iCloud (id, parent, name); the NAS copy follows
  trash    — Move files to the iCloud trash (items=JSON [{id, parent}])
  local_path — File Station path of a synced file (id)
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import config_manager
import drive_engine
import messages
from drive_manifest import DriveManifest


def _err(code, message):
    return {"success": False, "error": {"code": code, "message": message}}


def handle(params):
    action = params.getvalue("action", "")
    account_id = params.getvalue("account_id", "").strip()
    account = config_manager.get_account(account_id) if account_id else None
    if not account:
        return _err(301, "Unknown account")
    if action == "get":
        return _get(account_id)
    if action == "set":
        return _set(account_id, params)
    if action == "app_info":
        try:
            ids = json.loads(params.getvalue("ids", "") or "[]")
        except ValueError:
            ids = []
        return _app_info(account_id, account, ids)
    if action == "list":
        return _list(account_id, account, params.getvalue("parent", "").strip())
    if action == "start":
        return _start(account_id, account, params.getvalue("full", "") == "1")
    if action == "stop":
        drive_engine.request_stop(account_id)
        return {"success": True, "data": {}}
    if action == "rename":
        return _rename(account_id, account, params)
    if action == "trash":
        return _trash(account_id, account, params)
    if action == "local_path":
        return _local_path(account_id, params.getvalue("id", "").strip())
    if action == "reset_defaults":
        # Sync options only: the target folder and the selection stay
        defaults = config_manager.drive_defaults()
        settings = config_manager.get_drive_settings(account_id)
        for k in ("mode", "local_delete", "remote_delete", "poll_minutes", "parallel", "keep_versions"):
            settings[k] = defaults[k]
        config_manager.save_drive_settings(account_id, settings)
        return _get(account_id)
    if action == "reset_db":
        # Next run compares everything again; copies already on the NAS that
        # match iCloud are adopted, not downloaded again
        with drive_engine.paused(account_id) as ok:
            if not ok:
                return _err(304, "The running Drive sync did not stop in time — please try again")
            m = DriveManifest(account_id)
            try:
                m.clear()
            finally:
                m.close()
        return _get(account_id)
    if action == "confirm_space":
        m = DriveManifest(account_id)
        try:
            m.set("allow_low_space", 1)
        finally:
            m.close()
        return _start(account_id, account, True)
    if action == "confirm_deletes":
        m = DriveManifest(account_id)
        try:
            m.set("allow_deletes", 1)
            m.set("allow_local_deletes", 1)
            # the brake for mass changes is released the same way
            m.set("allow_changes", 1)
            m.set("allow_local_changes", 1)
            m.set("needs_full", 1)
        finally:
            m.close()
        return _start(account_id, account, True)
    if action == "release_hold":
        # The user checked the files flagged as encrypted: sync again, and
        # let those through once (drive_guard)
        m = DriveManifest(account_id)
        try:
            m.set("ransom_hold", None)
            m.set("allow_suspicious", 1)
            m.set("needs_full", 1)
            m.set("local_skip", None)
        finally:
            m.close()
        return _start(account_id, account, True)
    return _err(101, "Unknown action")


def _running(account_id):
    p = drive_engine.DriveProgress.load(account_id)
    drive_engine.heal_stale_progress(p)
    return p.status in ("syncing", "starting"), p


def _get(account_id):
    _, progress = _running(account_id)
    m = DriveManifest(account_id)
    try:
        stats = m.stats()
        stats["last_full"] = int(float(m.get("last_full", 0) or 0))
        stats["last_run"] = int(float(m.get("last_run", 0) or 0))
        stats["pending_deletes"] = int(m.get("pending_deletes", 0) or 0)
        stats["pending_local_deletes"] = int(m.get("pending_local_deletes", 0) or 0)
        stats["pending_changes"] = int(m.get("pending_changes", 0) or 0)
        stats["pending_local_changes"] = int(m.get("pending_local_changes", 0) or 0)
        try:
            stats["ransom_hold"] = json.loads(m.get("ransom_hold") or "null")
        except ValueError:
            stats["ransom_hold"] = None
        try:
            stats["space_short"] = json.loads(m.get("space_short") or "null")
        except ValueError:
            stats["space_short"] = None
    finally:
        m.close()
    settings = config_manager.get_drive_settings(account_id)
    # The scheduler checks every poll_minutes once the first run is done
    next_check = 0
    if settings["enabled"] and drive_engine.first_run_done(account_id):
        try:
            last_poll = os.path.getmtime(os.path.join(config_manager.get_account_dir(account_id),
                                                      ".drive_last_poll"))
            next_check = int(last_poll + int(settings["poll_minutes"]) * 60)
        except (OSError, TypeError, ValueError):
            pass
    return {"success": True, "data": {
        "settings": settings,
        "progress": messages.progress(progress.to_dict()),
        "stats": stats,
        "first_run_done": drive_engine.first_run_done(account_id),
        "next_check": next_check,
    }}


def _set(account_id, params):
    # Saving works during a run: the run keeps its selection, re-reads mode
    # and delete settings before they matter, and a selection change made
    # meanwhile survives it (needs_full newer than the run's start). Only a
    # new target folder stops the run first.
    try:
        data = json.loads(params.getvalue("settings", "") or "{}")
    except ValueError:
        return _err(402, "Invalid settings")
    old = config_manager.get_drive_settings(account_id)
    settings = dict(old)
    if "enabled" in data:
        settings["enabled"] = bool(data["enabled"])
    if data.get("local_delete") in config_manager.DRIVE_LOCAL_DELETE:
        settings["local_delete"] = data["local_delete"]
    if data.get("mode") in config_manager.DRIVE_MODES:
        settings["mode"] = data["mode"]
    if data.get("remote_delete") in config_manager.DRIVE_REMOTE_DELETE:
        settings["remote_delete"] = data["remote_delete"]
    if "root" in data:
        settings["root"] = bool(data["root"])
    if "keep_versions" in data:
        settings["keep_versions"] = bool(data["keep_versions"])
    if data.get("parallel") in (1, 2, 4, 6, 8):
        settings["parallel"] = data["parallel"]
    if isinstance(data.get("marks"), dict):
        settings["marks"] = _clean_marks(data["marks"])
    if isinstance(data.get("files"), dict):
        settings["files"] = _clean_file_marks(data["files"])
    try:
        settings["poll_minutes"] = min(1440, max(1, int(data.get("poll_minutes", old["poll_minutes"]))))
    except (TypeError, ValueError):
        return _err(402, "Invalid check interval")

    target = str(data.get("target_dir", old["target_dir"]) or "").strip()
    if settings["enabled"] and not target:
        return _err(402, "Please choose a target folder for iCloud Drive")
    new_target = target != old["target_dir"]
    if target and new_target:
        # Store the real path, like the photo target: the scheduler has no
        # DSM session to resolve /home/... or a share name later
        from handlers.config import (_get_dsm_username, _grant_share_access, _resolve_home_path,
                                     _resolve_share_path)
        from sync_engine import _resolve_target_dir, _writable
        target = _resolve_home_path(_resolve_share_path(target), _get_dsm_username())
        resolved = _resolve_target_dir(target, account_id)
        if resolved.startswith("__"):
            return _err(402, "The folder %s cannot be used" % target)
        # The package writes as its own user: only where this DSM user may
        import users
        if not users.write_allowed(resolved):
            return {"success": False, "error": {"code": 403, "no_permission": True,
                    "message": "You do not have write permission for this folder in DSM"}}
        photo_target = _resolve_target_dir(
            config_manager.get_sync_config(account_id).get("target_dir", ""), account_id)
        if _overlaps(resolved, photo_target):
            return _err(402, "The iCloud Drive folder must not be inside the photo folder or contain it")
        if not _writable(resolved):
            _grant_share_access(resolved)
            if not _writable(resolved):
                return _err(403, "The package user 'iCloudSync' cannot write to %s" % target)
        new_target = target != old["target_dir"]
    settings["target_dir"] = target

    if not (new_target and old["target_dir"]):
        _save_drive(account_id, settings, old)
        return _get(account_id)
    # Synced files in the old folder: ask first (like the photo target),
    # "move" takes them along, "clear" starts over in the new folder
    from sync_engine import _resolve_target_dir
    old_real = _resolve_target_dir(old["target_dir"], account_id)
    new_real = _resolve_target_dir(target, account_id)
    if os.path.realpath(old_real) == os.path.realpath(new_real):
        # The same folder, written differently: nothing to move or reset
        _save_drive(account_id, settings, old)
        return _get(account_id)
    m = DriveManifest(account_id)
    try:
        synced = m.stats()["files"]
    finally:
        m.close()
    action = params.getvalue("target_action", "").strip()
    has_old = not old_real.startswith("__") and any(
        os.path.isdir(os.path.join(old_real, d)) for d in (drive_engine.DRIVE_DIR, drive_engine.APPS_DIR))
    if action not in ("move", "clear"):
        if synced and has_old:
            return {"success": False, "error": {
                "code": 409, "message": "The target folder changed",
                "target_dir_changed": True, "manifest_total": synced,
                "old_target_dir": old["target_dir"], "new_target_dir": target}}
        action = "clear"
    if action == "move" and _overlaps(old_real, new_real):
        return _err(402, "The new folder must not be inside the old one or contain it")
    # The manifest changes with the lock held, so no run works on it meanwhile
    with drive_engine.paused(account_id) as ok:
        if not ok:
            return _err(304, "The running Drive sync did not stop in time — please try again")
        m = DriveManifest(account_id)
        try:
            if action == "move":
                # The paths in the manifest are relative to the target: they
                # stay right once the files are moved (next run, first step)
                m.set("move_from", old_real)
            else:
                # Start over; files already there that match iCloud are
                # adopted, not downloaded again
                m.clear()
        finally:
            m.close()
        config_manager.save_drive_settings(account_id, settings)
    if action == "move":
        account = config_manager.get_account(account_id) or {}
        _start(account_id, account, False)
    return _get(account_id)


def _save_drive(account_id, settings, old):
    if (settings["root"], settings["marks"], settings["files"]) != (old["root"], old["marks"], old["files"]):
        # Incremental runs only read changed folders; a new selection needs
        # one walk over the whole tree. The time tells a run that started
        # earlier not to clear it.
        m = DriveManifest(account_id)
        try:
            m.set("needs_full", int(time.time()))
        finally:
            m.close()
    config_manager.save_drive_settings(account_id, settings)


def _clean_marks(marks):
    out = {}
    for fid, v in list(marks.items())[:5000]:
        if not isinstance(fid, str) or not isinstance(v, dict):
            continue
        anc = [a for a in (v.get("ancestors") or []) if isinstance(a, str)][:100]
        out[fid] = {"on": bool(v.get("on")), "ancestors": anc}
    return out


def _clean_file_marks(files):
    out = {}
    for doc, v in list(files.items())[:20000]:
        if not isinstance(doc, str) or not isinstance(v, dict) or not isinstance(v.get("parent"), str):
            continue
        anc = [a for a in (v.get("ancestors") or []) if isinstance(a, str)][:100]
        out[doc] = {"on": bool(v.get("on")), "parent": v["parent"], "ancestors": anc}
    return out


def _overlaps(a, b):
    if not a or not b or a.startswith("__") or b.startswith("__"):
        return False
    a, b = os.path.realpath(a), os.path.realpath(b)
    return a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)


ICON_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,150}$")


def icon_dir(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), "drive_icons")


def _app_icon(account_id, api, item):
    """Cache key of an app folder's icon, fetched once from drivews.

    The icon URLs need the iCloud session, so the browser cannot load them
    itself; api.cgi (method drive_icon) serves the cached file instead.
    """
    icons = item.get("icons") or []
    if item.get("type") != "APP_LIBRARY" or not icons:
        return None
    # Small and sharp: a 32/40 px icon for a 16 px slot on HiDPI screens
    best = min(icons, key=lambda i: (abs((i.get("size") or 0) - 36), i.get("type") != "OSX"))
    url = best.get("url") or ""
    m = re.search(r"[?&]id=([^&]+)", url)
    if not m:
        return None
    key = re.sub(r"[^A-Za-z0-9._-]", "_", m.group(1))[:150]
    path = os.path.join(icon_dir(account_id), key + ".png")
    if os.path.isfile(path):
        return key
    try:
        r = api.session.get(url, params=api.params, timeout=(10, 20))
        if r.status_code != 200 or not r.content.startswith(b"\x89PNG"):
            return None
        os.makedirs(icon_dir(account_id), exist_ok=True)
        _write(path, r.content)
        return key
    except Exception:
        return None


class _NotSignedIn(Exception):
    pass


def _quick(account_id, account, fn):
    """(client, fn(client)) — first with the cached session (no validation
    request, saves ~0.9 s per click), once more after a full sign-in check
    if Apple refuses or returns nothing."""
    import icloud_client
    client = icloud_client.get_client(account_id, account["apple_id"])
    if client.quick_session():
        try:
            return client, fn(client)
        except Exception:
            pass
    if not client.restore_session():
        raise _NotSignedIn()
    return client, fn(client)


def _app_info(account_id, account, ids):
    """App folders come without file counts and sizes, so whether they hold
    subfolders is unknown. Read them (20 per request) to find out; without
    subfolders the direct file count is also the exact total."""
    from drive_client import DriveClient
    ids = [i for i in ids if isinstance(i, str)][:200]
    try:
        _client, listed = _quick(account_id, account, lambda c: DriveClient(c.api).folders(ids))
    except _NotSignedIn:
        return _err(303, "Not authenticated")
    except Exception as e:
        return _err(500, str(e))
    info = {}
    for fid, listing in listed.items():
        items = listing.get("items") or []
        sub = any(it.get("type") in ("FOLDER", "APP_LIBRARY") for it in items)
        # No total size either: files plus the subfolders' totals
        size = 0
        for it in items:
            part = it.get("size") if it.get("type") == "FILE" else it.get("assetQuota")
            if part is None:
                size = None
                break
            size += part
        info[fid] = {"subfolders": sub, "files": None if sub else len(items), "size": size}
    return {"success": True, "data": {"folders": info}}


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _list(account_id, account, parent):
    """Subfolders and files of one iCloud Drive folder, with sync state.

    file "state": synced (local copy is current), pending (selected, not
    downloaded yet) or off (folder not selected).
    """
    from drive_client import ROOT, content_tag, full_name, unlistable
    parent = parent or ROOT

    def read(client):
        from drive_client import DriveClient
        found = DriveClient(client.api).folders([parent]).get(parent)
        if found is None:
            raise RuntimeError("This folder could not be read from iCloud Drive")
        return found

    try:
        client, folder = _quick(account_id, account, read)
    except _NotSignedIn:
        return _err(303, "Not authenticated")
    except Exception as e:
        return _err(500, "iCloud Drive could not be read: %s" % e)
    m = DriveManifest(account_id)
    try:
        sel = drive_engine.Selection.of(config_manager.get_drive_settings(account_id), m)
        try:
            unavailable = json.loads(m.get("unavailable") or "{}")
        except ValueError:
            unavailable = {}
        sel.parent.update({it["drivewsid"]: parent for it in folder["items"]
                           if it.get("type") in ("FOLDER", "APP_LIBRARY")})
        folders, files = [], []
        for it in folder["items"]:
            if unlistable(it):
                continue  # subfolder of a shared folder: cannot be read or synced yet
            if it.get("type") in ("FOLDER", "APP_LIBRARY"):
                # fileCount counts all files below, directChildrenCount the
                # direct entries: equal means (almost always) no subfolders.
                # App folders come without counts -> unknown (None).
                fc, dc = it.get("fileCount"), it.get("directChildrenCount")
                folders.append({"id": it["drivewsid"], "name": full_name(it), "type": it["type"],
                                "files": fc or 0, "size": it.get("assetQuota"),
                                "subfolders": None if fc is None or dc is None else dc != fc,
                                "icon": _app_icon(account_id, client.api, it)})
            else:
                row = m.file(it["docwsid"])
                if row and content_tag(row["etag"]) == content_tag(it.get("etag")):
                    state = "synced"
                elif unavailable.get(it["docwsid"]) == it.get("etag"):
                    state = "unavailable"  # iCloud cannot give it out (#8)
                else:
                    state = "pending" if sel.file_on(parent, it["docwsid"]) else "off"
                files.append({"id": it["docwsid"], "zone": it.get("zone"), "name": full_name(it),
                              "size": it.get("size") or 0, "modified": it.get("dateModified", ""),
                              "state": state})
    finally:
        m.close()
    # App folders come without counts; the tree asks for them afterwards
    # (action app_info) so this listing is not held up by 24 more reads
    folders.sort(key=lambda x: (x["type"] != "FOLDER", x["name"].lower()))
    files.sort(key=lambda x: x["name"].lower())
    return {"success": True, "data": {"parent": parent, "folders": folders, "files": files}}


# --- file operations from the file list (act in iCloud; the NAS copy
# follows with the next sync, which is started right away) ---

def _follow_up(account_id, account):
    """Let the NAS copy catch up now instead of at the next check."""
    settings = config_manager.get_drive_settings(account_id)
    if settings["enabled"] and settings["target_dir"] and drive_engine.first_run_done(account_id):
        _start(account_id, account, False)


def _items_in(client, parent, ids):
    """Current drivews entries (with etag) of the given docwsids in parent."""
    from drive_client import DriveClient
    listing = DriveClient(client.api).folders([parent]).get(parent)
    if listing is None:
        raise RuntimeError("This folder could not be read from iCloud Drive")
    return {it.get("docwsid"): it for it in listing["items"] if it.get("docwsid") in ids}


def _rename(account_id, account, params):
    from drive_client import DriveClient, full_name
    doc_id = params.getvalue("id", "").strip()
    parent = params.getvalue("parent", "").strip()
    name = (params.getvalue("name", "") or "").strip()
    if not name or "/" in name or name in (".", "..") or len(name) > 255:
        return _err(402, "Invalid name")

    def do(client):
        drive = DriveClient(client.api)
        listing = drive.folders([parent]).get(parent)
        if listing is None:
            raise RuntimeError("This folder could not be read from iCloud Drive")
        item = next((it for it in listing["items"] if it.get("docwsid") == doc_id), None)
        if not item:
            raise RuntimeError("The file is no longer in this folder")
        if any(full_name(it) == name for it in listing["items"] if it.get("docwsid") != doc_id):
            raise ValueError("A file named %s already exists in this folder" % name)
        drive.rename(item, name)

    try:
        _quick(account_id, account, do)
    except _NotSignedIn:
        return _err(303, "Not authenticated")
    except ValueError as e:
        return _err(409, str(e))
    except Exception as e:
        return _err(500, "Could not rename: %s" % e)
    _follow_up(account_id, account)
    return {"success": True, "data": {}}


def _trash(account_id, account, params):
    """Files to iCloud's "Recently Deleted" (30 days) — the NAS copy goes to
    the recycle bin with the next sync, as for any deletion in iCloud."""
    from drive_client import DriveClient
    try:
        items = json.loads(params.getvalue("items", "") or "[]")[:500]
    except ValueError:
        items = []
    by_parent = {}
    for it in items:
        if isinstance(it, dict) and it.get("id") and it.get("parent"):
            by_parent.setdefault(it["parent"], set()).add(it["id"])
    if not by_parent:
        return _err(402, "No files")

    def do(client):
        found = []
        for parent, ids in by_parent.items():
            found += list(_items_in(client, parent, ids).values())
        DriveClient(client.api).trash(found)
        return len(found)

    try:
        _client, count = _quick(account_id, account, do)
    except _NotSignedIn:
        return _err(303, "Not authenticated")
    except Exception as e:
        return _err(500, "Could not delete: %s" % e)
    _follow_up(account_id, account)
    return {"success": True, "data": {"count": count}}


def _local_path(account_id, doc_id):
    """File Station path ("/share/dir/file") of a synced file."""
    from drive_engine import _DriveSync
    settings = config_manager.get_drive_settings(account_id)
    m = DriveManifest(account_id)
    try:
        row = m.file(doc_id)
        if not row:
            return _err(404, "Not synced to the NAS")
        rel = _DriveSync._path_fn(m.all_folders())(row["parent"])
    finally:
        m.close()
    if rel is None:
        return _err(404, "Not synced to the NAS")
    from sync_engine import _resolve_target_dir
    target = _resolve_target_dir(settings["target_dir"], account_id)
    path = os.path.join(target, rel, row["name"]) if rel else os.path.join(target, row["name"])
    if not os.path.exists(path):
        return _err(404, "The NAS copy is missing")
    # /volume1/share/dir/file -> /share/dir/file (File Station's view)
    share_path = re.sub(r"^/volume\d+", "", path)
    return {"success": True, "data": {"path": share_path, "folder": os.path.dirname(share_path)}}


def _start(account_id, account, full):
    if account.get("status") != "authenticated":
        return _err(303, "Account not authenticated")
    settings = config_manager.get_drive_settings(account_id)
    if not settings["enabled"] or not settings["target_dir"]:
        return _err(402, "iCloud Drive sync is not set up")
    running, _ = _running(account_id)
    if running:
        return _err(304, "Drive sync already running")
    progress = drive_engine.DriveProgress(account_id)
    progress.status = "starting"
    progress.save()
    pkg_target = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    runner = os.path.join(pkg_target, "bin", "drive_runner.py")
    log_file = os.path.join(config_manager.PKG_VAR, "logs", "sync.log")
    try:
        with open(log_file, "a") as lf:
            subprocess.Popen([sys.executable, runner, account_id] + (["--full"] if full else []),
                             stdout=lf, stderr=lf, stdin=subprocess.DEVNULL, start_new_session=True)
    except Exception as e:
        progress.status = "error"
        progress.error = "Failed to start Drive sync: %s" % e
        progress.save()
        return _err(500, str(e))
    return {"success": True, "data": {}}


# --- downloads to the browser (raw responses, called by api.cgi) ---

def _plain(status, text):
    sys.stdout.write("Status: %s\r\nContent-Type: text/plain\r\n\r\n%s\n" % (status, text))
    sys.stdout.flush()


def _disposition(name):
    """attachment header with an ASCII fallback and the UTF-8 name."""
    from urllib.parse import quote
    ascii_name = name.encode("ascii", "replace").decode("ascii").replace('"', "_").replace("?", "_")
    return "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_name, quote(name, safe=""))


def _session_drive(account_id):
    import icloud_client
    from drive_client import DriveClient
    account = config_manager.get_account(account_id)
    if not account:
        return None
    client = icloud_client.get_client(account_id, account["apple_id"])
    if not client.restore_session():
        return None
    return DriveClient(client.api)


def _clean_name(name):
    # Control characters (CR/LF) would break out of the Content-Disposition header
    name = re.sub(r"[\x00-\x1f\x7f]", "", (name or "").replace("/", "_").replace("\\", "_")).strip()
    return name or "file"


def _clean_zone(zone):
    """The zone goes into the docws URL path: an id, nothing else."""
    zone = (zone or "").strip()
    return zone if re.match(r"^[A-Za-z0-9._~-]{1,100}$", zone) else None


def stream_file(params):
    """method=drive_file: one iCloud Drive file as browser download, streamed
    from Apple (no copy on the NAS, so multi-GB files work)."""
    import requests
    account_id = params.getvalue("account_id", "").strip()
    item = {"docwsid": params.getvalue("id", "").strip(), "zone": _clean_zone(params.getvalue("zone", ""))}
    name = _clean_name(params.getvalue("name", ""))
    drive = _session_drive(account_id) if item["docwsid"] else None
    if not drive:
        return _plain("403 Forbidden", "Not available")
    try:
        url, package = drive.download_url(item)
        r = requests.get(url, stream=True, timeout=(15, 120))
        r.raise_for_status()
    except Exception as e:
        return _plain("502 Bad Gateway", "Download failed: %s" % e)
    out = sys.stdout.buffer
    out.write(b"Content-Type: application/octet-stream\r\n")
    if r.headers.get("Content-Length") and not package:
        out.write(("Content-Length: %s\r\n" % r.headers["Content-Length"]).encode())
    # iWork documents arrive as ZIP — which is the .pages/.numbers file itself
    out.write(("Content-Disposition: %s\r\n\r\n" % _disposition(name)).encode())
    for chunk in r.iter_content(chunk_size=1024 * 1024):
        if chunk:
            out.write(chunk)
    out.flush()


def stream_zip(params):
    """method=drive_zip (form POST): several files as one ZIP, written while
    it is sent — neither the NAS nor the browser holds it in memory. Files
    that fail are listed in _errors.txt at the end of the archive."""
    import zipfile
    import requests
    account_id = params.getvalue("account_id", "").strip()
    try:
        items = json.loads(params.getvalue("items", "") or "[]")[:1000]
    except ValueError:
        items = []
    items = [it for it in items if isinstance(it, dict) and it.get("id")]
    drive = _session_drive(account_id) if items else None
    if not drive:
        return _plain("400 Bad Request", "No files")
    zipname = _clean_name(params.getvalue("zipname", "") or "iCloud Drive.zip")
    out = sys.stdout.buffer
    out.write(b"Content-Type: application/zip\r\n")
    out.write(("Content-Disposition: %s\r\n\r\n" % _disposition(zipname)).encode())
    out.flush()
    used, failed = set(), []
    # An unseekable output makes zipfile write data descriptors: streaming
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
        for it in items:
            # "folder" (download list across folders) keeps files in their folders
            folder = "/".join(_clean_name(p) for p in str(it.get("folder") or "").split("/") if p.strip(" ."))
            name = (folder + "/" if folder else "") + _clean_name(it.get("name"))
            base, ext = os.path.splitext(name)
            n = 2
            while name in used:
                name = "%s (%d)%s" % (base, n, ext)
                n += 1
            used.add(name)
            try:
                url, _package = drive.download_url({"docwsid": it["id"], "zone": _clean_zone(it.get("zone"))})
                r = requests.get(url, stream=True, timeout=(15, 120))
                r.raise_for_status()
                # The iCloud modification date instead of 1980-01-01
                info = zipfile.ZipInfo(name, date_time=_zip_time(it.get("modified")))
                with zf.open(info, "w", force_zip64=True) as dst:
                    for chunk in r.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            dst.write(chunk)
            except Exception as e:
                failed.append("%s: %s" % (name, e))
        if failed:
            zf.writestr("_errors.txt", "\n".join(failed) + "\n")
    out.flush()


def _zip_time(iso):
    """drivews date "2026-12-19T13:56:10Z" -> local time tuple for ZipInfo."""
    import time
    from drive_engine import _iso_ts
    ts = _iso_ts(iso)
    if ts < 315532800:  # ZIP cannot hold dates before 1980
        ts = time.time()
    return time.localtime(ts)[:6]

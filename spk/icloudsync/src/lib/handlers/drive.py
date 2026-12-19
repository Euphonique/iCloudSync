"""
Drive Handler — iCloud Drive sync of one account.

Actions:
  get      — Settings, progress of the current/last run and manifest stats
  set      — Save settings (not while a Drive sync runs)
  list     — Subfolders and files of one folder (parent=drivewsid, default root)
  start    — Start a Drive sync in the background (full=1: full scan)
  stop     — Ask a running Drive sync to stop
  confirm_deletes — Release deletions held back by the safety brake
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import config_manager
import drive_engine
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
    if action == "list":
        return _list(account_id, account, params.getvalue("parent", "").strip())
    if action == "start":
        return _start(account_id, account, params.getvalue("full", "") == "1")
    if action == "stop":
        drive_engine.request_stop(account_id)
        return {"success": True, "data": {}}
    if action == "confirm_deletes":
        m = DriveManifest(account_id)
        try:
            m.set("allow_deletes", 1)
            m.set("needs_full", 1)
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
        "progress": progress.to_dict(),
        "stats": stats,
        "first_run_done": drive_engine.first_run_done(account_id),
        "next_check": next_check,
    }}


def _set(account_id, params):
    running, _ = _running(account_id)
    if running:
        return _err(304, "A Drive sync is running — stop it or wait until it has finished")
    try:
        data = json.loads(params.getvalue("settings", "") or "{}")
    except ValueError:
        return _err(402, "Invalid settings")
    old = config_manager.get_drive_settings(account_id)
    settings = dict(old)
    if "enabled" in data:
        settings["enabled"] = bool(data["enabled"])
    if data.get("remote_delete") in config_manager.DRIVE_REMOTE_DELETE:
        settings["remote_delete"] = data["remote_delete"]
    if "root" in data:
        settings["root"] = bool(data["root"])
    if isinstance(data.get("marks"), dict):
        settings["marks"] = _clean_marks(data["marks"])
    try:
        settings["poll_minutes"] = min(1440, max(1, int(data.get("poll_minutes", old["poll_minutes"]))))
    except (TypeError, ValueError):
        return _err(402, "Invalid check interval")

    target = str(data.get("target_dir", old["target_dir"]) or "").strip()
    if settings["enabled"] and not target:
        return _err(402, "Please choose a target folder for iCloud Drive")
    if target:
        from handlers.config import _grant_share_access
        from sync_engine import _resolve_target_dir, _writable
        resolved = _resolve_target_dir(target, account_id)
        if resolved.startswith("__"):
            return _err(402, "The folder %s cannot be used" % target)
        photo_target = _resolve_target_dir(
            config_manager.get_sync_config(account_id).get("target_dir", ""), account_id)
        if _overlaps(resolved, photo_target):
            return _err(402, "The iCloud Drive folder must not be inside the photo folder or contain it")
        if not _writable(resolved):
            _grant_share_access(resolved)
            if not _writable(resolved):
                return _err(403, "The package user 'iCloudSync' cannot write to %s" % target)
    settings["target_dir"] = target

    m = DriveManifest(account_id)
    try:
        if target != old["target_dir"] and old["target_dir"]:
            # A new target starts from scratch; files already there that
            # match iCloud (size + date) are adopted, not downloaded again
            m.clear()
        elif (settings["root"], settings["marks"]) != (old["root"], old["marks"]):
            # Incremental runs only read changed folders; a new selection
            # needs one walk over the whole tree
            m.set("needs_full", 1)
    finally:
        m.close()
    config_manager.save_drive_settings(account_id, settings)
    return _get(account_id)


def _clean_marks(marks):
    out = {}
    for fid, v in list(marks.items())[:5000]:
        if not isinstance(fid, str) or not isinstance(v, dict):
            continue
        anc = [a for a in (v.get("ancestors") or []) if isinstance(a, str)][:100]
        out[fid] = {"on": bool(v.get("on")), "ancestors": anc}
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


def _app_folder_contents(drive, folders):
    """App folders come without file counts, so whether they hold
    subfolders is unknown. Read them (20 per request) to find out; without
    subfolders the direct file count is also the exact total."""
    unknown = {f["id"]: f for f in folders if f["subfolders"] is None}
    if not unknown:
        return
    try:
        listed = drive.folders(list(unknown))
    except Exception:
        return  # the tree keeps the chevron until the folder is opened
    for fid, listing in listed.items():
        items = listing.get("items") or []
        sub = any(it.get("type") in ("FOLDER", "APP_LIBRARY") for it in items)
        unknown[fid]["subfolders"] = sub
        if not sub:
            unknown[fid]["files"] = len(items)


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
    import icloud_client
    from drive_client import ROOT, DriveClient, content_tag, full_name
    parent = parent or ROOT
    client = icloud_client.get_client(account_id, account["apple_id"])
    if not client.restore_session():
        return _err(303, "Not authenticated")
    try:
        drive = DriveClient(client.api)
        folder = drive.folders([parent]).get(parent)
    except Exception as e:
        return _err(500, "iCloud Drive could not be read: %s" % e)
    if folder is None:
        return _err(500, "This folder could not be read from iCloud Drive")
    m = DriveManifest(account_id)
    try:
        sel = drive_engine.Selection(config_manager.get_drive_settings(account_id),
                                     m.all_folders())
        sel.parent.update({it["drivewsid"]: parent for it in folder["items"]
                           if it.get("type") in ("FOLDER", "APP_LIBRARY")})
        parent_on = sel.on(parent)
        folders, files = [], []
        for it in folder["items"]:
            if it.get("type") in ("FOLDER", "APP_LIBRARY"):
                # fileCount counts all files below, directChildrenCount the
                # direct entries: equal means (almost always) no subfolders.
                # App folders come without counts -> unknown (None).
                fc, dc = it.get("fileCount"), it.get("directChildrenCount")
                folders.append({"id": it["drivewsid"], "name": full_name(it), "type": it["type"],
                                "files": fc or 0,
                                "subfolders": None if fc is None or dc is None else dc != fc,
                                "icon": _app_icon(account_id, client.api, it)})
            else:
                row = m.file(it["docwsid"])
                if row and content_tag(row["etag"]) == content_tag(it.get("etag")):
                    state = "synced"
                else:
                    state = "pending" if parent_on else "off"
                files.append({"name": full_name(it), "size": it.get("size") or 0,
                              "modified": it.get("dateModified", ""), "state": state})
    finally:
        m.close()
    _app_folder_contents(drive, folders)
    folders.sort(key=lambda x: (x["type"] != "FOLDER", x["name"].lower()))
    files.sort(key=lambda x: x["name"].lower())
    return {"success": True, "data": {"parent": parent, "folders": folders, "files": files}}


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

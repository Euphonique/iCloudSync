"""
Free iCloud Handler — delete photos in iCloud that are saved on the NAS.

Actions:
  get     — rules, automatic run, progress and results
  albums  — the albums of the personal library, to choose those to keep
  scan    — save the rules and look for photos in the background
  list    — photos the last scan found
  delete  — delete exactly those in the background
  auto    — turn the automatic run after every sync on or off
  stop    — stop a running scan or deletion
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import config_manager
import free_icloud
import messages
from sync_engine import SyncProgress, heal_stale_progress


def _error(code, message):
    return {"success": False, "error": {"code": code, "message": message}}


def handle(params):
    action = params.getvalue("action", "")
    account_id = params.getvalue("account_id", "").strip()
    if not account_id or not config_manager.get_account(account_id):
        return _error(301, "Unknown account")
    try:
        if action == "albums":
            return _albums(params)
        if action == "scan":
            try:
                rules = free_icloud.clean_rules(json.loads(params.getvalue("rules", "") or "{}"))
            except ValueError:
                rules = None
            return _start(account_id, "scan", rules)
        if action == "delete":
            return _delete(account_id, params)
        if action == "list":
            return _list(account_id, params)
        if action == "auto":
            free_icloud.save_settings(account_id, free_icloud.load_settings(account_id)["rules"],
                                      params.getvalue("enabled", "") == "true")
        elif action == "stop":
            free_icloud.request_stop(account_id)
        elif action != "get":
            return _error(101, "Unknown action")
    except free_icloud.Refused as e:
        return _error(306, str(e))
    return _state(account_id)


def _state(account_id):
    data = dict(free_icloud.load_settings(account_id), **{"state": free_icloud.load_state(account_id)})
    for part in (data["state"], data["state"].get("auto")):
        if part and part.get("error"):
            part["error_key"], part["error_args"] = messages.classify(part["error"])
    data["scan_valid"] = free_icloud.scan_valid(account_id, data["rules"])
    return {"success": True, "data": data}


def _albums(params):
    from handlers.album import _get_authenticated_client
    client, error = _get_authenticated_client(params)
    if error:
        return error
    photos_svc = client.api.photos
    photos_svc.refresh_albums()
    albums = photos_svc.albums
    if photos_svc.legacy_album_keys is None:
        return _error(307, "The album list could not be read")
    return {"success": True, "data": {"albums": sorted(
        ([a.record_name, key] for key, a in albums.items() if a.album_type == "user"),
        key=lambda a: a[1].lower())}}


def _list(account_id, params):
    try:
        offset = max(0, int(params.getvalue("offset", "0")))
    except ValueError:
        offset = 0
    photos = free_icloud.load_list(account_id)
    return {"success": True, "data": {"total": len(photos), "photos": [
        {"name": p.name, "date": p.date, "size": p.size} for p in photos[offset:offset + 200]]}}


def _delete(account_id, params):
    # Exactly what the user saw and confirmed
    scan = free_icloud.load_state(account_id).get("scan") or {}
    if (not scan.get("count") or params.getvalue("scan", "") != str(scan["at"])
            or params.getvalue("count", "") != str(scan["count"])
            or not free_icloud.scan_valid(account_id, free_icloud.load_settings(account_id)["rules"])):
        return _error(306, "Please scan with these settings first")
    return _start(account_id, "delete")


def _start(account_id, what, rules=None):
    progress = SyncProgress.load(account_id)
    heal_stale_progress(progress)
    if progress.status in ("syncing", "starting"):
        return _error(303, "A sync is running — please stop it first.")
    if free_icloud.load_state(account_id)["status"] in ("scan", "delete"):
        return _state(account_id)
    if what == "scan":
        # New rules end the automatic run until the user has seen their effect
        old = free_icloud.load_settings(account_id)
        free_icloud.save_settings(account_id, rules, old["auto"] and old["rules"] == rules)
    free_icloud.mark_started(account_id, what)
    pkg_target = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    with open(os.path.join(config_manager.PKG_VAR, "logs", "sync.log"), "a") as log:
        subprocess.Popen([sys.executable, os.path.join(pkg_target, "bin", "free_runner.py"), account_id, what],
                         stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    return _state(account_id)

"""
Check Handler — check of the synced photo files on request.

Actions:
  start   — Launch check_runner in background
  status  — Progress of the running check or result of the last one
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import config_manager
import photo_check
from sync_engine import SyncProgress, heal_stale_progress


def handle(params):
    action = params.getvalue("action", "")
    account_id = params.getvalue("account_id", "").strip()
    if not account_id:
        return {"success": False, "error": {"code": 301, "message": "account_id required"}}
    if not config_manager.get_account(account_id):
        return {"success": False, "error": {"code": 302, "message": "Account not found"}}
    if action == "start":
        return _start(account_id)
    if action == "status":
        return {"success": True, "data": photo_check.load(account_id)}
    return {"success": False, "error": {"code": 101, "message": "Unknown action"}}


def _start(account_id):
    # A running sync adds and replaces files
    progress = SyncProgress.load(account_id)
    heal_stale_progress(progress)
    if progress.status in ("syncing", "starting"):
        return {"success": False, "error": {"code": 303, "message": "A sync is running — please stop it first."}}
    if photo_check.load(account_id).get("status") != "running":
        photo_check.mark_started(account_id)
        pkg_target = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
        runner = os.path.join(pkg_target, "bin", "check_runner.py")
        with open(os.path.join(config_manager.PKG_VAR, "logs", "sync.log"), "a") as log:
            subprocess.Popen([sys.executable, runner, account_id], stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, start_new_session=True)
    return {"success": True, "data": photo_check.load(account_id)}

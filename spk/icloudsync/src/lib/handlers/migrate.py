"""
Migrate Handler — take over accounts and settings from iCloud Photo Sync.

Actions:
  check — Whether an import is offered: iCloud Sync has no account yet and
          iCloud Photo Sync's data is readable with at least one account.
          Also reports whether iCloud Photo Sync is still running.
  run   — Copy accounts, photo settings, album selection, the sync
          database, Immich settings and global notification settings.

The Apple session cannot be taken over: its files are readable by
iCloud Photo Sync's user only, and our lifecycle scripts do not run as
root. Imported accounts therefore need one sign-in (with 2FA). Encrypted
secrets (Immich API key, SMTP password) stay readable because the key
derivation seed was kept from iCloud Photo Sync.
"""
import json
import os
import shutil
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import config_manager

OLD_VAR = "/var/packages/iCloudPhotoSync/var"
# Per account: what to copy (the session files are not readable anyway)
ACCOUNT_FILES = ("sync_config.json", "album_cache.json", "immich.json", "immich_state.json",
                 ".first_sync_done", ".paths_migrated", ".last_scheduled_run")
MARKER = ".imported_from_icloudphotosync"


def handle(params):
    action = params.getvalue("action", "")
    if action == "check":
        return {"success": True, "data": _check()}
    if action == "run":
        return _run()
    return {"success": False, "error": {"code": 101, "message": "Unknown action"}}


def _old_config():
    try:
        with open(os.path.join(OLD_VAR, "config.json"), "r") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg.get("accounts"), list) else None
    except (OSError, ValueError):
        return None


def _old_running():
    """iCloud Photo Sync's scheduler (or a sync of it) is alive."""
    try:
        with open(os.path.join(OLD_VAR, "scheduler.pid"), "r") as f:
            pid = int(f.read().strip())
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return b"iCloudPhotoSync" in f.read()
    except (OSError, ValueError):
        pass
    # A sync started from its UI runs without the scheduler
    try:
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    with open("/proc/%s/cmdline" % pid, "rb") as f:
                        cmd = f.read()
                except OSError:
                    continue
                if b"/iCloudPhotoSync/" in cmd and b"python" in cmd:
                    return True
    except OSError:
        pass
    return False


def _mine(acc, user):
    """An old account is offered to the DSM user saved with it; one without
    that information only to administrators."""
    import users
    who = acc.get("dsm_user") or ""
    return who == user if who else users.is_admin(user)


def _check():
    import users
    user = users.current()
    old = _old_config()
    taken = {a["id"] for a in config_manager.get_accounts()}
    accounts = [{"id": a.get("id"), "apple_id": a.get("apple_id")}
                for a in (old or {}).get("accounts", [])
                if a.get("id") and a.get("apple_id") and a["id"] not in taken and _mine(a, user)]
    available = bool(accounts) and not users.accounts_of(user)
    return {"available": available,
            "running": _old_running() if available else False,
            "accounts": accounts if available else []}


def _copy_db(src_dir, dst_dir):
    """sync_manifest.db incl. its WAL, folded into one file."""
    src = os.path.join(src_dir, "sync_manifest.db")
    if not os.path.isfile(src):
        return
    dst = os.path.join(dst_dir, "sync_manifest.db")
    shutil.copyfile(src, dst)
    if os.path.isfile(src + "-wal"):
        shutil.copyfile(src + "-wal", dst + "-wal")
    conn = sqlite3.connect(dst)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


def _run():
    import users
    user = users.current()
    info = _check()
    offered = {a["id"] for a in info["accounts"]}
    if not info["available"]:
        return {"success": False, "error": {"code": 402, "message": "Nothing to import"}}
    if _old_running():
        return {"success": False, "error": {"code": 409, "message":
            "iCloud Photo Sync is still running. Stop it in Package Center first."}}
    old = _old_config()
    imported = []
    for acc in old["accounts"]:
        aid, apple_id = acc.get("id"), acc.get("apple_id")
        if not aid or not apple_id or aid not in offered:
            continue
        try:
            config_manager._check_account_id(aid)
        except Exception:
            continue
        src = os.path.join(OLD_VAR, "accounts", aid)
        config_manager.add_account(apple_id, account_id=aid, owner=user)
        # The session stays behind: one sign-in is needed
        config_manager.update_account(aid, {
            "status": "re_auth_needed",
            "photo_count": acc.get("photo_count", 0),
            "added": acc.get("added"),
            "dsm_user": acc.get("dsm_user", ""),
        })
        dst = config_manager.get_account_dir(aid)
        for name in ACCOUNT_FILES:
            if os.path.isfile(os.path.join(src, name)):
                shutil.copyfile(os.path.join(src, name), os.path.join(dst, name))
        _copy_db(src, dst)
        # The app asks for the sign-in itself; no "session expired" mail
        # right after the import (throttle marker of that notification)
        with open(os.path.join(dst, ".notif_reauth"), "w") as f:
            f.write(str(int(time.time())))
        imported.append({"id": aid, "apple_id": apple_id})

    cfg = config_manager.load_config()
    # The old notification settings were the whole package's: they become
    # this user's. Log settings stay a matter for administrators.
    if old.get("notifications") and user not in (cfg.get("user_notifications") or {}):
        cfg.setdefault("user_notifications", {})[user] = old["notifications"]
    if users.is_admin(user):
        for key in ("log_level", "log_retention_days"):
            if key in old and key not in cfg:
                cfg[key] = old[key]
    config_manager.save_config(cfg)
    with open(os.path.join(config_manager.PKG_VAR, MARKER), "w") as f:
        f.write(str(int(time.time())))
    return {"success": True, "data": {"accounts": imported}}

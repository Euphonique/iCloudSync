import sys
import os
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
import config_manager


def _read_pkg_version():
    info_path = "/var/packages/iCloudSync/INFO"
    try:
        with open(info_path, "r") as f:
            for line in f:
                if line.startswith("version="):
                    return line.split("=", 1)[1].strip().strip('"')
    except (OSError, IOError):
        pass
    return "unknown"


_PKG_VERSION = _read_pkg_version()


def _pct(done, total):
    return min(100, int(done * 100 / total)) if total else 0


def _photos_state(account_id):
    """{state: syncing|error|warn|ok|idle, pct} from the photo progress file."""
    from sync_engine import SyncProgress, heal_stale_progress
    p = SyncProgress.load(account_id)
    heal_stale_progress(p)
    if p.status in ("syncing", "starting"):
        if p.immich:
            return {"state": "syncing", "pct": _pct(p.immich["bytes_done"], p.immich["bytes_total"])}
        done = p.synced_photos + p.skipped_photos + p.failed_photos
        return {"state": "syncing", "pct": _pct(done, p.total_photos)}
    if p.status == "error":
        return {"state": "error"}
    if p.failed_photos:
        return {"state": "warn"}
    return {"state": "ok" if p.finished_at else "idle"}


def _drive_state(account_id, settings):
    import drive_engine
    from drive_manifest import DriveManifest
    if not settings["target_dir"]:
        return {"state": "idle"}
    p = drive_engine.DriveProgress.load(account_id)
    drive_engine.heal_stale_progress(p)
    if p.status in ("syncing", "starting"):
        if p.phase == "upload":
            pct = _pct(p.uploaded, p.upload_total)
        elif p.phase == "download":
            pct = _pct(p.bytes_done, p.bytes_total) if p.bytes_total else _pct(p.files_done, p.files_total)
        else:
            pct = 0
        return {"state": "syncing", "pct": pct}
    if p.status == "error":
        return {"state": "error"}
    m = DriveManifest(account_id)
    try:
        if m.get("ransom_hold"):
            return {"state": "error"}
        held = (m.get("pending_deletes") or m.get("pending_local_deletes") or m.get("space_short")
                or m.get("pending_changes") or m.get("pending_local_changes"))
    finally:
        m.close()
    if p.failed or held:
        return {"state": "warn"}
    return {"state": "ok" if p.finished_at else "idle"}


def _services(accounts):
    """Per account and switched-on service: state and progress, for the
    navigation badges and the account page (polled every few seconds)."""
    out = {}
    for a in accounts:
        aid, svc = a["id"], {}
        try:
            if a.get("photos_enabled", True):
                svc["photos"] = _photos_state(aid)
            settings = config_manager.get_drive_settings(aid)
            if settings["enabled"]:
                svc["drive"] = _drive_state(aid, settings)
        except Exception:
            pass
        out[aid] = svc
    return out


def handle(params):
    action = params.getvalue("action", "get")

    if action == "get":
        import users
        accounts = users.accounts_of(users.current())
        services = _services(accounts)
        syncing = any(s.get("state") == "syncing" for v in services.values() for s in v.values())
        return {
            "success": True,
            "data": {
                "running": True,
                "sync_status": "syncing" if syncing else "idle",
                "accounts": len(accounts),
                "services": services,
                "next_sync": None,
                "version": _PKG_VERSION,
                "timestamp": int(time.time()),
            },
        }

    return {"success": False, "error": {"code": 101, "message": "Unknown action"}}

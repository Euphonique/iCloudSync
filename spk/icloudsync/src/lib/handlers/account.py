"""
Account Handler — manage configured Apple ID accounts.

Actions:
  list    — List all configured accounts
  remove  — Remove an account by account_id
  get     — Get details for a single account
  set_services — Switch the services of an account (photos=0|1, drive=0|1)
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import config_manager
import icloud_client


def handle(params):
    action = params.getvalue("action", "")

    if action == "list":
        return _list_accounts()
    if action == "remove":
        return _remove_account(params)
    if action == "set_services":
        return _set_services(params)
    if action == "get":
        return _get_account(params)

    return {"success": False, "error": {"code": 101, "message": "Unknown action"}}


def _list_accounts():
    import users
    user = users.current()
    # Only the requesting DSM user's own accounts
    accounts = users.accounts_of(user)
    safe_accounts = []
    for acc in accounts:
        safe_accounts.append({
            "id": acc.get("id"),
            "apple_id": acc.get("apple_id"),
            "status": acc.get("status", "unknown"),
            "photo_count": acc.get("photo_count", 0),
            "services": _services(acc),
        })
    return {"success": True, "data": {"accounts": safe_accounts, "is_admin": users.is_admin(user)}}


def _get_account(params):
    account_id = params.getvalue("account_id", "").strip()
    if not account_id:
        return {
            "success": False,
            "error": {"code": 203, "message": "account_id required"}
        }

    account = config_manager.get_account(account_id)
    if not account:
        return {
            "success": False,
            "error": {"code": 204, "message": "Account not found"}
        }

    return {
        "success": True,
        "data": {
            "id": account.get("id"),
            "apple_id": account.get("apple_id"),
            "status": account.get("status", "unknown"),
            "photo_count": account.get("photo_count", 0),
        }
    }


def _remove_account(params):
    account_id = params.getvalue("account_id", "").strip()
    if not account_id:
        return {
            "success": False,
            "error": {"code": 203, "message": "account_id required"}
        }

    account = config_manager.get_account(account_id)
    if not account:
        return {
            "success": False,
            "error": {"code": 204, "message": "Account not found"}
        }

    icloud_client.remove_client(account_id)
    config_manager.remove_account(account_id)

    return {
        "success": True,
        "data": {"message": "Account removed", "account_id": account_id}
    }


def _services(acc):
    """Which services of an account are on (photos default on, Drive off)."""
    return {"photos": acc.get("photos_enabled", True) is not False,
            "drive": bool(config_manager.get_drive_settings(acc["id"])["enabled"])}


def _set_services(params):
    account_id = params.getvalue("account_id", "").strip()
    account = config_manager.get_account(account_id) if account_id else None
    if not account:
        return {"success": False, "error": {"code": 204, "message": "Account not found"}}
    photos = params.getvalue("photos", "")
    drive = params.getvalue("drive", "")
    if photos in ("0", "1"):
        config_manager.update_account(account_id, {"photos_enabled": photos == "1"})
    if drive in ("0", "1"):
        settings = config_manager.get_drive_settings(account_id)
        settings["enabled"] = drive == "1"
        config_manager.save_drive_settings(account_id, settings)
    return {"success": True, "data": {"services": _services(config_manager.get_account(account_id))}}

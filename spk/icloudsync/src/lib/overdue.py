"""
Alert when a sync has not succeeded for too long.

Catches what a failed run does not: runs that never start, hang, or are stopped
every time. kind: "photo" or "drive". The age of .last_<kind>_success counts.
"""

import os
import time

import config_manager
import notifier

# A limit below the sync interval must not alert between two normal runs
GRACE = 6 * 3600


def _path(account_id, kind):
    return os.path.join(config_manager.get_account_dir(account_id), ".last_%s_success" % kind)


def _touch(path):
    with open(path, "w"):
        pass


def succeeded(account_id, kind):
    _touch(_path(account_id, kind))
    notifier.clear_marker(account_id, kind + "_stale")


def check(account_id, kind, interval):
    """interval: seconds between automatic syncs, 0 = none (off or by hand)."""
    path = _path(account_id, kind)
    account = config_manager.get_account(account_id) or {}
    owner = account.get("owner") or ""
    hours = notifier.stale_hours(owner, kind)
    # Only with email or webhook on: a desktop note alone is easily missed
    if interval <= 0 or hours <= 0 or not notifier.has_external(owner):
        # Off: forget the time, so switching on again starts from now
        if os.path.exists(path):
            os.remove(path)
        return
    try:
        age = time.time() - os.path.getmtime(path)
    except OSError:
        _touch(path)  # nothing known yet: count from now
        return
    if age < max(hours * 3600, interval + GRACE):
        return
    apple_id = account.get("apple_id", "")
    notifier.notify(account_id, kind + "_stale", kind + "_stale_title", kind + "_stale_msg",
                    args=[apple_id, int(age // 3600)], throttle_hours=24, apple_id=apple_id)

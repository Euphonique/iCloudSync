"""
Photo Outcome — what follows from how a photo sync ended.

Remembers per account how many runs in a row failed or were incomplete:

  retry_after   a failed run is repeated after 10 minutes, then after 20, 40 …
                instead of waiting for the whole interval
  record        tells the user when a run failed or photos stay missing.
                Without this it only showed in the app and the log.

An expired session has its own notification (scheduler).
"""
import json
import logging
import os

import config_manager
import notifier
import overdue

LOGGER = logging.getLogger("photo_outcome")

STATE_FILE = ".photo_outcome.json"
RETRY_FIRST = 600
# Apple or the network being away for a moment (nightly reconnect of the
# line) is no news: tell only when the retries failed too, after 30 minutes
TELL_TRANSIENT = 3
# Single downloads fail now and then and work in the next run
TELL_INCOMPLETE = 2


def _path(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), STATE_FILE)


def _load(account_id):
    try:
        with open(_path(account_id)) as f:
            state = json.load(f)
        return {k: max(0, int(state.get(k, 0))) for k in ("failed", "incomplete")}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"failed": 0, "incomplete": 0}


def retry_after(account_id, interval):
    """Seconds from the last run to the next one. interval: the one the user set."""
    failed = _load(account_id)["failed"]
    if not failed or interval <= 0:
        return interval
    # More than 20 doublings are beyond every interval
    return min(interval, RETRY_FIRST * 2 ** min(failed - 1, 20))


def record(account_id, progress):
    """Call once at the end of every run. Never raises."""
    try:
        _record(account_id, progress)
    except Exception:
        LOGGER.exception("Outcome of the photo sync not recorded")


def _record(account_id, progress):
    if progress.status not in ("error", "complete"):
        return  # stopped by the user: says nothing
    account = config_manager.get_account(account_id) or {}
    apple_id = account.get("apple_id", "")
    state = _load(account_id)

    if progress.status == "error":
        if account.get("status") == "re_auth_needed":
            state["failed"] = 0  # nothing runs before the new sign-in
        else:
            state["failed"] += 1
        config_manager.atomic_write_json(_path(account_id), state)
        if state["failed"] >= (TELL_TRANSIENT if progress.transient else 1):
            notifier.notify(account_id, "photo_failed", "photo_failed_title", "photo_failed_msg",
                            args=[apple_id, notifier.error_text(progress.error)],
                            throttle_hours=24, apple_id=apple_id)
        return

    # A list that could not be read is like an outage, although the rest of
    # the run went well: its photos are missing without being counted
    missing = progress.failed_photos
    state = {"failed": state["failed"] + 1 if progress.unread else 0,
             "incomplete": state["incomplete"] + 1 if missing else 0}
    config_manager.atomic_write_json(_path(account_id), state)
    if not progress.unread:
        overdue.succeeded(account_id, "photo")
        notifier.clear_marker(account_id, "photo_failed")
    elif state["failed"] >= TELL_TRANSIENT:
        notifier.notify(account_id, "photo_failed", "photo_failed_title", "photo_failed_msg",
                        args=[apple_id, notifier.error_text(progress.unread)],
                        throttle_hours=24, apple_id=apple_id)
    if not missing:
        notifier.clear_marker(account_id, "photo_incomplete")
    elif state["incomplete"] >= TELL_INCOMPLETE:
        notifier.notify(account_id, "photo_incomplete", "photo_incomplete_title", "photo_incomplete_msg",
                        args=[apple_id, missing], throttle_hours=24 * 7, apple_id=apple_id)

#!/usr/bin/env python3
"""
Scheduler daemon — long-running process that triggers periodic syncs.

Replaces the root-only /etc/crontab approach, which does not work for
community packages (postinst/start-stop-status do not run as root on DSM 7).

Runs as the package user (sc-icloudsync) under service-setup.
"""
import logging
import os
import signal
import sys
import threading
import time
import traceback


def _record_startup_failure(exc):
    # start-stop-status passes ICLOUD_STARTUP_ERR so a crash before the
    # regular log handlers are wired up still lands somewhere visible.
    # Fallback to a conventional path so this is useful even when invoked
    # outside the DSM lifecycle (manual debugging).
    path = os.environ.get("ICLOUD_STARTUP_ERR") or \
        "/var/packages/iCloudSync/var/logs/startup-error.log"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError:
        pass
    try:
        with open(path, "a") as f:
            f.write("==== %s scheduler.py import/startup failure ====\n" %
                    time.strftime("%Y-%m-%d %H:%M:%S"))
            f.write("python: %s\n" % sys.version.replace("\n", " "))
            f.write("platform: %s\n" % sys.platform)
            f.write("cwd: %s\n" % os.getcwd())
            f.write("sys.path: %s\n" % sys.path)
            traceback.print_exc(file=f)
            f.write("\n")
    except OSError:
        # We can't write the diagnostic; re-raise so DSM at least gets the
        # stderr via start-stop-status's redirect to scheduler.log.
        raise exc


PKG_TARGET = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LIB_DIR = os.path.join(PKG_TARGET, "lib")
VENDOR_DIR = os.path.join(LIB_DIR, "vendor")
sys.path.insert(0, LIB_DIR)
if os.path.isdir(VENDOR_DIR):
    sys.path.insert(0, VENDOR_DIR)

try:
    import config_manager
    import log_utils
    import notifier
    import photo_outcome
    import overdue
    import sync_engine
    import time_window
    import drive_engine
except Exception as _e:
    _record_startup_failure(_e)
    raise

# Warn this many days before Apple's trust in this device ends:
# after that a new sign-in is needed.
EXPIRY_WARN_DAYS = 7

# Dedicated scheduler.log for scheduling decisions, and sync.log for the
# actual sync runs (same file the manual sync_runner writes to). Without
# this split, in-process sync threads would dump into scheduler.log and the
# UI's "view sync log" would appear empty during scheduled runs.
logging.getLogger().addHandler(log_utils.file_handler("sync.log"))
logging.getLogger().setLevel(log_utils.configured_level())

_sched_handler = log_utils.file_handler("scheduler.log")
LOGGER = logging.getLogger("scheduler")
LOGGER.addHandler(_sched_handler)
LOGGER.propagate = False  # keep scheduler chatter out of sync.log

_stop_event = threading.Event()
_running_lock = threading.Lock()
_running = {}  # account_id -> Thread


def _stop(signum, frame):
    LOGGER.info("Received signal %s, stopping scheduler", signum)
    _stop_event.set()


def _interval_seconds(account_id):
    """Return the auto-sync interval in seconds, or 0 for manual-only."""
    cfg = config_manager.get_sync_config(account_id)
    hours = cfg.get("sync_interval_hours", 6)
    try:
        hours = int(hours)
    except (TypeError, ValueError):
        hours = 6
    if hours < 0:
        hours = 0
    return hours * 3600


def _last_run_path(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), ".last_scheduled_run")


def _first_sync_flag(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), ".first_sync_done")


def _first_sync_done(account_id):
    return os.path.isfile(_first_sync_flag(account_id))


def _due(account_id, interval):
    if interval <= 0:
        return False
    # Hard gate: until the user has kicked off the first sync manually, the
    # scheduler never auto-runs — even across DSM reboots. This gives them
    # time to finish configuring albums/folders before anything downloads.
    if not _first_sync_done(account_id):
        return False
    path = _last_run_path(account_id)
    interval = photo_outcome.retry_after(account_id, interval)
    try:
        last = os.path.getmtime(path)
    except OSError:
        # Flag is set but timestamp is missing (e.g. file wiped manually).
        # Treat as due so the scheduler resumes instead of stalling forever.
        last = 0
    now = time.time()
    config = config_manager.get_sync_config(account_id)
    return time_window.is_open(config, now) and time_window.next_run(config, last, interval, now) <= now


def _mark_ran(account_id):
    path = _last_run_path(account_id)
    try:
        with open(path, "w") as f:
            f.write(str(int(time.time())))
    except OSError:
        pass


def _check_auth_notifications(acc):
    """Notify about auth state on all channels. Throttled per kind."""
    account_id = acc["id"]
    apple_id = acc.get("apple_id", "")
    status = acc.get("status")

    if status == "re_auth_needed":
        notifier.notify(
            account_id, "reauth",
            "reauth_title", "reauth_msg",
            args=[apple_id],
            throttle_hours=24,
            apple_id=apple_id,
        )
        return

    if status != "authenticated":
        return

    # Known since the last sync. Without a date there is no warning: a guess
    # by the age of the sign-in also warned about healthy sessions.
    days_left = (acc.get("trust_expires") or 0) / 86400.0 - time.time() / 86400.0
    if 0 < days_left <= EXPIRY_WARN_DAYS:
        notifier.notify(
            account_id, "expiring",
            "expiring_title", "expiring_msg",
            args=[apple_id, max(int(days_left), 1)],
            throttle_hours=24 * 7,
            apple_id=apple_id,
        )


def _run_account(account_id):
    try:
        progress = sync_engine.run_sync(account_id)
    except Exception:
        LOGGER.exception("Sync crashed for account %s", account_id)
        progress = None
    finally:
        # Only mark ran if we actually ran. If another process held the
        # lock, run_sync returns status="skipped" — pushing out the next
        # due time would skip 6h for a sync that never happened.
        if progress is None or getattr(progress, "status", None) != "skipped":
            _mark_ran(account_id)
        with _running_lock:
            _running.pop(account_id, None)


def _stop_after_window(account_id):
    """Stop the scheduled sync of this account if its time window is over."""
    if not time_window.is_open(config_manager.get_sync_config(account_id), time.time()):
        if account_id not in _window_over:
            _window_over.add(account_id)
            LOGGER.info("Time window over, stopping the sync of account %s until the next one", account_id)
        sync_engine.stop_scheduled(account_id)


_window_over = set()  # accounts whose running sync was told to stop
_drive_running = {}    # account_id -> Thread
_drive_last_poll = {}  # account_id -> time of the last feed check


def _drive_check(account_id):
    """Ask the change feed; run a Drive sync only if something changed."""
    try:
        if drive_engine.poll(account_id):
            LOGGER.info("Drive changes for account %s — starting Drive sync", account_id)
            drive_engine.run_drive(account_id)
    except Exception:
        LOGGER.exception("Drive check failed for account %s", account_id)
    finally:
        with _running_lock:
            _drive_running.pop(account_id, None)


def _drive_interval(account_id):
    """Seconds between Drive checks, 0 while Drive does not run on its own."""
    settings = config_manager.get_drive_settings(account_id)
    if not settings["enabled"] or not drive_engine.first_run_done(account_id):
        return 0
    try:
        return max(1, int(settings.get("poll_minutes", 5))) * 60
    except (TypeError, ValueError):
        return 300


def _maybe_drive(account_id):
    settings = config_manager.get_drive_settings(account_id)
    # Like photos: nothing runs on its own before the first manual run
    if not settings["enabled"] or not drive_engine.first_run_done(account_id):
        return
    try:
        interval = max(1, int(settings.get("poll_minutes", 5))) * 60
    except (TypeError, ValueError):
        interval = 300
    if time.time() - _drive_last_poll.get(account_id, 0) < interval:
        return
    with _running_lock:
        if account_id in _drive_running:
            return
        _drive_last_poll[account_id] = time.time()
        # The Drive status page shows "next check" from this file's mtime
        try:
            with open(os.path.join(config_manager.get_account_dir(account_id), ".drive_last_poll"), "w") as f:
                f.write(str(int(time.time())))
        except OSError:
            pass
        t = threading.Thread(target=_drive_check, args=(account_id,),
                             name="drive-%s" % account_id, daemon=True)
        _drive_running[account_id] = t
        t.start()


_last_log_trim = 0


def _maybe_trim_logs():
    """Trim old log entries once per day based on configured retention."""
    global _last_log_trim
    now = time.time()
    if now - _last_log_trim < 86400:
        return
    _last_log_trim = now
    try:
        cfg = config_manager.load_config()
        days = cfg.get("log_retention_days", 7)
        if days > 0:
            from handlers import log as log_handler
            removed = log_handler._do_trim(days)
            if removed > 0:
                LOGGER.info("Log rotation: removed %d entries older than %d days", removed, days)
    except Exception:
        LOGGER.debug("Log trim failed", exc_info=True)


def _tick():
    _maybe_trim_logs()
    for acc in config_manager.get_accounts():
        try:
            _check_auth_notifications(acc)
        except Exception:
            LOGGER.exception("Notification check failed for %s", acc.get("id"))

        if acc.get("status") != "authenticated":
            continue
        account_id = acc["id"]
        try:
            _maybe_drive(account_id)
        except Exception:
            LOGGER.exception("Drive scheduling failed for %s", account_id)
        try:
            overdue.check(account_id, "drive", _drive_interval(account_id))
        except Exception:
            LOGGER.exception("Drive overdue check failed for %s", account_id)
        if acc.get("photos_enabled", True) is False:
            continue
        # Before the "already running" check: a hanging run must alert too
        try:
            if _first_sync_done(account_id):
                interval = _interval_seconds(account_id)
                if interval and time_window.limits(config_manager.get_sync_config(account_id)):
                    interval = max(interval, 24 * 3600)  # the next window can be a day away
                overdue.check(account_id, "photo", interval)
        except Exception:
            LOGGER.exception("Overdue check failed for %s", account_id)
        with _running_lock:
            running = account_id in _running
        if running:
            _stop_after_window(account_id)
            continue
        _window_over.discard(account_id)
        if not _due(account_id, _interval_seconds(account_id)):
            continue
        with _running_lock:
            if account_id in _running:
                continue
            t = threading.Thread(
                target=_run_account, args=(account_id,),
                name=f"sync-{account_id}", daemon=True,
            )
            _running[account_id] = t
            t.start()
        LOGGER.info("Dispatched sync for account %s", account_id)


def main():
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    LOGGER.info("Scheduler started (pid=%d)", os.getpid())

    # Wake every 60s so interval/config changes take effect quickly.
    # Event.wait returns immediately on _stop, so SIGTERM no longer eats
    # up to a second of stop latency (DSM gives the package only a few
    # seconds before SIGKILL during pkg stop).
    while not _stop_event.is_set():
        try:
            _tick()
        except Exception:
            LOGGER.exception("Tick failed")
        _stop_event.wait(timeout=60)

    # Request stop on all running account syncs so they terminate quickly
    # instead of being killed mid-write by SIGKILL.
    with _running_lock:
        running_ids = list(_running.keys())
        drive_ids = list(_drive_running.keys())
        threads = list(_running.values()) + list(_drive_running.values())
    for aid in running_ids:
        try:
            sync_engine.request_stop(aid)
        except Exception:
            LOGGER.exception("request_stop failed for %s", aid)
    for aid in drive_ids:
        try:
            drive_engine.request_stop(aid)
        except Exception:
            LOGGER.exception("Drive request_stop failed for %s", aid)
    for t in threads:
        t.join(timeout=3)

    LOGGER.info("Scheduler stopped")


if __name__ == "__main__":
    main()

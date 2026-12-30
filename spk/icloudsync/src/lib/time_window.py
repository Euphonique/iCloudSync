"""
Time Window — scheduled photo syncs only at certain hours, for example at night.

Setting "time_window" of an account: {"enabled", "from", "to"}, full hours in
the time zone of the NAS. "to" is the end: 22 to 6 lasts until 6:00. The same
hour twice means the whole day.

The first sync of a window starts when it opens, the next ones after the usual
interval. Counting the interval across windows would not work: a daily sync
that ended at 5:30 would start at 5:30 again and always have 30 minutes only.
A sync that is not finished at the end is stopped (scheduler) and goes on when
the next window opens.

A sync started by hand runs at any time and is not stopped.
"""
import datetime


def _hours(config):
    """(from, to), or None without a window."""
    window = config.get("time_window")
    if not isinstance(window, dict) or not window.get("enabled"):
        return None
    try:
        start, end = int(window.get("from", 22)), int(window.get("to", 6))
    except (TypeError, ValueError):
        return None
    if start == end or not (0 <= start <= 23 and 0 <= end <= 23):
        return None
    return start, end


def _opened(start, now):
    """When the hour `start` was last reached, at `now` at the latest."""
    day = datetime.datetime.fromtimestamp(now).replace(hour=start, minute=0, second=0, microsecond=0)
    if day.timestamp() > now:
        day -= datetime.timedelta(days=1)
    return day.timestamp()


def _opens(start, now):
    """When the hour `start` is reached next, after `now`."""
    day = datetime.datetime.fromtimestamp(now).replace(hour=start, minute=0, second=0, microsecond=0)
    if day.timestamp() <= now:
        day += datetime.timedelta(days=1)
    return day.timestamp()


def limits(config):
    """True if scheduled syncs only run in a window."""
    return _hours(config) is not None


def is_open(config, now):
    """May a scheduled sync run at this time? Always without a window."""
    hours = _hours(config)
    if not hours:
        return True
    start, end = hours
    hour = datetime.datetime.fromtimestamp(now).hour
    return start <= hour < end if start < end else hour >= start or hour < end


def next_run(config, last, wait, now):
    """When the next scheduled sync starts; in the past if it is due.
    last: end of the last run, wait: seconds from there to the next one."""
    due = last + wait
    hours = _hours(config)
    if not hours:
        return due
    if is_open(config, now):
        opened = _opened(hours[0], now)
        if last < opened:
            return opened
        if due <= now or due < _opens(hours[1], now):
            return due
    return _opens(hours[0], now)

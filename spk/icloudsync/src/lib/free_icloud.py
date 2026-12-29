"""
Free iCloud — moves photos that are safely on the NAS to iCloud's trash.

Off by default. By hand it is two steps: scan() lists what the rules allow and
changes nothing, delete() then deletes exactly those photos. With the option
"auto" the same happens at the end of every complete photo sync.

A deleted photo disappears from all devices of the account. Apple keeps it in
"Recently Deleted" for about 30 days. The files on the NAS are never touched.

A photo is only deleted if all of this is true, checked again with a fresh
answer from Apple right before:

- it is in the personal library. The Shared Library belongs to several people
  and is never touched
- it was both taken and added before the limit
- it is not a favorite and not in an album to keep, if the user wants that
- everything Apple has of it was saved: original, video of a Live Photo, second
  file of a RAW+JPEG pair, edited version. Every file is read completely and
  compared with Apple's checksum

A photo deleted here once is never deleted again: if it is back, the user has
restored it.

In every doubtful case the photo stays in iCloud. Apple refuses the deletion if
the photo was changed after it was looked up (recordChangeTag).
"""
import collections
import contextlib
import datetime
import fcntl
import json
import logging
import os
import time

import album_relations
import config_manager
import file_hash
import sync_manifest

LOGGER = logging.getLogger("free_icloud")

SETTINGS_FILE = "free_icloud.json"
STATE_FILE = "free_icloud_state.json"
LIST_FILE = "free_icloud_list.json"      # what the last scan found
JOURNAL_FILE = "free_icloud_deleted.jsonl"  # see _Journal
LOCK_FILE = ".free_icloud.lock"
STOP_FILE = ".stop_free_icloud"

# Instead of an album name while this runs; iCloudSync.js shows a text for it
PROGRESS = "@free_icloud"

DAYS = (30, 60, 90, 365, 730, 1095)
PAGE = 400            # photos per request while listing
CHUNK = 50            # photos per deletion
RETRIES = 3           # if Apple asks to try again later
MAX_REFUSED = 20      # photos in a row that Apple does not delete
MAX_SECONDS = 1800    # per automatic run, the next one goes on
SCAN_VALID = 86400    # seconds until a scan is too old to act on
MAX_CLOCK_ERROR = 86400
START_GRACE = 15      # seconds a new process may take until it holds the lock

FAILED = "Freeing iCloud storage failed: %s"


class Refused(Exception):
    """Nothing may be deleted. The text is for the user, see messages.py."""


class Stopped(Exception):
    """The user stopped it, or the time is up."""


# --- settings and state -------------------------------------------------------

def _path(account_id, name):
    return os.path.join(config_manager.get_account_dir(account_id), name)


def _read(account_id, name):
    try:
        with open(_path(account_id, name)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def clean_rules(raw):
    """The rules of a request or a file, None if they make no sense.

    days: keep photos of the last days, or before: a date (then days is 0).
    albums: {record of the album: title} to keep.
    """
    raw = raw if isinstance(raw, dict) else {}
    albums = raw.get("albums") or {}
    if not isinstance(albums, dict):
        return None
    rules = {"days": 0, "before": "", "favorites": raw.get("favorites", True) is not False,
             "albums": {str(k): str(v) for k, v in albums.items()}}
    if raw.get("before"):
        try:
            day = datetime.date.fromisoformat(str(raw["before"]))
        except ValueError:
            return None
        if not datetime.date(1970, 1, 2) <= day <= datetime.date.today():
            return None
        rules["before"] = day.isoformat()
    elif raw.get("days") in DAYS:
        rules["days"] = raw["days"]
    else:
        return None
    return rules


def load_settings(account_id):
    saved = _read(account_id, SETTINGS_FILE)
    rules = clean_rules(saved.get("rules"))
    # Broken settings must never delete anything by themselves
    return {"auto": saved.get("auto") is True and bool(rules and rules["days"]),
            "rules": rules or clean_rules({"days": 365})}


def save_settings(account_id, rules, auto):
    """Raises Refused. Automatic deletion is only possible with rules whose
    effect the user has seen: a recent scan with exactly these."""
    rules = clean_rules(rules)
    if not rules:
        raise Refused("Invalid date or period")
    if auto:
        if not rules["days"]:
            raise Refused("Deleting after every sync needs a period, not a date")
        old = load_settings(account_id)
        if not (old["auto"] and old["rules"] == rules) and not scan_valid(account_id, rules):
            raise Refused("Please scan with these settings first")
    config_manager.atomic_write_json(_path(account_id, SETTINGS_FILE), {"auto": bool(auto), "rules": rules})


def scan_valid(account_id, rules):
    scan = load_state(account_id).get("scan") or {}
    return scan.get("rules") == rules and 0 <= time.time() - scan.get("at", 0) < SCAN_VALID


@contextlib.contextmanager
def _lock(account_id):
    """Held while a scan or deletion runs, so a crashed one is noticed."""
    with open(_path(account_id, LOCK_FILE), "w") as f:
        for _attempt in range(20):
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                time.sleep(0.1)  # a status request looks at the lock for a moment
        else:
            raise Refused("Already running")
        yield


def _running(account_id):
    try:
        with open(_path(account_id, LOCK_FILE)) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def load_state(account_id):
    """status: idle, scan, delete (running) or error; scan: the last scan;
    last: the last deletion by hand; auto: the last one after a sync."""
    state = dict({"status": "idle"}, **_read(account_id, STATE_FILE))
    if (state["status"] in ("scan", "delete") and time.time() - state.get("started_at", 0) > START_GRACE
            and not _running(account_id)):
        state["status"], state["error"] = "error", "The process ended unexpectedly"
    return state


def _update(account_id, **changes):
    state = _read(account_id, STATE_FILE)
    state.update(changes)
    config_manager.atomic_write_json(_path(account_id, STATE_FILE), state)


def mark_started(account_id, what):
    with contextlib.suppress(FileNotFoundError):
        os.remove(_path(account_id, STOP_FILE))
    _update(account_id, status=what, started_at=int(time.time()), checked=0, total=0, error="")


def request_stop(account_id):
    with open(_path(account_id, STOP_FILE), "w"):
        pass


def load_list(account_id):
    """The photos the last scan found, see Candidate."""
    return [Candidate(*c) for c in _read(account_id, LIST_FILE).get("photos", [])]


class _Journal:
    """Every photo Apple is asked to delete, one JSON object per line: first
    with "state": "asked" and its files, then with the outcome "deleted",
    "refused" or "unknown". Written before the request, so that no deletion can
    be missing here. The file is only ever added to."""

    def __init__(self, account_id):
        self._file = open(_path(account_id, JOURNAL_FILE), "a", encoding="utf-8")

    def write(self, lines):
        for line in lines:
            self._file.write(json.dumps(dict(line, at=int(time.time())), ensure_ascii=False) + "\n")
        self._file.flush()
        os.fsync(self._file.fileno())

    def close(self):
        self._file.close()


def deleted_before(account_id):
    """Assets deleted here in the past, also those with an unknown outcome."""
    states = {}
    try:
        with open(_path(account_id, JOURNAL_FILE), encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                    states[entry["asset"]] = entry["state"]
                except (ValueError, KeyError, TypeError):
                    continue  # cut off by a power failure
    except FileNotFoundError:
        pass
    return {asset for asset, state in states.items() if state != "refused"}


# --- which photos -------------------------------------------------------------

# date: ms, taken; files: [[Apple's checksum, size], ...] that must be on the NAS
Candidate = collections.namedtuple("Candidate", "asset master name date size files")


def _limit(rules, now):
    """Photos from this time (ms) on are kept."""
    if rules["before"]:
        return time.mktime(datetime.date.fromisoformat(rules["before"]).timetuple()) * 1000
    return (now - rules["days"] * 86400) * 1000


def _reason(photo, rules, limit, keep, before):
    """Why the photo stays in iCloud, judging by Apple's records, or None.

    keep: assets in the albums to keep. before: see deleted_before.
    """
    asset = photo._asset or {}
    fields = {k: (v or {}).get("value") for k, v in asset.get("fields", {}).items()}
    zone = (asset.get("zoneID") or {}).get("zoneName", "")
    if fields.get("isSparsePrivateRecord") or zone.startswith("SharedSync-"):
        return "shared"
    if not asset.get("recordName") or not photo.id or any(
            fields.get(k) for k in ("isDeleted", "isExpunged", "isHidden")):
        return "gone"
    if asset["recordName"] in before:
        return "restored"
    if not photo.created or photo.created < 0:
        return "no_date"
    if max(photo.created, photo.added or 0) >= limit:
        return "recent"
    if rules["favorites"] and photo.is_favorite:
        return "favorite"
    if asset["recordName"] in keep:
        return "album"
    # The library only lists one photo of a burst, the others were not saved
    if fields.get("burstId"):
        return "special"
    return None


def _files(photo):
    """[[checksum, size]] of everything Apple has of the photo. None if there
    is something the sync cannot save."""
    from pyicloud_ipd.services.photos import EditedAsset, LiveVideoAsset, PairAsset
    master = photo._master.get("fields", {})
    asset = photo._asset.get("fields", {})
    parts = [photo]
    live = "resOriginalVidComplRes" in master
    if live:
        parts.append(LiveVideoAsset(photo._master, photo._asset))
    if "resOriginalAltRes" in master:
        parts.append(PairAsset(photo._master, photo._asset))
    if "resJPEGFullRes" in asset or "resVidFullRes" in asset:
        if live and "resVidFullRes" in asset:
            return None  # the edited video of a Live Photo
        parts.append(EditedAsset(photo._master, photo._asset))
    elif (asset.get("adjustmentType") or {}).get("value"):
        return None  # edited, but Apple has no finished version
    if not all(p.checksum and p.size for p in parts):
        return None
    return [[p.checksum, p.size] for p in parts]


class _Saved:
    """Finds the files of a photo on the NAS."""

    def __init__(self, account_id, target_dir):
        self.root = target_dir
        self._paths = sync_manifest.paths_by_checksum(account_id)

    def there(self, files):
        """Quick look: is there a file of the right size for each?"""
        return all(any(self._size(p) == size for p in self._paths.get(checksum, ()))
                   for checksum, size in files)

    @staticmethod
    def _size(path):
        try:
            return os.lstat(path).st_size
        except OSError:
            return -1

    def verified(self, files):
        """The paths, after reading every file completely; None if one is
        missing or differs from the original in iCloud."""
        found = []
        for checksum, size in files:
            path = next((p for p in self._paths.get(checksum, ())
                         if file_hash.same_content(self.root, p, checksum, size)), None)
            if not path:
                return None
            found.append(path)
        return found


class Collector:
    """Notes the photos the rules allow to delete while the library is listed.
    Albums and files are looked at later, see delete()."""

    def __init__(self, account_id, rules):
        self.rules = rules
        self._before = deleted_before(account_id)
        self.photos = []
        self.kept = collections.Counter()
        self.seen = set()
        self._limit = _limit(rules, time.time())

    def add(self, photo, keep=frozenset()):
        name = (photo._asset or {}).get("recordName")
        if name in self.seen:
            return
        self.seen.add(name)
        reason = _reason(photo, self.rules, self._limit, keep, self._before)
        files = None if reason else _files(photo)
        if not reason and not files:
            reason = "special"
        if reason:
            self.kept[reason] += 1
        else:
            self.photos.append(Candidate(name, photo.id, photo.filename, photo.created,
                                         sum(size for _checksum, size in files), files))


def _check_possible(account_id, photos_svc):
    """Raises Refused if nothing may be deleted at all."""
    if config_manager.get_sync_config(account_id).get("conflict") == "overwrite":
        # After a reset of the database, a new photo could replace the only copy
        raise Refused("Not possible while files with the same name are overwritten")
    # With a wrong clock, new photos would look old
    if abs(photos_svc.server_time() - time.time()) > MAX_CLOCK_ERROR:
        raise Refused("The clock of the NAS is wrong")


def _keep(account_id, photos_svc, rules, stopped):
    """Assets in the albums to keep. Raises if they are not known for sure."""
    if not rules["albums"]:
        return frozenset()
    there = {a.record_name for a in photos_svc.albums.values() if a.record_name}
    if photos_svc.legacy_album_keys is None:
        raise Refused("The album list could not be read")
    gone = [title for record, title in rules["albums"].items() if record not in there]
    if gone:
        raise Refused("Albums to keep not found in iCloud: %s" % ", ".join(gone))
    try:
        return album_relations.members(account_id, photos_svc, rules["albums"], stopped)
    except album_relations.Stopped:
        raise Stopped()


def _list_library(photos_svc, collector, keep, stopped, on_page=lambda done, total: None):
    album = photos_svc.full_library
    total, offset = album.photo_count or 0, 0
    while True:
        if stopped():
            raise Stopped()
        page = album.photos(limit=PAGE, offset=offset, direction="ASCENDING")
        before = len(collector.seen)
        for photo in page:
            collector.add(photo, keep)
        if len(collector.seen) == before:
            return
        offset += len(page)
        on_page(offset, total)


def scan(account_id, photos_svc, target_dir, rules, stopped):
    """What delete() would delete. Only reads. Returns the summary."""
    _check_possible(account_id, photos_svc)
    keep = _keep(account_id, photos_svc, rules, stopped)
    collector, saved = Collector(account_id, rules), _Saved(account_id, target_dir)
    _list_library(photos_svc, collector, keep, stopped,
                  lambda done, total: _update(account_id, checked=done, total=max(done, total)))
    photos = [c for c in collector.photos if saved.there(c.files)]
    collector.kept["not_saved"] += len(collector.photos) - len(photos)
    now = int(time.time())
    config_manager.atomic_write_json(_path(account_id, LIST_FILE), {"at": now, "photos": photos})
    summary = {"at": now, "rules": rules, "count": len(photos), "size": sum(c.size for c in photos),
               "library": len(collector.seen), "kept": dict(+collector.kept)}
    LOGGER.info("Free iCloud storage: %d of %d photos could be deleted, kept: %s",
                len(photos), len(collector.seen), summary["kept"])
    return summary


# --- deleting -----------------------------------------------------------------

def _outcome(photos_svc, names):
    """{asset: None if it is in the trash now, else an error}, by looking."""
    records = photos_svc.lookup_main_library(sorted(names))
    return {name: None if name not in records
            or (records[name].get("fields", {}).get("isDeleted") or {}).get("value") else "not deleted"
            for name in names}


def _delete_chunk(photos_svc, journal, photos):
    """Ask Apple to delete these. photos: {asset: (PhotoAsset, paths, size)}.
    Returns ({asset: None or an error}, exception or None)."""
    journal.write({"asset": name, "name": photo.filename, "taken": photo.created, "files": paths, "state": "asked"}
                  for name, (photo, paths, _size) in photos.items())
    todo = {name: photo._asset["recordChangeTag"] for name, (photo, _paths, _size) in photos.items()}
    result, problem = dict.fromkeys(photos, photos_svc.NO_ANSWER), None
    try:
        for attempt in range(RETRIES + 1):
            result.update(photos_svc.delete_assets(todo))
            todo = {name: tag for name, tag in todo.items() if result.get(name) == "TRY_AGAIN_LATER"}
            if not todo or attempt == RETRIES:
                break
            time.sleep(5 * (attempt + 1))
    except Exception as e:  # the connection may have ended after Apple did it
        problem = e
        result.update(dict.fromkeys(todo, photos_svc.NO_ANSWER))
    unclear = [name for name, error in result.items() if error == photos_svc.NO_ANSWER]
    if unclear:
        try:
            result.update(_outcome(photos_svc, unclear))
        except Exception as e:
            problem = problem or e
    journal.write({"asset": name, "state": "deleted" if error is None else
                   "unknown" if error == photos_svc.NO_ANSWER else "refused", "error": error}
                  for name, error in result.items())
    return result, problem


def delete(account_id, photos_svc, target_dir, rules, candidates, stopped, on_chunk=lambda result: None):
    """Move these photos to iCloud's trash, as far as the rules still allow it.

    Returns {"deleted", "size", "failed", "kept": {reason: number}, "stopped"}.
    What was deleted before an error is in on_chunk's result.
    """
    from pyicloud_ipd.services.photos import PhotoAsset
    result = {"deleted": 0, "size": 0, "failed": 0, "kept": {}, "checked": 0, "stopped": False}
    kept = collections.Counter()

    def report():
        result["kept"] = dict(+kept)
        on_chunk(result)

    if not candidates:
        return result
    _check_possible(account_id, photos_svc)
    try:
        keep, saved = _keep(account_id, photos_svc, rules, stopped), _Saved(account_id, target_dir)
        limit, before = _limit(rules, time.time()), deleted_before(account_id)
        todo = []
        for c in candidates:
            reason = "album" if c.asset in keep else None if saved.there(c.files) else "not_saved"
            if reason:
                kept[reason] += 1
            else:
                todo.append(c)
        refused = 0
        # Opened first: without a journal nothing is deleted
        with contextlib.closing(_Journal(account_id)) as journal:
            for i in range(0, len(todo), CHUNK):
                chunk = todo[i:i + CHUNK]
                records = photos_svc.lookup_main_library([n for c in chunk for n in (c.asset, c.master)])
                ready = {}
                for c in chunk:
                    if stopped():
                        raise Stopped()
                    if c.asset not in records or c.master not in records:
                        kept["gone"] += 1
                        continue
                    photo = PhotoAsset(records[c.master], records[c.asset])
                    ref = (records[c.asset].get("fields", {}).get("masterRef") or {}).get("value") or {}
                    reason = _reason(photo, rules, limit, keep, before)
                    files = None if reason else _files(photo)
                    if not reason and (not files or ref.get("recordName") != c.master
                                       or not records[c.asset].get("recordChangeTag")):
                        reason = "special"
                    paths = None if reason else saved.verified(files)
                    if not reason and not paths:
                        reason = "not_saved"
                        LOGGER.warning("%s stays in iCloud: its files on the NAS are missing or differ", c.name)
                    if reason:
                        kept[reason] += 1
                    else:
                        ready[c.asset] = (photo, paths, sum(size for _checksum, size in files))
                answers, problem = _delete_chunk(photos_svc, journal, ready) if ready else ({}, None)
                for name, (photo, paths, size) in ready.items():
                    error = answers[name]
                    if error:
                        result["failed"] += 1
                        refused += 1
                        LOGGER.warning("%s could not be deleted in iCloud: %s", photo.filename, error)
                        continue
                    refused = 0
                    result["deleted"] += 1
                    result["size"] += size
                    LOGGER.info("Moved to iCloud's trash: %s (on the NAS: %s)", photo.filename, paths[0])
                result["checked"] = len(candidates) - len(todo) + i + len(chunk)
                report()
                if problem:
                    raise problem
                if refused >= MAX_REFUSED:
                    raise Refused("Apple does not delete the photos: %s" % error)
    except Stopped:
        result["stopped"] = True
    report()
    LOGGER.info("Free iCloud storage: %d photo(s) deleted in iCloud, %d failed, kept: %s",
                result["deleted"], result["failed"], result["kept"])
    return result


def after_sync(account_id, photos_svc, target_dir, collector, stopped):
    """The automatic run. Returns a warning for the user or None."""
    end = time.monotonic() + MAX_SECONDS
    outcome = {}

    def halt():
        return stopped() or time.monotonic() > end

    try:
        # Switched off or changed since the sync began?
        settings = load_settings(account_id)
        if not settings["auto"] or settings["rules"] != collector.rules:
            return None
        if not collector.seen:  # "All Photos" is not synced, only albums
            _list_library(photos_svc, collector, frozenset(), halt)
        outcome.update(delete(account_id, photos_svc, target_dir, collector.rules,
                              collector.photos, halt, outcome.update))
        warning = None
    except Stopped:
        return None
    except Exception as e:
        LOGGER.warning("iCloud storage could not be freed", exc_info=not isinstance(e, Refused))
        warning = FAILED % e
        outcome["error"] = str(e)
    _update(account_id, auto=dict(outcome, at=int(time.time())))
    return warning


# --- by hand ------------------------------------------------------------------

def run(account_id, what):
    """In a process of its own, see free_runner.py. what: scan or delete."""
    from sync_engine import _account_lock, _resolve_target_dir
    import icloud_client

    def stopped():
        return os.path.exists(_path(account_id, STOP_FILE))

    try:
        # The sync's lock: neither may change what the other one looks at
        with _lock(account_id), _account_lock(account_id) as free:
            if not free:
                raise Refused("A sync is running — please stop it first.")
            account = config_manager.get_account(account_id)
            settings = load_settings(account_id)
            rules = settings["rules"]
            if what == "delete" and not scan_valid(account_id, rules):
                raise Refused("Please scan with these settings first")
            target = _resolve_target_dir(config_manager.get_sync_config(account_id)["target_dir"], account_id)
            if not os.path.isdir(target):
                raise Refused("The target folder is not available")
            client = icloud_client.get_client(account_id, account["apple_id"])
            if not client.restore_session():
                raise Refused("Could not reach Apple's iCloud servers." if client.transient_error
                              else "Not authenticated -- re-login required")
            photos_svc = client.api.photos
            photos_svc.refresh_primary_zone()
            photos_svc.refresh_albums()
            if what == "scan":
                _update(account_id, scan=scan(account_id, photos_svc, target, rules, stopped), last=None)
            else:
                candidates = load_list(account_id)
                _update(account_id, total=len(candidates))
                # One scan, one deletion
                _update(account_id, scan=None)
                last = {}

                def on_chunk(result):
                    last.update(result, at=int(time.time()))
                    _update(account_id, checked=result["checked"], last=last)

                delete(account_id, photos_svc, target, rules, candidates, stopped, on_chunk)
        _update(account_id, status="idle")
    except Stopped:
        _update(account_id, status="idle")
    except Exception as e:
        LOGGER.warning("iCloud storage could not be freed: %s", e, exc_info=not isinstance(e, Refused))
        _update(account_id, status="error", error=str(e))
    finally:
        with contextlib.suppress(OSError):
            os.remove(_path(account_id, STOP_FILE))

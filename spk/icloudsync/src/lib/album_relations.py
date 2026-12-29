"""
Album Relations — photos of the Shared Library in personal albums.

A personal album can contain photos of the Shared Library. Which ones is only
stored in the main library ("CPLContainerRelation" records), while the photos
are in the zone of the Shared Library. Apple's album query and count do not
look there and silently leave these photos out.

The relations cannot be queried by album, but Apple hands out all changes of a
zone since a sync token. So they are read once completely, which can take an
hour for a big library (about 185 records per request, whatever
limit is asked for), and only the changes after that. They are kept in a file per account.
"""
import json
import logging
import os
import time

import config_manager

LOGGER = logging.getLogger("album_relations")

# shown while the relations are read for the first time
READING = "Reading which photos are in which album. This can take an hour the first time"
STATE_FILE = "album_relations.json"
VERSION = 1
SAVE_EVERY = 60  # seconds; an interrupted first reading goes on from there
RETRIES = 3
CHECK_AGAIN = 7 * 86400  # look up all photos of an album again after that time
_SEPARATOR = "-IN-"  # recordName of a relation: <asset>-IN-<album>


class Stopped(Exception):
    """The sync was stopped while the relations were read."""


def _path(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), STATE_FILE)


def _load(account_id):
    try:
        with open(_path(account_id)) as f:
            state = json.load(f)
        if state["version"] == VERSION and isinstance(state["albums"], dict) and isinstance(state["shared"], dict):
            return state
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}


def _new(zone):
    # albums: album record -> asset records; shared: album record ->
    # {"found": [asset, master] of those in the Shared Library, "other": assets
    # that are not, "primary": Apple's count then, "checked": time}, see _find
    return {"version": VERSION, "zone": zone, "token": None, "complete": False, "albums": {}, "shared": {}}


def _save(account_id, state):
    config_manager.atomic_write_json(_path(account_id), state)


def _read_changes(account_id, photos_svc, state, stopped, on_first):
    """Bring state["albums"] up to date."""
    albums = {k: set(v) for k, v in state["albums"].items()}
    first, pages, saved = not state["complete"], 0, time.monotonic()

    def store():
        state["albums"] = {k: sorted(v) for k, v in albums.items() if v}
        _save(account_id, state)

    def page():
        for attempt in range(RETRIES + 1):
            try:
                return photos_svc.album_relation_changes(state["token"])
            except photos_svc.TokenExpired:
                raise
            except Exception as e:
                if attempt == RETRIES or stopped():
                    raise
                LOGGER.info("Reading the album relations failed, trying again: %s", e)
                time.sleep(3 * (attempt + 1))

    if first:
        LOGGER.info("Reading which photos are in which album, this can take long the first time")
        on_first()
    more = True
    try:
        while more:
            if stopped():
                raise Stopped()
            records, token, more = page()
            if more and token == state["token"]:
                raise RuntimeError("Apple does not go on in the list of changes")
            for name, active in records:
                asset, sep, album = name.partition(_SEPARATOR)
                if not sep:
                    continue  # a deleted record of another kind
                if active:
                    albums.setdefault(album, set()).add(asset)
                else:
                    albums.get(album, set()).discard(asset)
            state["token"] = token
            pages += 1
            if more and time.monotonic() - saved > SAVE_EVERY:
                store()
                saved = time.monotonic()
        state["complete"] = True
    finally:
        store()  # also what was read before an error
    LOGGER.info("Album relations: %d page(s) read, %d relation(s) in %d album(s)",
                pages, sum(map(len, albums.values())), len(state["albums"]))


def _refresh(account_id, photos_svc, stopped, on_first):
    zone = photos_svc.ZONE_ID["zoneName"]
    state = _load(account_id)
    if state.get("zone") != zone:
        state = _new(zone)
    known = state["token"]
    try:
        _read_changes(account_id, photos_svc, state, stopped, on_first)
    except photos_svc.TokenExpired:
        if not known:
            raise
        LOGGER.info("Apple does not accept the sync token any more, reading all album relations again")
        state = dict(_new(zone), shared=state["shared"])
        _read_changes(account_id, photos_svc, state, stopped, on_first)
    return state


def _find(photos_svc, album, members, known, stopped):
    """Which of these assets are in the Shared Library.

    Looking up a big album takes minutes, so the answers are
    kept: `known` is that of the last run. Photos that were deleted since are
    noticed when they are fetched, see forget_gone.

    Apple's count is no reason to skip this: it still includes photos that
    were moved to the Shared Library.
    """
    def on_page():
        if stopped():
            raise Stopped()

    if not members:
        return {}
    primary = album.primary_count
    found, other = [], set()
    if known and 0 <= time.time() - known["checked"] < CHECK_AGAIN:
        found = [p for p in known["found"] if p[0] in members]
        if known["primary"] == primary:  # else some were moved between the libraries
            other = members.intersection(known["other"])
    else:
        known = {"checked": int(time.time())}
    new = sorted(members - other - {p[0] for p in found})
    found = found + [list(p) for p in photos_svc.find_shared_library_assets(new, on_page)]
    return {"found": found, "other": sorted(members - {p[0] for p in found}),
            "primary": primary, "checked": known["checked"]}


def _pairs(state, album):
    return [tuple(p) for p in state.get("shared", {}).get(album.record_name, {}).get("found", [])]


def forget_gone(account_id, album):
    """After the album was synced: do not count photos any more that turned out
    to be deleted. Returns their number."""
    gone = getattr(album, "shared_gone", None)
    if not gone:
        return 0
    state = _load(account_id)
    entry = state.get("shared", {}).get(album.record_name)
    if entry:
        entry["found"] = [p for p in entry["found"] if p[0] not in gone]
        entry["other"] = sorted(gone.union(entry["other"]))
        _save(account_id, state)
    return len(gone)


def prepare(account_id, photos_svc, albums, stopped=lambda: False, on_first=lambda: None):
    """Give each of these personal albums its photos of the Shared Library.

    albums: the PhotoAlbum objects to sync. on_first: called before the long
    first reading. Returns the records of the albums
    for which this failed; the rest of their photos can still be synced.
    """
    albums = [a for a in albums if a.album_type == "user" and a.record_name]
    if not albums or not photos_svc.has_shared_library:
        return []
    try:
        state = _refresh(account_id, photos_svc, stopped, on_first)
    except Stopped:
        return []
    except Exception:
        LOGGER.warning("Album relations could not be read", exc_info=True)
        for album in albums:
            apply_known(account_id, album)
        return [a.record_name for a in albums]
    failed = []
    for album in albums:
        if stopped():
            break
        try:
            entry = _find(photos_svc, album, set(state["albums"].get(album.record_name, [])),
                          state["shared"].get(album.record_name), stopped)
        except Stopped:
            break
        except Exception:
            LOGGER.warning("Album %r: photos of the Shared Library could not be read", album.name, exc_info=True)
            failed.append(album.record_name)
            continue
        state["shared"][album.record_name] = entry
        album.shared_assets = _pairs(state, album)
        if album.shared_assets:
            LOGGER.info("Album %r: %d photo(s) of the Shared Library", album.name, len(album.shared_assets))
    _save(account_id, state)
    return failed


def members(account_id, photos_svc, records, stopped=lambda: False):
    """Assets in any of these albums (record names), read from Apple up to now.
    Can also contain deleted photos. Raises if they could not be read."""
    state = _refresh(account_id, photos_svc, stopped, lambda: None)
    return {asset for record in records for asset in state["albums"].get(record, ())}


def apply_known(account_id, album):
    """For the Albums tab: what the last sync found, without reading anything."""
    if album is not None and album.album_type == "user" and not album.zone_id:
        album.shared_assets = _pairs(_load(account_id), album)

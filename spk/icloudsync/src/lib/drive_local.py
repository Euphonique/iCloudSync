"""
Drive local sync — stage 2: changes on the NAS go to iCloud.

Runs after the iCloud -> NAS part of a run when the mode is "two_way".
It scans the synced folders on the NAS against the manifest and

- renames/moves in iCloud what was renamed/moved here (same inode), so a
  rename does not end up as a second copy,
- creates folders and uploads files that are new here,
- replaces files changed here (upload with the existing document id).

Deleting on the NAS is not passed on (stage 3). A file edited on both
sides never gets here as an overwrite: the iCloud -> NAS part has already
kept the NAS version as a conflict copy, which is then uploaded as a new
file — both versions survive.
"""
import json
import logging
import os
import time

import config_manager
import notifier
import path_guard
from drive_client import ROOT, DriveError, content_tag, full_name

LOGGER = logging.getLogger("drive_local")

# Files modified more recently are probably still being written
SETTLE_SECONDS = 60
EXCLUDE_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini", "@eaDir", "#recycle", "#snapshot",
                 ".SynologyWorkingDirectory", ".icloudsync-tmp", ".icloudsync-trash"}
EXCLUDE_PREFIXES = ("._", "~$", ".~lock.", ".icloudsync")


def excluded(name):
    return name in EXCLUDE_NAMES or name.startswith(EXCLUDE_PREFIXES)


def _stamp(st):
    return "%d:%d" % (st.st_size, int(st.st_mtime))


class _NewDir:
    def __init__(self, parent, name, path, inode):
        self.parent = parent  # drivewsid of a known folder, or a _NewDir
        self.name = name
        self.path = path
        self.inode = inode
        self.files = []       # (name, path, stat)
        self.dirs = []


class Changes:
    def __init__(self):
        self.new_files = []     # (parent_fid, name, path, stat)
        self.modified = []      # (row, path, stat)
        self.new_dirs = []      # _NewDir trees directly below known folders
        self.moved_files = []   # (row, parent_fid, name, path, stat)
        self.moved_dirs = []    # (fid, parent_fid, name, inode)
        # Stage 3 candidates — acted on only with local_delete switched on
        self.deleted_files = []  # manifest rows whose file is gone here
        self.deleted_dirs = []   # topmost synced folders gone here
        self.unverified_dirs = 0  # gone, but never seen here: never deleted
        self.unsettled = 0

    def any(self):
        return bool(self.new_files or self.modified or self.new_dirs or self.moved_files or self.moved_dirs)


def scan(m, sel, target, dry=False):
    """Compare the synced folders on the NAS with the manifest.

    dry: no writes (used by the scheduler's poll).
    """
    from drive_engine import SYNC, _DriveSync
    folders = m.all_folders()
    path_of = _DriveSync._path_fn(folders)
    skip = json.loads(m.get("local_skip", "{}") or "{}")
    now = time.time()
    ch = Changes()
    children = {}
    for f, v in folders.items():
        children.setdefault(v["parent"], {})[v["name"]] = f
    sync_fids = [f for f in [ROOT] + list(folders) if sel.state(f) == SYNC]
    missing_rows, missing_dirs, gone_rows = {}, {}, []

    # Known folders that vanished here: candidates for a folder move
    gone_dirs = []
    for f, v in folders.items():
        rel = path_of(f)
        if rel is not None and not os.path.isdir(os.path.join(target, rel)):
            gone_dirs.append(f)
            if v.get("inode"):
                missing_dirs[v["inode"]] = f

    def walk_new(nd):
        try:
            entries = list(os.scandir(nd.path))
        except OSError:
            return
        for e in entries:
            if excluded(e.name) or e.is_symlink():
                continue
            if e.is_dir():
                sub = _NewDir(nd, e.name, e.path, e.inode())
                nd.dirs.append(sub)
                walk_new(sub)
            elif e.is_file():
                st = e.stat()
                if now - st.st_mtime < SETTLE_SECONDS:
                    ch.unsettled += 1
                elif skip.get(os.path.relpath(e.path, target)) != _stamp(st):
                    nd.files.append((e.name, e.path, st))

    # Unsynced folders that hold ticked files: only those files are compared,
    # nothing else in there is new or gone
    partial = {f for f in m.file_folders() if f not in sync_fids and (f == ROOT or f in folders)}

    new_files_all = []
    for fid in sync_fids + sorted(partial):
        rel = path_of(fid)
        if rel is None:
            continue
        d = os.path.join(target, rel) if rel else target
        if not path_guard.inside(target, d):
            # A link in the place of a synced folder: its files are not ours
            LOGGER.warning("Not compared, leads out of the target folder: %s", rel)
            continue
        try:
            entries = list(os.scandir(d))
            dir_ino = os.stat(d).st_ino
        except OSError:
            continue
        if fid != ROOT and not dry and folders[fid].get("inode") != dir_ino:
            m.set_folder_inode(fid, dir_ino)
        rows = {r["name"]: r for r in m.files_in(fid)}
        known_dirs = children.get(fid, {})
        # Unticked files whose copy was kept: not new here, never uploaded
        parked = m.parked_names(fid)
        seen = set()
        for e in entries:
            if excluded(e.name) or e.is_symlink():
                seen.add(e.name)  # present: never read as "deleted here"
                continue
            if fid in partial and (e.is_dir() or e.name not in rows):
                continue
            if e.name in parked and e.name not in rows:
                continue
            if e.is_dir():
                if e.name in known_dirs:
                    continue
                if e.inode() in missing_dirs:
                    ch.moved_dirs.append((missing_dirs.pop(e.inode()), fid, e.name, e.inode()))
                    continue
                nd = _NewDir(fid, e.name, e.path, e.inode())
                walk_new(nd)
                ch.new_dirs.append(nd)
                continue
            if not e.is_file():
                continue
            seen.add(e.name)
            st = e.stat()
            row = rows.get(e.name)
            changed = row is None or row.get("local_size") != st.st_size or \
                abs((row.get("local_mtime") or 0) - st.st_mtime) >= 2
            if not changed:
                continue  # also files this run just downloaded (fresh mtime)
            if now - st.st_mtime < SETTLE_SECONDS:
                ch.unsettled += 1
                continue
            if skip.get(os.path.relpath(e.path, target)) == _stamp(st):
                continue
            if row is None:
                new_files_all.append((fid, e.name, e.path, st))
            else:
                ch.modified.append((row, e.path, st))
        for name, row in rows.items():
            if name not in seen:
                gone_rows.append(row)
                if row.get("local_inode"):
                    missing_rows[row["local_inode"]] = row

    # A "new" file with the inode and size of a vanished one was moved here
    moved_ids = set()
    for fid, name, path, st in new_files_all:
        row = missing_rows.get(st.st_ino)
        if row and row.get("local_size") == st.st_size:
            ch.moved_files.append((row, fid, name, path, st))
            moved_ids.add(row["docwsid"])
            del missing_rows[st.st_ino]
        else:
            ch.new_files.append((fid, name, path, st))

    # What is left vanished for real (stage 3 candidates)
    ch.deleted_files = [r for r in gone_rows if r["docwsid"] not in moved_ids]
    moved_dirs = {d[0] for d in ch.moved_dirs}
    eligible, unverified = set(), set()
    for f in set(gone_dirs) - moved_dirs:
        if not folders[f].get("inode"):
            # Never seen here (two-way scans record it): could be a rename
            # we cannot recognise — never delete such a folder
            unverified.add(f)
        elif sel.state(f) == SYNC:
            # Transit folders hold unselected content and never go as a whole
            eligible.add(f)
    ch.unverified_dirs = len(unverified)

    def below_unverified(f):
        p, depth = folders[f]["parent"], 0
        while p in folders and depth < 200:
            if p in unverified:
                return True
            p, depth = folders[p]["parent"], depth + 1
        return False

    # Only the topmost of a vanished subtree; below a vanished transit
    # folder its selected subfolders are candidates of their own
    ch.deleted_dirs = [f for f in eligible
                       if folders[f]["parent"] not in eligible and not below_unverified(f)]
    # Files in a folder that may only have been renamed stay too
    ch.deleted_files = [r for r in ch.deleted_files if r["parent"] not in unverified]
    return ch


class LocalSync:
    def __init__(self, sync):
        self.s = sync           # the running _DriveSync
        self.m = sync.m
        self.drive = sync.drive
        self.target = sync.target
        self.p = sync.progress
        self.refresh = {}       # parent fid -> {name: local path} to re-read after writes
        self.skip = json.loads(self.m.get("local_skip", "{}") or "{}")

    def run(self):
        from drive_engine import Selection
        if self.m.get("ransom_hold"):
            return
        sel = Selection.of(self.s.settings, self.m)
        ch = scan(self.m, sel, self.target)
        self.m.commit()
        self.hold_changes = None
        if not self._guard(ch):
            return
        if ch.moved_dirs or ch.moved_files:
            for fid, parent, name, inode in ch.moved_dirs:
                self._move_folder(fid, parent, name, inode)
            for row, parent, name, path, _st in ch.moved_files:
                self._move_file(row, parent, name, path)
            self.m.commit()
            # Paths below moved folders changed: look again before uploading
            ch = scan(self.m, Selection.of(self.s.settings, self.m), self.target)
            if not self._guard(ch):
                return
        if self.s.settings.get("local_delete") == "trash" and not self.s.stopped():
            self._deletions(ch)
        elif ch.deleted_files or ch.deleted_dirs:
            LOGGER.debug("iCloud Drive: %d file(s) and %d folder(s) deleted on the NAS — not passed on "
                        "(deleting in iCloud is off)", len(ch.deleted_files), len(ch.deleted_dirs))
        todo = len(ch.new_files) + len(ch.modified) + sum(self._count(nd) for nd in ch.new_dirs)
        if todo:
            self.p.phase = "upload"
            self.p.upload_total = todo
            self.p.save()
        for nd in ch.new_dirs:
            if self.s.stopped():
                break
            self._new_dir(nd)
        for fid, name, path, st in ch.new_files:
            if self.s.stopped():
                break
            self._upload(fid, name, path, st)
        # A replace overwrites the iCloud version: only if that is still the
        # one synced. Changed there meanwhile (after this run's listing),
        # the next run reads the folder again and keeps both versions.
        current = self.drive.folders(sorted({row["parent"] for row, _p, _st in ch.modified})) if ch.modified else {}
        for row, path, st in ch.modified:
            if self.s.stopped():
                break
            listing = current.get(row["parent"])
            item = next((it for it in (listing or {}).get("items", []) if it.get("docwsid") == row["docwsid"]), None)
            if item is None or content_tag(item.get("etag")) != content_tag(row["etag"]):
                LOGGER.info("Not replaced in iCloud (changed or moved there meanwhile, compared next run): %s",
                            os.path.relpath(path, self.target))
                self.s.retry_folders.add(row["parent"])
                continue
            if self.s.settings.get("keep_versions", True):
                self._replace_keeping(row, item, path, st)
            else:
                self._upload(row["parent"], row["name"], path, st, doc_id=row["docwsid"])
        self._refresh_rows()
        self.m.set("local_skip", json.dumps(self.skip) if self.skip else None)
        if ch.unsettled:
            LOGGER.info("iCloud Drive: %d file(s) still being written, uploaded next time", ch.unsettled)

    # --- ransomware guard (drive_guard) and the brake for changes ---

    def _guard(self, ch):
        """Check what is about to go to iCloud. False: stop this pass.

        Files that look encrypted stay out; a few of them stop the sync in
        both directions until the user has looked. Unusually many changes
        and renames are held back like mass deletions."""
        from drive_engine import BRAKE_MIN_FILES, BRAKE_RATIO
        import drive_guard

        def new_dir_files(nd):
            for name, path, st in nd.files:
                yield nd, name, path, st
            for sub in nd.dirs:
                yield from new_dir_files(sub)

        if not self.s.allow_suspicious:
            cand = [("mod", row, path, st, row["name"]) for row, path, st in ch.modified]
            cand += [("new", (fid, name), path, st, name) for fid, name, path, st in ch.new_files]
            cand += [("mv", (row, parent, name), path, st, name) for row, parent, name, path, st in ch.moved_files]
            cand += [("dir", (nd, name), path, st, name) for top in ch.new_dirs for nd, name, path, st in new_dir_files(top)]
            bad = []
            for kind, ref, path, st, name in cand:
                reason = drive_guard.suspicious(path, name)
                if reason:
                    bad.append((kind, ref, path, st, reason))
            if len(bad) >= drive_guard.SUSPECT_LIMIT:
                self.s.ransom("nas", [os.path.relpath(b[2], self.target) for b in bad])
                return False
            if bad:
                for kind, ref, path, st, reason in bad:
                    self._skip(path, st, "looks encrypted: %s" % reason)
                drop = {b[2] for b in bad}
                ch.modified = [x for x in ch.modified if x[1] not in drop]
                ch.new_files = [x for x in ch.new_files if x[2] not in drop]
                ch.moved_files = [x for x in ch.moved_files if x[3] not in drop]
                for top in ch.new_dirs:
                    for nd, _n, _p, _s in list(new_dir_files(top)):
                        nd.files = [f for f in nd.files if f[1] not in drop]
                # skipped for good (until changed) — also for a rescan this run
                self.m.set("local_skip", json.dumps(self.skip))

        if self.hold_changes is None:
            changes = len(ch.modified) + len(ch.moved_files)
            total = self.m.stats()["files"]
            self.hold_changes = (changes > BRAKE_MIN_FILES and changes > total * BRAKE_RATIO
                                 and not self.m.get("allow_local_changes"))
            if self.hold_changes:
                LOGGER.warning("iCloud Drive: %d of %d files were changed or renamed on the NAS — held back "
                               "(confirm in the iCloud Drive tab)", changes, total)
                self.p.pending_local_changes = changes
                self.p.warnings.append("%d changes on the NAS held back" % changes)
                self.m.set("pending_local_changes", changes)
                apple_id = (config_manager.get_account(self.s.account_id) or {}).get("apple_id", "")
                notifier.notify(self.s.account_id, "drive_changes_local", "drive_changes_local_title",
                                "drive_changes_local_msg", args=[apple_id, changes], throttle_hours=24,
                                apple_id=apple_id)
            elif changes:
                self.m.set("allow_local_changes", None)
                self.m.set("pending_local_changes", None)
                notifier.clear_marker(self.s.account_id, "drive_changes_local")
        if self.hold_changes:
            ch.modified, ch.moved_files, ch.moved_dirs = [], [], []
        return True

    def _replace_keeping(self, row, item, path, st):
        """Replace in iCloud and keep the version replaced: it is renamed,
        the new content uploaded under the name, then the old one goes to
        "Recently Deleted" (30 days). If the upload fails, it gets its name
        back. The file gets a new id in iCloud."""
        rel = os.path.relpath(path, self.target)
        try:
            self.drive.rename(item, full_name(item) + ".icloudsync-previous")
        except Exception as e:
            LOGGER.error("Could not keep the previous version of %s in iCloud: %s", rel, e)
            self.p.failed += 1
            return
        ok = self._upload(row["parent"], row["name"], path, st)
        old = self._remote(row["parent"], "docwsid", row["docwsid"])
        try:
            if ok:
                if old:
                    self.drive.trash([old])
                self.m.delete_file(row["docwsid"])
            elif old:
                self.drive.rename(old, row["name"])
        except Exception as e:
            LOGGER.error("Previous version of %s in iCloud: %s", rel, e)

    @staticmethod
    def _count(nd):
        return len(nd.files) + sum(LocalSync._count(d) for d in nd.dirs)

    # --- helpers ---

    def _folder_docwsid(self, fid):
        if fid == ROOT:
            if not getattr(self, "_root_doc", None):
                self._root_doc = self._listing(ROOT).get("docwsid") or "root"
            return self._root_doc
        return self.m.all_folders()[fid]["docwsid"]

    def _listing(self, fid):
        return self.drive.folders([fid]).get(fid) or {"items": []}

    def _remote(self, parent, key, value):
        for it in self._listing(parent)["items"]:
            if it.get(key) == value:
                return it
        return None

    def _names(self, parent):
        return {full_name(it) for it in self._listing(parent)["items"]}

    def _skip(self, path, st, why):
        LOGGER.warning("Not uploaded: %s (%s)", os.path.relpath(path, self.target), why)
        self.skip[os.path.relpath(path, self.target)] = _stamp(st)

    # --- deletions (stage 3, only with local_delete switched on) ---

    def _deletions(self, ch):
        """Pass files/folders deleted on the NAS on to iCloud's trash.

        Guards: never on an empty or missing target folder; the delete
        brake; a file only if its iCloud content is still what was synced;
        a folder only if everything in it in iCloud is known and unchanged
        (an unselected subfolder or a newer file keeps it).
        """
        from drive_engine import BRAKE_MIN_FILES, BRAKE_RATIO, _DriveSync
        files, dirs = ch.deleted_files, ch.deleted_dirs
        if not files and not dirs:
            return
        try:
            present = [n for n in os.listdir(self.target) if not excluded(n)]
        except OSError:
            present = []
        if not present:
            LOGGER.warning("iCloud Drive: target folder is empty or missing — nothing is deleted in iCloud")
            return
        folders = self.m.all_folders()
        # "iCloud Drive/" or an "Apps/<app>/" folder missing as a whole was
        # renamed, moved away or is on a volume in trouble — never read that
        # as "everything in it was deleted"
        from drive_engine import APPS_DIR, _DriveSync as _DS
        path_of = _DS._path_fn(folders)

        def top_there(fid):
            rel = path_of(fid) or ""
            top = "/".join(rel.split("/")[:2]) if rel.startswith(APPS_DIR + "/") else rel.split("/")[0]
            return bool(top) and os.path.isdir(os.path.join(self.target, top))
        missing = {r["parent"] for r in files} | set(dirs)
        missing = {f for f in missing if not top_there(f)}
        if missing:
            LOGGER.warning("iCloud Drive: a top folder on the NAS is missing — what was in it is not "
                           "deleted in iCloud")
            files = [r for r in files if r["parent"] not in missing]
            dirs = [f for f in dirs if f not in missing]
            if not files and not dirs:
                return
        count = len(files) + sum(len(self.m.files_in(sub)) for f in dirs
                                 for sub in _DriveSync._subtree(folders, f))
        total = self.m.stats()["files"]
        if count > BRAKE_MIN_FILES and count > total * BRAKE_RATIO and not self.m.get("allow_local_deletes"):
            LOGGER.warning("iCloud Drive: %d of %d files were deleted on the NAS — held back "
                           "(confirm in the iCloud Drive tab)", count, total)
            self.p.pending_local_deletes = count
            self.p.warnings.append("%d deletions on the NAS held back" % count)
            self.m.set("pending_local_deletes", count)
            apple_id = (config_manager.get_account(self.s.account_id) or {}).get("apple_id", "")
            notifier.notify(self.s.account_id, "drive_brake_local", "drive_brake_local_title",
                            "drive_brake_local_msg", args=[apple_id, count], throttle_hours=24,
                            apple_id=apple_id)
            return
        self.m.set("allow_local_deletes", None)
        self.m.set("pending_local_deletes", None)
        notifier.clear_marker(self.s.account_id, "drive_brake_local")
        self._delete_files(files)
        for f in dirs:
            if self.s.stopped():
                return
            self._delete_folder(f, folders)
        self.m.commit()

    def _delete_files(self, rows):
        listed = self.drive.folders(sorted({r["parent"] for r in rows}))
        todo = []
        for r in rows:
            listing = listed.get(r["parent"])
            if listing is None:
                continue  # not readable now: decide next time
            item = next((it for it in listing["items"] if it.get("docwsid") == r["docwsid"]), None)
            if item is None:
                self.m.delete_file(r["docwsid"])  # already gone in iCloud
            elif content_tag(item.get("etag")) != content_tag(r["etag"]):
                # Changed in iCloud since the last sync: keep it there, and
                # read the folder again so it comes back down
                LOGGER.warning("Deleted here but changed in iCloud, kept: %s", r["name"])
                self.s.retry_folders.add(r["parent"])
            else:
                todo.append((item, r))
        for i in range(0, len(todo), 50):
            batch = todo[i:i + 50]
            try:
                self.drive.trash([it for it, _r in batch])
            except Exception as e:
                LOGGER.error("Could not move %d file(s) to the iCloud trash: %s", len(batch), e)
                self.p.failed += len(batch)
                continue
            for _it, r in batch:
                self.m.delete_file(r["docwsid"])
                self.p.trashed += 1
                LOGGER.info("Deleted on the NAS, moved to the iCloud trash: %s", r["name"])

    def _delete_folder(self, fid, folders):
        from drive_engine import _DriveSync
        info = folders[fid]
        subtree = _DriveSync._subtree(folders, fid)
        if info.get("kind") == "APP_LIBRARY":
            # An app's folder belongs to the app: only what was in it goes
            LOGGER.warning("App folder deleted here: its synced files go to the iCloud trash, "
                           "the app folder stays: %s/", info["name"])
            self._delete_files([r for sub in subtree for r in self.m.files_in(sub)])
            for sub in subtree:
                self.m.set_folder_inode(sub, None)
            return
        if not self._tree_unchanged(fid, subtree):
            # Unselected or newer items keep the folder in iCloud; the synced
            # files that were deleted with it still go (each one verified)
            LOGGER.warning("Folder deleted here, but in iCloud it holds unselected or newer items: "
                           "its synced files go to the iCloud trash, the folder stays: %s/", info["name"])
            self._delete_files([r for sub in subtree for r in self.m.files_in(sub)])
            # Without a known inode it is not a candidate any more, so it is
            # not checked again on every run
            for sub in subtree:
                self.m.set_folder_inode(sub, None)
            return
        try:
            item = self._remote(info["parent"], "drivewsid", fid)
            if item:
                self.drive.trash([item])
        except Exception as e:
            LOGGER.error("Could not move folder %s to the iCloud trash: %s", info["name"], e)
            self.p.failed += 1
            return
        n = 0
        for sub in subtree:
            for r in self.m.files_in(sub):
                self.m.delete_file(r["docwsid"])
                n += 1
            self.m.delete_folder(sub)
        self.p.trashed += n
        LOGGER.info("Folder deleted on the NAS, moved to the iCloud trash: %s/ (%d file(s))", info["name"], n)

    def _tree_unchanged(self, fid, subtree):
        """True if every item below fid in iCloud is known to the manifest
        with the content that was synced."""
        queue, seen = [fid], set()
        while queue:
            batch, queue = queue[:20], queue[20:]
            listed = self.drive.folders(batch)
            if len(listed) < len(batch):
                return False
            for parent, listing in listed.items():
                seen.add(parent)
                for it in listing["items"]:
                    if it.get("type") in ("FOLDER", "APP_LIBRARY"):
                        if it["drivewsid"] not in subtree:
                            return False  # unselected or new in iCloud
                        if it["drivewsid"] not in seen:
                            queue.append(it["drivewsid"])
                        continue
                    row = self.m.file(it.get("docwsid"))
                    if not row or row["parent"] != parent or \
                            content_tag(row["etag"]) != content_tag(it.get("etag")):
                        return False
        return True

    # --- moves ---

    def _move_folder(self, fid, parent, name, inode):
        info = self.m.all_folders()[fid]
        if info.get("kind") == "APP_LIBRARY":
            # iCloud does not rename or move an app's folder
            LOGGER.warning("App folder renamed or moved here — not passed on to iCloud: %s", info["name"])
            return
        try:
            item = self._remote(info["parent"], "drivewsid", fid)
            if not item:
                raise DriveError("not found in iCloud")
            if parent != info["parent"]:
                if name in self._names(parent):
                    raise DriveError("a folder named %r already exists there" % name)
                self.drive.move(item, parent)
                item = self._remote(parent, "drivewsid", fid)
            if name != full_name(item):
                self.drive.rename(item, name)
            self.m.put_folder(fid, info["docwsid"], parent, name)
            self.m.set_folder_inode(fid, inode)
            self.p.moved += 1
            LOGGER.info("Folder moved in iCloud: %s -> %s", info["name"], name)
        except Exception as e:
            LOGGER.error("Could not move folder %s in iCloud: %s", info["name"], e)
            self.p.failed += 1

    def _move_file(self, row, parent, name, path):
        try:
            item = self._remote(row["parent"], "docwsid", row["docwsid"])
            if not item:
                raise DriveError("not found in iCloud")
            if parent != row["parent"]:
                if name in self._names(parent):
                    raise DriveError("a file named %r already exists there" % name)
                self.drive.move(item, parent)
                item = self._remote(parent, "docwsid", row["docwsid"])
            if name != full_name(item):
                self.drive.rename(item, name)
            self.m.move_file(row["docwsid"], parent, name, row["etag"])
            self.refresh.setdefault(parent, {})[name] = path
            self.p.moved += 1
            LOGGER.info("Moved in iCloud: %s -> %s", row["name"], os.path.relpath(path, self.target))
        except Exception as e:
            LOGGER.error("Could not move %s in iCloud: %s", row["name"], e)
            self.p.failed += 1

    # --- uploads ---

    def _new_dir(self, nd, parent_fid=None):
        parent_fid = parent_fid or nd.parent
        try:
            if nd.name in self._names(parent_fid):
                # A folder of that name exists in iCloud but not in the
                # manifest: one that was deselected (local copy kept)
                LOGGER.info("Not uploaded: %s/ exists in iCloud and is not selected",
                            os.path.relpath(nd.path, self.target))
                return
            entry = self.drive.create_folder(parent_fid, nd.name)
        except Exception as e:
            LOGGER.error("Could not create folder %s in iCloud: %s", nd.name, e)
            self.p.failed += 1
            return
        fid = entry["drivewsid"]
        self.m.put_folder(fid, entry.get("docwsid"), parent_fid, nd.name)
        self.m.set_folder_inode(fid, nd.inode)
        self.m.commit()
        LOGGER.info("Folder created in iCloud: %s/", os.path.relpath(nd.path, self.target))
        for name, path, st in nd.files:
            if self.s.stopped():
                return
            self._upload(fid, name, path, st)
        for sub in nd.dirs:
            if self.s.stopped():
                return
            self._new_dir(sub, fid)

    def _upload(self, fid, name, path, st, doc_id=None):
        rel = os.path.relpath(path, self.target)
        self.p.current = rel
        self.p.save_throttled()
        try:
            path_guard.check(self.target, path)
            self.drive.upload(path, self._folder_docwsid(fid), name, doc_id=doc_id, allow_conflict=False)
        except DriveError as e:
            if "UNIQUE" in str(e) or "CONFLICT" in str(e).upper():
                # Same name in iCloud already: the next iCloud -> NAS pass
                # brings it down (adopted or kept as conflict copy)
                self._skip(path, st, "a file of that name exists in iCloud")
            else:
                LOGGER.error("Upload failed: %s: %s", rel, e)
                self.p.failed += 1
            return False
        except Exception as e:
            LOGGER.error("Upload failed: %s: %s", rel, e)
            self.p.failed += 1
            return False
        self.skip.pop(rel, None)
        self.p.uploaded += 1
        self.refresh.setdefault(fid, {})[name] = path
        LOGGER.info("%s in iCloud: %s", "Replaced" if doc_id else "Uploaded", rel)
        return True

    def _refresh_rows(self):
        """Store what iCloud holds now (ids, etag) for everything written,
        so the next feed run sees our own changes as already in sync."""
        from drive_engine import _iso_ts
        if not self.refresh:
            return
        listed = self.drive.folders(list(self.refresh))
        for fid, names in self.refresh.items():
            items = {full_name(it): it for it in (listed.get(fid) or {}).get("items", [])
                     if it.get("type") == "FILE"}
            for name, path in names.items():
                it = items.get(name)
                if not it:
                    continue
                it["_mtime"] = _iso_ts(it.get("dateModified"))
                try:
                    self.m.put_file(it, fid, name, os.stat(path))
                except OSError:
                    pass
        self.m.commit()

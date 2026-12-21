"""
Drive Manifest — SQLite state of the iCloud Drive sync.

Holds the last common state of both sides: every synced folder and file
with its iCloud ids/etag and the size/mtime/inode of the local copy after
the sync. Folders and files store parent + name; paths are derived, so a
renamed folder is a single row update. Kept apart from sync_manifest.db so
resetting the photo database leaves the Drive state alone.
"""
import os
import sqlite3
import time

import config_manager

DB_NAME = "drive_manifest.db"

_CREATE_SQL = """
CREATE TABLE IF NOT EXISTS folders (
    drivewsid  TEXT PRIMARY KEY,
    docwsid    TEXT,
    parent     TEXT,
    name       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    docwsid       TEXT PRIMARY KEY,
    drivewsid     TEXT,
    zone          TEXT,
    parent        TEXT NOT NULL,
    name          TEXT NOT NULL,
    size          INTEGER,
    etag          TEXT,
    remote_mtime  INTEGER,
    local_mtime   REAL,
    local_size    INTEGER,
    local_inode   INTEGER,
    synced_at     INTEGER
);
CREATE INDEX IF NOT EXISTS files_parent ON files (parent);
CREATE INDEX IF NOT EXISTS folders_parent ON folders (parent);
-- Files that were synced and then deselected: the NAS copy stays, and
-- this remembers the state it had, so ticking the file again tells who
-- changed what since (no needless conflict copy)
CREATE TABLE IF NOT EXISTS parked (
    docwsid       TEXT PRIMARY KEY,
    parent        TEXT,
    name          TEXT,
    etag          TEXT,
    local_mtime   REAL,
    local_size    INTEGER,
    local_inode   INTEGER
);
CREATE INDEX IF NOT EXISTS parked_parent ON parked (parent);
CREATE TABLE IF NOT EXISTS state (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
"""


def db_path(account_id):
    return os.path.join(config_manager.get_account_dir(account_id), DB_NAME)


class DriveManifest:
    def __init__(self, account_id):
        path = db_path(account_id)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.conn = sqlite3.connect(path, timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(_CREATE_SQL)
        # Added in stage 2: the local folder inode tells a renamed/moved
        # folder on the NAS from a new one
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(folders)")}
        if "local_inode" not in cols:
            self.conn.execute("ALTER TABLE folders ADD COLUMN local_inode INTEGER")
            self.conn.commit()
        # Added with the NAS layout "iCloud Drive/" + "Apps/": the folder
        # type (FOLDER / APP_LIBRARY) decides where a top-level folder goes.
        # A manifest from the old flat layout knows no types and no current
        # paths, so it starts over (files already there are adopted).
        if "kind" not in cols:
            self.conn.execute("ALTER TABLE folders ADD COLUMN kind TEXT")
            self.conn.commit()
            self.clear()

    def close(self):
        self.conn.close()

    def commit(self):
        self.conn.commit()

    # --- state ---

    def get(self, key, default=None):
        row = self.conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set(self, key, value):
        if value is None:
            self.conn.execute("DELETE FROM state WHERE key = ?", (key,))
        else:
            self.conn.execute("INSERT OR REPLACE INTO state (key, value) VALUES (?, ?)", (key, str(value)))
        self.conn.commit()

    # --- folders ---

    def all_folders(self):
        """{drivewsid: {"parent", "name", "docwsid", "inode", "kind"}}"""
        return {r["drivewsid"]: {"parent": r["parent"], "name": r["name"], "docwsid": r["docwsid"],
                                 "inode": r["local_inode"], "kind": r["kind"]}
                for r in self.conn.execute("SELECT * FROM folders")}

    def set_folder_inode(self, drivewsid, inode):
        self.conn.execute("UPDATE folders SET local_inode = ? WHERE drivewsid = ?", (inode, drivewsid))

    def put_folder(self, drivewsid, docwsid, parent, name, kind=None):
        # Not INSERT OR REPLACE: that would drop the stored local inode.
        # kind None keeps the stored one (callers that only move or rename)
        cur = self.conn.execute("UPDATE folders SET docwsid = ?, parent = ?, name = ?, kind = COALESCE(?, kind) "
                                "WHERE drivewsid = ?", (docwsid, parent, name, kind, drivewsid))
        if not cur.rowcount:
            self.conn.execute("INSERT INTO folders (drivewsid, docwsid, parent, name, kind) VALUES (?, ?, ?, ?, ?)",
                              (drivewsid, docwsid, parent, name, kind or "FOLDER"))

    def delete_folder(self, drivewsid):
        self.conn.execute("DELETE FROM folders WHERE drivewsid = ?", (drivewsid,))

    # --- files ---

    def file(self, docwsid):
        r = self.conn.execute("SELECT * FROM files WHERE docwsid = ?", (docwsid,)).fetchone()
        return dict(r) if r else None

    def files_in(self, parent):
        return [dict(r) for r in self.conn.execute("SELECT * FROM files WHERE parent = ?", (parent,))]

    def file_parents(self, docwsids):
        out = {}
        ids = list(docwsids)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = "SELECT docwsid, parent FROM files WHERE docwsid IN (%s)" % ",".join("?" * len(chunk))
            out.update({r[0]: r[1] for r in self.conn.execute(q, chunk)})
        return out

    def put_file(self, item, parent, name, local_stat):
        self.conn.execute(
            "INSERT OR REPLACE INTO files (docwsid, drivewsid, zone, parent, name, size, etag, "
            "remote_mtime, local_mtime, local_size, local_inode, synced_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item["docwsid"], item.get("drivewsid"), item.get("zone"), parent, name,
             item.get("size"), item.get("etag"), item.get("_mtime"),
             local_stat.st_mtime, local_stat.st_size, local_stat.st_ino, int(time.time())))
        self.unpark(item["docwsid"])

    def move_file(self, docwsid, parent, name, etag):
        self.conn.execute("UPDATE files SET parent = ?, name = ?, etag = ? WHERE docwsid = ?",
                          (parent, name, etag, docwsid))

    def delete_file(self, docwsid):
        self.conn.execute("DELETE FROM files WHERE docwsid = ?", (docwsid,))

    # --- deselected files whose NAS copy was kept ---

    def park_file(self, row):
        self.conn.execute(
            "INSERT OR REPLACE INTO parked (docwsid, parent, name, etag, local_mtime, local_size, local_inode) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row["docwsid"], row["parent"], row["name"], row.get("etag"), row.get("local_mtime"),
             row.get("local_size"), row.get("local_inode")))
        self.delete_file(row["docwsid"])

    def parked(self, docwsid):
        r = self.conn.execute("SELECT * FROM parked WHERE docwsid = ?", (docwsid,)).fetchone()
        return dict(r) if r else None

    def parked_names(self, parent):
        return {r[0] for r in self.conn.execute("SELECT name FROM parked WHERE parent = ?", (parent,))}

    def unpark(self, docwsid):
        self.conn.execute("DELETE FROM parked WHERE docwsid = ?", (docwsid,))

    def file_folders(self):
        """Folders that hold synced files (also unselected ones with ticked files)."""
        return {r[0] for r in self.conn.execute("SELECT DISTINCT parent FROM files")}

    def stats(self):
        r = self.conn.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM files").fetchone()
        return {"files": r[0], "size": r[1],
                "folders": self.conn.execute("SELECT COUNT(*) FROM folders").fetchone()[0]}

    def clear(self):
        self.conn.executescript("DELETE FROM folders; DELETE FROM files; DELETE FROM parked; DELETE FROM state;")
        self.conn.commit()

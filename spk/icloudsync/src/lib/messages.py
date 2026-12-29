"""
Messages — the English texts the backend shows to users, as translatable keys.

Handlers and sync runs write plain English messages (also into the logs).
For everything a user can see, this module recognises the message and
adds a key plus its arguments; the UI shows texts/<lang>/strings
[errors] <key> instead ({0}, {1} … are the arguments). Messages that
match nothing (raw errors from Apple, internal checks) are shown as they
are.

Keep the patterns in step with the messages they match.
"""
import re

_CATALOG = [
    # sync runs (photos, drive, moving)
    ("not_running", r"(?:Drive sync|Sync process) not running \(crashed or killed\)"),
    ("account_not_found", r"Account not found|Unknown account"),
    ("target_invalid_volume", r"The volume in '(.+?)' does not exist on this NAS\..*"),
    ("target_unresolved_home", r"Could not resolve the DSM user of the home folder '(.+?)'\..*"),
    ("target_not_writable", r"(?:Target directory|Drive target folder) '(.+?)' is not writable by the package user.*"),
    ("drive_target_unresolved", r"The Drive target folder '(.+?)' cannot be resolved\..*"),
    ("no_network", r"Could not reach Apple's iCloud servers\..*"),
    ("not_authenticated", r"Not authenticated(?: -- re-login required)?|Account not authenticated"),
    ("disk_full", r"Disk full — sync aborted"),
    ("waiting_network", r"Waiting for network\.\.\. \(attempt (\d+)/(\d+)\)"),
    ("drive_not_set_up", r"iCloud Drive sync is not set up(?: for this account)?"),
    ("write_full", r"The volume of the Drive target folder is full"),
    ("write_readonly", r"The volume of the Drive target folder is read-only.*"),
    ("write_gone", r"The Drive target folder is no longer available.*"),
    ("move_no_space", r"Not enough free space in the new target folder to move the synced files \((.+?) needed\)"),
    ("move_failed", r"Moving the synced files to the new target folder failed(?: \(volume full\))?: (.+)"),
    ("move_missing", r"Source or target folder is missing\."),
    ("move_create_failed", r"The target folder cannot be created: (.+)"),
    ("move_exists", r"Already exists in the target folder: (.+)"),
    ("move_delete_failed", r"Cannot delete from the old folder: (.+)"),
    # warnings of a run
    ("photo_space", r"About (.+?) to download, but only (.+?) free on the volume of the target folder"),
    ("immich_upload_impossible", r"Immich upload not possible: (.+)"),
    ("photo_list_incomplete", r"(.+): the photo list could not be read completely"),
    ("name_taken_foreign", r"(\d+) photo\(s\) of (.+) not saved: a file iCloud Sync did not create has the same name"),
    ("album_relations_reading", r"Reading which photos are in which album\..*"),
    ("album_shared_photos", r"Photos of the Shared Library could not be assigned to (\d+) album\(s\)"),
    ("shared_albums_unreadable", r"The shared albums could not be read: (.+)"),
    ("shared_album_gone", r"Shared album not found in iCloud: (.+)"),
    ("heic_failed", r"(\d+) HEIC->JPG conversion\(s\) failed"),
    ("immich_stopped", r"Immich upload stopped: (.+)"),
    ("xmp_failed", r"(\d+) XMP file\(s\) could not be written"),
    ("immich_failed_files", r"(\d+) file\(s\) could not be uploaded to Immich"),
    ("photos_missing", r"(\d+) of (\d+) photos are missing on the NAS: (.+)"),
    ("free_failed", r"Freeing iCloud storage failed: (.+)"),
    ("immich_scan_failed", r"Immich library scan failed: (.+)"),
    ("local_deletions_held_back", r"(\d+) deletions on the NAS held back"),
    ("changes_held_back", r"(\d+) changes from iCloud held back"),
    ("local_changes_held_back", r"(\d+) changes on the NAS held back"),
    ("ransom_hold", r"Possible ransomware: files that look encrypted were found \((NAS|iCloud)\)\..*"),
    ("deletions_held_back", r"(\d+) deletions held back"),
    # API answers
    ("login_rate", r"Too many login attempts, please wait a minute"),
    ("sms_rate", r"Too many SMS requests, please wait a minute"),
    ("verify_rate", r"Too many verification attempts, please wait a minute"),
    ("invalid_apple_id", r"Invalid Apple ID"),
    ("password_unavailable", r"Password not available, please login again"),
    ("sync_already_running", r"(?:Drive )?[Ss]ync already running"),
    ("settings_locked", r"Settings cannot be changed while a sync is running\..*"),
    ("albums_locked", r"The album selection cannot be changed while a sync is running\..*"),
    ("sync_running_stop_first", r"A sync is running — please stop it first\."),
    ("move_already_running", r"Moving is already running\."),
    ("reset_while_running", r"Cannot reset while a sync is running\."),
    ("home_path_unresolved", r"Cannot resolve home path.*"),
    ("volume_missing", r"Volume (\S+) does not exist on this NAS\..*"),
    ("no_permission", r"You do not have write permission for this folder in DSM"),
    ("foreign_account", r"This iCloud account belongs to another DSM user\."),
    ("admin_only", r"Only administrators can change this"),
    ("github_unreachable", r"Could not reach GitHub"),
    ("nothing_to_import", r"Nothing to import"),
    ("old_app_running", r"iCloud Photo Sync is still running\..*"),
    ("drive_stop_timeout", r"The running Drive sync did not stop in time.*"),
    ("drive_choose_target", r"Please choose a target folder for iCloud Drive"),
    ("folder_unusable", r"The folder (.+) cannot be used"),
    ("drive_inside_photo", r"The iCloud Drive folder must not be inside the photo folder or contain it"),
    ("pkg_cannot_write", r"The package user 'iCloudSync' cannot write to (.+)"),
    ("move_overlap", r"The new folder must not be inside the old one or contain it"),
    ("drive_read_failed", r"iCloud Drive could not be read: (.+)"),
    ("invalid_name", r"Invalid name"),
    ("file_exists", r"A file named (.+) already exists in this folder"),
    ("rename_failed", r"Could not rename: (.+)"),
    ("delete_failed", r"Could not delete: (.+)"),
    ("not_synced", r"Not synced to the NAS"),
    ("nas_copy_missing", r"The NAS copy is missing"),
    ("album_not_found", r"Album not found"),
    ("free_scan_first", r"Please scan with these settings first"),
    ("free_overwrite", r"Not possible while files with the same name are overwritten"),
    ("free_clock", r"The clock of the NAS is wrong"),
    ("free_albums_gone", r"Albums to keep not found in iCloud: (.+)"),
    ("free_rules", r"Invalid date or period"),
    ("free_target", r"The target folder is not available"),
    ("free_album_list", r"The album list could not be read"),
    ("free_running", r"Already running"),
    # net_guard / path_guard
    ("notify_local_refused", r"The server cannot be reached, or only administrators may use it \(local network\)"),
    ("symlink_outside", r"(?:\[Errno 40\] )?Symbolic link leads out of the target folder: '(.+)'"),
]
_COMPILED = [(key, re.compile(rx, re.S)) for key, rx in _CATALOG]


def classify(text):
    """(key, [args]) for a known user-facing message, else (None, [])."""
    if not isinstance(text, str) or not text:
        return None, []
    for key, rx in _COMPILED:
        m = rx.fullmatch(text.strip())
        if m:
            return key, [g for g in m.groups() if g is not None]
    return None, []


def annotate(error):
    """Add "key"/"args" to an API error dict whose message is known."""
    if isinstance(error, dict) and error.get("message") and not error.get("key"):
        key, args = classify(error["message"])
        if key:
            error["key"], error["args"] = key, args
    return error


def progress(d):
    """A run's progress dict for the UI: its error and warnings with keys."""
    key, args = classify(d.get("error"))
    d["error_key"], d["error_args"] = key, args
    d["warnings_keyed"] = keyed(d.get("warnings"))
    return d


def keyed(texts):
    """[{"text", "key", "args"}] for a list of messages (run warnings)."""
    out = []
    for t in texts or []:
        if isinstance(t, dict):
            out.append(t)
            continue
        key, args = classify(t)
        out.append({"text": t, "key": key, "args": args})
    return out

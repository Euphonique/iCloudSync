## iCloud Sync is the successor of [iCloud Photo Sync](https://github.com/Euphonique/iCloudPhotoSync).
## Coming from there? See [Moving from iCloud Photo Sync](#moving-from-icloud-photo-sync).

# Synology iCloud Sync
A native Synology DSM 7.2 package that automatically mirrors your iCloud Photos and your iCloud Drive to your NAS — so your memories and files live on storage you own, not just on Apple's servers.
Runs as a proper DSM app with its own tile, settings UI, scheduler daemon, and DSM notifications. No Docker, no cron hacks, no SSH fiddling.

Built with the [SynoCommunity/spksrc](https://github.com/SynoCommunity/spksrc) cross-compilation framework.

If you're using a UGREEN NAS, take a look at the fork from Netzwerkfreunde:
[https://github.com/Netzwerkfreunde/iCloudSync](https://github.com/Netzwerkfreunde/iCloudSync)

<img width="1930" height="1006" alt="preview" src="https://github.com/user-attachments/assets/902c71a5-9366-49f4-99bb-5a91477d3e9d" />

## Features

- **Photos and iCloud Drive in one app** — one sign-in per Apple ID; switch each service on or off per account
- **iCloud Drive sync** — download only, or both ways: changes on the NAS go back to iCloud — see [iCloud Drive](#icloud-drive)
- **iCloud Photostream, Albums & Shared Libraries** — incremental sync with deduplication via hardlinks
- **Shared Albums** — classic ones and those with original files, own and joined — see [Shared Albums](#shared-albums)
- **Immich integration** — upload photos straight into your Immich server (albums, favorites, Live Photos and locations included), or let Immich rescan an external library after each sync — see [Immich](#immich)
- **Save space** — optionally, files that several accounts have in common (a Shared Library, for example) share their space on the volume after every sync; Btrfs only, no file is replaced
- **Multi-account** — several Apple IDs side by side, each with its own settings
- **Parallel downloads** — 1/2/4/6/8 configurable per account
- **Time window** — optionally scheduled photo syncs only at certain hours, for example at night. A sync that is not finished then goes on in the next window; one started by hand runs at any time; iCloud Drive is not affected
- **Folder structure** — year / year-month / year-month-day / flat
- **XMP files** — optionally write favorites, titles, descriptions, keywords and synced albums to `<photo file name>.xmp`, as darktable, digiKam and Immich read it
- **Album folders** — Apple's folder tree is kept on disk and shown as a collapsible tree; a folder's checkbox selects every album below it
- **Shared Library photos in your own albums** — Apple's album lists leave them out, the sync finds them
- **HEIC / JPG conversion** — keep originals, convert, or both
- **Live Photos** — optionally save the video part as `.MOV` next to the photo (same name, as Synology Photos and Apple's export expect)
- **RAW+JPEG pairs** — optionally save the second file of a pair next to the first
- **Edited photos and videos** — optionally save the version edited in the Photos app (crop, filter, corrections) as `_edited` next to the original
- **Correct file dates** — every file gets the photo's capture date from iCloud, so photos without EXIF date (screenshots, messenger images) sort correctly in Synology Photos and Immich
- **Apple 2FA** via trusted-device push or SMS fallback
- **Native DSM UI** — built with SYNO.ux components
- **Notifications** — email (own SMTP) or webhook (JSON, ntfy, Discord) when an iCloud session expires or iCloud Drive holds back unusually many deletions
- **Multi-language** — English, German, Dutch and Simplified Chinese
- **Unprivileged** — runs as `iCloudSync`, not root; when a target folder is not writable for it, the app can grant the permission for you (DSM administrators)

## Immich

Each iCloud account can be connected to an [Immich](https://immich.app) server in the **Immich** tab. Create an API key in Immich under *Account Settings → API Keys* and pick what happens after each sync:

| Action | Where the photos end up |
|---|---|
| **Nothing** | Target folder only (default) |
| **Rescan external library** | Target folder; Immich reads it as an external library and rescans it after every sync that wrote files. Needs the API key of an Immich admin. |
| **Upload to Immich** | Uploaded as original files into Immich's own storage. iCloud albums become Immich albums (an existing album with the same name is only added to, never changed), favorites and missing locations are carried over, Live Photos stay linked. |

With **Upload to Immich**, a copy stays in the target folder by default. Switch off *Keep a copy in the target folder* to have each file deleted once Immich has confirmed it — Immich is then the only copy on your NAS, so make sure it is part of your backup.

The API key belongs to an Immich user, so each iCloud account can upload to a different Immich user. For uploads the key needs the permissions `asset.upload`, `asset.read`, `asset.update`, `album.read`, `album.create` and `albumAsset.create` (or *all*); library scans need the key of an Immich admin. The connection test lists what is missing. Tested with Immich 3.4.

**Moving from an external library to uploads:** remove the external library in Immich *before* the first upload run. Nothing is lost either way, but until it is removed every photo shows up twice — Immich cannot recognise uploaded files as duplicates of external-library files.

## iCloud Drive

Switch on **iCloud Drive** on the account page, pick a target folder and tick the folders to sync in the **Folders** tab — on any level, like selective sync in Synology Drive. Single files can be ticked or unticked in the file list too: an unticked file keeps its copy on the NAS, and when you tick it again, iCloud Sync knows which side changed meanwhile (only iCloud: updated; only the NAS: kept; both: conflict copy). App folders (Pages, Numbers, Keynote and the folders of other apps) are listed separately with their app icons.

On the NAS, your iCloud Drive goes into `iCloud Drive/` and the app folders into `Apps/` inside the target folder — so a folder of yours named like an app (say `Pages`) never mixes with that app's folder. App folders cannot be renamed, moved or deleted from the NAS; deleting one there only sends the files in it to *Recently Deleted* (if deleting in iCloud is switched on).

Choose another target folder later and iCloud Sync asks what to do with the files already synced: **Move** takes them along (on the same volume in an instant, otherwise copied with enough free space checked first) and nothing is downloaded again; **Redownload** starts the new folder from scratch.

Start the first sync with *Sync now* on the **Status** tab. After that, iCloud Sync checks for changes every 5 minutes (1 minute to 1 hour, adjustable) through iCloud's change feed, so a check costs almost nothing when nothing has changed. Once a day it compares the whole selection.

| Mode | What happens |
|---|---|
| **Download only** (default) | iCloud → NAS. Changes on the NAS stay on the NAS. |
| **Both ways** | Additionally, files that are new or changed on the NAS are uploaded, and renames and moves on the NAS are carried out in iCloud. |

**Deleting** is handled carefully in both directions:

- *Deleted in iCloud* — the copy on the NAS goes to the share's recycle bin (or `.icloudsync-trash` if the recycle bin is off). Files changed on the NAS since the last sync are kept, and so are folders that still hold such files. Under *Target folder › Deleted in iCloud* you can choose to keep the NAS copy instead.
- *Deleted on the NAS* — not passed on by default. In *Both ways* mode you can switch on *Also delete files in iCloud that were deleted on the NAS* in the settings; the files then go to *Recently Deleted* in iCloud, where they can be restored for 30 days. A file is only deleted in iCloud if its iCloud version is still the one that was synced.
- **Emergency brake** — if a single run would delete more than 50 files and more than 10 % of everything synced, nothing is deleted. You get a notification and can confirm the deletions in the app with *Delete anyway* — or find out what went wrong first.

**Ransomware protection** — so that files encrypted on one side never replace the good copies on the other:

- *Content check* — before a file goes to iCloud or onto the NAS, iCloud Sync checks that its content still matches its type (a `.jpg` must start like a JPEG, a `.docx` like a ZIP archive, …) and looks for typical ransomware extensions (`.locked`, `.encrypted`, …) and ransom notes. A single odd file is skipped; a few of them stop the sync in **both** directions until you have checked them and continue in the app.
- *Brake for changes* — like deletions, unusually many changed or renamed files in one run (more than 50 and more than 10 % of everything synced) are held back until you confirm.
- *Previous versions* — when iCloud brings a new version of a file, the NAS copy it replaces goes to the recycle bin first. In *Both ways* mode, a file replaced in iCloud keeps its previous version in *Recently Deleted* (30 days; can be switched off in the settings — the file then keeps its iCloud id, which shared links depend on).
- For the NAS itself, Btrfs snapshots (*Snapshot Replication*) of the target folder are the best protection.

**Conflicts:** a file changed on the NAS is never overwritten. If it was changed in iCloud at the same time, the NAS version is kept as `name (conflict NAS <date>).ext` next to the iCloud version, and in *Both ways* mode the conflict copy is uploaded too, so both versions end up in iCloud. In *Download only* mode it stays on the NAS.

iWork documents (Pages, Numbers, Keynote) are stored on the NAS as a single file and open again on your Apple devices after the round trip.

Files still being written (changed within the last minute) wait for the next check. System files such as `.DS_Store`, `Thumbs.db`, `@eaDir`, `#recycle` and Office lock files are never uploaded from the NAS.

The file list in the **Folders** tab shows every file with its sync state. Right-click for:

- **Download** a single file, or several as a ZIP — straight from iCloud, synced or not
- **Download list** — collect files from several folders and download them as one ZIP
- **Rename** and **Delete in iCloud** (to *Recently Deleted*)
- **Show in target folder** — opens the synced copy in File Station

## Monitoring the app

The overdue sync alert runs inside the app's scheduler, so it cannot tell you when the scheduler itself has stopped. A DSM task can:

1. Set up email under **Control Panel > Notification > Email** and send a test mail.
2. Go to **Control Panel > Task Scheduler > Create > Scheduled Task > User-defined script**. Name it `Check iCloud Sync` and pick an administrator account as the user.
3. **Schedule:** daily, repeating every hour.
4. **Task Settings:** tick **Send run details by email**, enter your address, tick **only when the script terminates abnormally**, and paste:

   ```sh
   #!/bin/sh
   # Purpose : Report the state of the iCloud Sync scheduler (exit 1 if stopped)
   PKG=/var/packages/iCloudSync
   PROC=$(ps -ef | grep '[/]iCloudSync/target/bin/scheduler.py' | head -n 1)
   VER=$(grep '^version=' "$PKG/INFO" 2>/dev/null | cut -d'"' -f2)

   # File's modified time as dd/mm/yyyy HH:MM
   file_time() {
       stat -c %y "$1" 2>/dev/null | sed 's|^\(....\)-\(..\)-\(..\) \(..:..\).*|\3/\2/\1 \4|'
   }

   echo "Host      : $(hostname)"
   echo "Checked   : $(date '+%d/%m/%Y %H:%M %Z')"
   echo "Package   : iCloud Sync ${VER:-unknown}"

   if [ -n "$PROC" ]; then
       PID=$(echo "$PROC" | awk '{print $2}')
       # The package writes its PID file when it starts the scheduler
       SINCE=$(file_time "$PKG/var/scheduler.pid")
       [ -n "$SINCE" ] || SINCE=$(echo "$PROC" | awk '{print $5}')
       echo "Scheduler : RUNNING (PID $PID, started $SINCE)"
       STATUS=0
   else
       echo "Scheduler : NOT RUNNING - start iCloud Sync in Package Center"
       STATUS=1
   fi

   echo
   echo "Last photo sync run ended (success or not):"
   FOUND=0
   for f in "$PKG"/var/accounts/*/.last_scheduled_run; do
       [ -f "$f" ] || continue
       FOUND=1
       echo "  $(basename "$(dirname "$f")") : $(file_time "$f")"
   done
   [ "$FOUND" -eq 1 ] || echo "  not readable or none yet (needs root)"

   echo
   echo "Volume 1  : $(df -h /volume1 2>/dev/null | awk 'NR==2 {print $4 " free, " $5 " used"}')"
   exit $STATUS
   ```

5. Save, then **Run** it once: it should report `RUNNING`. Stop the package in Package Center, run it again to get the mail, and start the package again.

While the scheduler is down you get one mail per run. A scheduler that is running but stuck is not detected by this task.

## Moving from iCloud Photo Sync

iCloud Sync is a separate package, so it does not arrive as an update of iCloud Photo Sync. Install it next to the old app and stop iCloud Photo Sync in Package Center (the takeover waits until it is stopped). As long as iCloud Sync has no account yet, the account page offers **Take over from iCloud Photo Sync**. It takes over your accounts and photo settings, the album selection, the sync state (nothing is downloaded again), the Immich settings and the notification settings.

The Apple session cannot be taken over, so each account needs one sign-in with two-factor authentication afterwards. Then uninstall iCloud Photo Sync — two apps signed in with the same Apple ID should not run side by side.

## Prebuilt releases

You always find the latest version under releases:

[https://github.com/Euphonique/iCloudSync/releases/latest](https://github.com/Euphonique/iCloudSync/releases/latest)

## Building

### Standalone build (recommended)

No spksrc checkout required — just run the included build script:

```bash
./build.sh
```

The resulting `.spk` file is created in the project root (e.g. `iCloudSync-1.0.0.spk`).

### Building with spksrc

Alternatively, build via the full [spksrc](https://github.com/SynoCommunity/spksrc) cross-compilation framework:

1. Clone spksrc and set up the build environment (Docker recommended):
   ```bash
   git clone https://github.com/SynoCommunity/spksrc.git
   cd spksrc
   docker build -t spksrc .
   ```

2. Copy or symlink the package directory into your spksrc checkout:
   ```bash
   cp -r /path/to/iCloudSync/spk/icloudsync spk/
   ```

3. Build:
   ```bash
   cd spk/icloudsync
   make arch-x64-7.2
   ```

The resulting `.spk` files land in `packages/`.

## Package structure (spksrc layout)

```
spk/icloudsync/
  Makefile                 spksrc package definition
  PLIST                    File list for SPK contents
  src/
    service-setup.sh       DSM lifecycle hooks (start/stop/install/upgrade)
    PACKAGE_ICON.PNG       Package icons
    PACKAGE_ICON_256.PNG
    requirements-pure.txt  Pins and hashes of the vendored Python packages
    bin/
      scheduler.py         Long-running daemon, triggers photo syncs and Drive checks per interval
      sync_runner.py       Single-sync entry point (UI sync-now button)
      drive_runner.py      Single iCloud Drive run (UI sync-now button; scheduled runs happen in the scheduler)
      move_runner.py       Target-folder migration helper
      heif/                Bundled HEIC conversion binaries (per architecture)
    lib/
      sync_engine.py       Core sync loop: list -> dedupe -> download -> verify -> Immich upload
      sync_manifest.py     SQLite state: synced files and Immich uploads per iCloud record
      drive_client.py      iCloud Drive API: listing, change feed, download, upload, rename, move, trash
      drive_engine.py      Drive sync iCloud -> NAS: change feed, diff, downloads, recycle bin, brake
      drive_local.py       Drive sync NAS -> iCloud (both ways): uploads, renames, moves, deletions
      drive_manifest.py    SQLite state of the Drive sync (folders, files, change-feed token)
      icloud_client.py     iCloud API wrapper (pyicloud_ipd)
      immich_client.py     Immich API client (upload, albums, library scan)
      config_manager.py    Global + per-account config with atomic file locking
      notifier.py          DSM, email and webhook notifications
      heic_converter.py    HEIC -> JPG conversion with multi-backend fallback
      move_engine.py       Moves synced files when the target folder changes
      log_utils.py         Log files with secret redaction and retention
      handlers/            CGI request handlers
      vendor/              Bundled Python deps (pyicloud_ipd, srp, six, requests, urllib3, idna, certifi, charset_normalizer)
    app/                   DSM SPA — Ext.js + SYNO.ux components
    conf/
      privilege            run-as: package
      resource             data-share for /volume1/iCloudPhotos
```

## Requirements

- Synology DSM **7.2** or newer
- Python 3.8+ — the Python that ships with DSM 7.2 is used, no extra package needed
- An Apple ID with 2FA enabled
- **iCloud Advanced Data Protection (ADP) must be disabled** for iCloud Photos and iCloud Drive
- Optional: an [Immich](https://immich.app) server (v3) for the Immich integration

## Known limitations

### iCloud Advanced Data Protection (ADP)

If you have ADP enabled, this app cannot access your iCloud Photos and iCloud Drive. ADP encrypts them end-to-end so only trusted Apple devices hold decryption keys.

**Workarounds:**
1. Disable ADP: *Settings -> Apple ID -> iCloud -> Advanced Data Protection -> Turn Off*
2. Enable temporary web access at [icloud.com](https://icloud.com) (grants ~1 hour API access)

### Shared Albums

Tick them in the Albums tab under *Shared Albums*. They are saved to `Shared Albums/<name>` in the target folder. Apple has two kinds:

- *Classic Shared Albums* are photo streams with a web service of their own. Apple only keeps reduced copies there: photos with about 2048 px, videos with 720p. The originals are only with the person who shared them.
- *Newer Shared Albums* contain the original files.

If someone deletes a Shared Album, the files on the NAS stay and the sync shows a warning until the tick is removed. With the upload to Immich, Shared Albums stay on the NAS unless you choose to upload them too.

## Privacy & security

- **Every DSM user has their own accounts** — an iCloud account belongs to the DSM user who added it. Nobody else sees it, its photos, files, settings, notifications or log lines; administrators included. The app can be opened by every DSM user. Log level, log retention and clearing the logs are for administrators.
- **Target folders follow DSM permissions** — the package writes as its own system user, so a target folder is only accepted where the DSM user may write themselves. For a shared folder the system internal user `iCloudSync` also needs read/write access (administrators grant it right from the app; other users ask an administrator).
- **Private target folders by default** — a new account syncs into the home folder of its DSM user: `home/iCloud/Photos` and `home/iCloud/Drive` (any other folder can be chosen). The app creates the folder with the user's own DSM session and gives `iCloudSync` read/write on exactly that folder — no access to other home folders, no administrator needed. Administrators can also set up folders in other users' homes. Without the user home service, administrators start with the `iCloudPhotos` share and other users choose a folder themselves.
- Apple password is **never stored permanently** — it is only held temporarily during the 2FA handshake, encrypted with PBKDF2-derived keys and HMAC-authenticated, and kept in RAM only (`/dev/shm`). It is discarded immediately after authentication completes.
- Session cookies stored under `/var/packages/iCloudSync/var/accounts/{id}/` with restrictive file permissions (owner-only)
- All API endpoints require a logged-in DSM user: every request is verified against DSM's `authenticate.cgi`, including the SynoToken when DSM's CSRF protection is enabled
- Immich API keys and SMTP passwords are stored encrypted, never sent back to the browser, and only ever sent to the server they were entered for
- No telemetry, no analytics, no phone-home
- **Log bundles keep names:** the downloaded bundle hides Apple IDs, account IDs and sign-in secrets, but album names, file names and folder paths stay in it. Check it before attaching it to a public issue.


## License

[MIT](LICENSE). Vendored third-party code keeps its original license:
- [pyicloud_ipd](https://github.com/icloud-photos-downloader/pyicloud_ipd) — MIT
- [srp](https://github.com/cocagne/pysrp) — BSD

## Disclaimer

Not affiliated with or endorsed by Apple Inc. "Apple", "iCloud", and related marks are trademarks of Apple Inc.



<a href="https://www.star-history.com/?repos=euphonique%2Ficloudsync&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=euphonique/icloudsync&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=euphonique/icloudsync&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=euphonique/icloudsync&type=date&legend=top-left" />
 </picture>
</a>

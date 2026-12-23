# Build & Release Guide

## Prerequisites

- **WSL2** with Ubuntu 24.04 (or a native Linux system)
- `bash`, `tar`, `md5sum`, `python3` — `build.sh` needs nothing else

When the repository lives on a Windows drive (e.g. `A:`), mount it in WSL first:

```bash
sudo mount -t drvfs A: /mnt/a
```

## Building an SPK

```bash
cd /mnt/a/Development/iCloudSync
/bin/bash build.sh
```

The result is `iCloudSync-<version>.spk` in the project root. One SPK covers
all architectures: the Python code is architecture-independent and the HEIC
converter is shipped for x86_64, aarch64 and armv7
(`spk/icloudsync/src/bin/heif/<arch>/heif-convert`).

## Releasing a new version

1. Bump the version (X.Y.Z) in `build.sh` (`PKG_VER`) and
   `spk/icloudsync/Makefile` (`SPK_VERS`, `CHANGELOG`).
2. Build, install the SPK on a test NAS via **Package Center > Manual Install**
   and check:
   - the package starts and the app opens
   - iCloud sign-in and two-factor authentication work
   - a photo sync and an iCloud Drive sync run
   - HEIC-to-JPG conversion works
3. Commit, push, tag the version and attach the SPK to the GitHub release.

## Bundled components

- `spk/icloudsync/src/lib/vendor/` — Python dependencies (pyicloud_ipd, srp,
  six, requests, urllib3, idna, certifi, charset_normalizer). Pins and
  hashes: `spk/icloudsync/src/requirements-pure.txt`.
- `spk/icloudsync/src/bin/heif/` — static `heif-convert` (libheif,
  libde265, libjpeg-turbo).

DSM 7.2 provides Python 3.8 and glibc 2.36, which both of them have to work
with. How to update and test them is described in [tools/README.md](tools/README.md).

## Troubleshooting

| Problem | Solution |
|---|---|
| `Syntax error: "(" unexpected` | `/bin/sh` is dash: run the script with `/bin/bash build.sh` |
| Drive A: not visible in WSL | `sudo mount -t drvfs A: /mnt/a` (needed again after every WSL restart) |

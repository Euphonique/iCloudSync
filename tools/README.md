# Build tools for bundled components

iCloud Sync runs on DSM 7.2: Python 3.8 and glibc 2.36. Two bundled parts
need care when they are updated.

## HEIC converter (`spk/icloudsync/src/bin/heif/<arch>/heif-convert`)

One static binary per architecture: libheif (`heif-dec`), libde265 (HEVC
decoder) and libjpeg-turbo (JPEG output), with libstdc++ and libgcc linked
in. It needs nothing from the NAS but glibc ≥ 2.36. No other codecs, no
plugin loading, no PNG/TIFF output — only what HEIC → JPG needs.

Built in a Debian 12 (bookworm) chroot, so the binaries use no glibc newer
than DSM 7.2 has. Versions are at the top of `heif/build_heif.sh`.

```bash
# WSL Ubuntu, as root — once:
apt-get install debootstrap qemu-user
debootstrap --variant=minbase bookworm /srv/bookworm http://deb.debian.org/debian
R=/srv/bookworm; mount -t proc proc $R/proc; mount --bind /dev $R/dev
cp /etc/resolv.conf $R/etc/; mkdir -p $R/build
cp tools/heif/*.sh $R/build/ && chroot $R /bin/bash /build/chroot_setup.sh

# every build (bump DE265 / HEIF / JPEG in build_heif.sh first):
cp tools/heif/build_heif.sh $R/build/ && chroot $R /bin/bash /build/build_heif.sh
# -> $R/build/out/<arch>/bin/heif-convert, source hashes in $R/build/out/SHA256SUMS
```

Check before committing: every binary converts a few real HEIC photos
(`heif-convert -q 90 in.heic out.jpg`). The arm builds run under QEMU:
`qemu-aarch64 -L $R/usr/aarch64-linux-gnu …` and
`qemu-arm -L $R/usr/arm-linux-gnueabihf …`. Then copy the three binaries
into `spk/icloudsync/src/bin/heif/<arch>/`.

## Python libraries (`spk/icloudsync/src/lib/vendor/`)

Pins and hashes are in `spk/icloudsync/src/requirements-pure.txt`.
requests and urllib3 fix their CVEs only in versions for Python 3.10+.
`vendor/py38-compat.patch` makes them run on 3.8 without changing what they
do:

- builtin and `collections.abc` generics and `X | Y` unions that are
  evaluated at runtime → `typing` equivalents
- `from __future__ import annotations` in the few modules without it
- `ssl.VERIFY_X509_PARTIAL_CHAIN` / `VERIFY_X509_STRICT` (3.10+) → fallback
  to their OpenSSL values (only used on 3.13+ anyway)
- `hashlib.*(…, usedforsecurity=False)` (3.9+) → without the argument
- IPv6 zone ids (`::1%eth0`) in certificate hostname checks: 3.8's
  `ipaddress` cannot parse them

After unpacking new wheels into `lib/vendor/`:

```bash
cd spk/icloudsync/src/lib/vendor && patch -p1 < ../../../../../tools/vendor/py38-compat.patch
python3.8 ../../../../../tools/vendor/py38_scan.py urllib3 requests
# expected: only urllib3/contrib/pyopenssl.py:572 (int flags, not types)
```

`py38_scan.py` finds runtime type expressions 3.8 cannot evaluate. Other
3.9+ APIs it does not see, so run the upstream test suites (WSL, needs `uv`):

```bash
bash tools/vendor/setup_testbed.sh 2.8.1 2.34.2 <dir with the unpacked wheels: urllib3, requests, idna, certifi, charset_normalizer>
bash tools/vendor/fix_tests.sh            # test files only, so they load on 3.8
T=~/ictest; V=$PWD/spk/icloudsync/src/lib/vendor   # absolute: run_suite.sh changes directory
bash tools/vendor/run_suite.sh u_base v312 $T/base urllib3
bash tools/vendor/run_suite.sh u_p38  v38  $V      urllib3
bash tools/vendor/run_suite.sh r_base v312 $T/base requests
bash tools/vendor/run_suite.sh r_p38  v38  $V      requests
comm -13 $T/u_base.lst $T/u_p38.lst       # failures only on 3.8
```

Failures in both runs come from the test bed (proxy/TLS dummy servers,
network timeouts). Of those only on 3.8, these are known to be test-only:
`test_create_urllib3_context_default_verify_flags` (the test reads 3.10+ ssl
names), the queue-class tests in `test_connectionpool.py` (subscripted
`LifoQueue` in the test), `test_memory_usage_decode_with_max_length[read_chunked-*]`
(the mock lacks `readinto`, which 3.8's `http.client` calls) and a few TLS
proxy tests, where the test proxy server itself fails on 3.8
(`KeyError: '_transport'` from the older hypercorn the 3.8 venv gets).

State at 2.8.1 / 2.34.2: urllib3 2404 passed on 3.8 (2440 on 3.12), requests
no difference from the baseline.

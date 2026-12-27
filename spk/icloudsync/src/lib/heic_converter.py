"""
HEIC Converter — converts HEIC/HEIF images to JPG.

Fallback chain (in order):
  1. Cross-compiled heif-convert    (installed to bin/ via spksrc cross/heif-convert)
  2. Bundled heif-convert           (legacy: per-arch under bin/heif/<arch>/)
  3. SynoCommunity imagemagick SPK  (/var/packages/imagemagick/target/bin/convert)
  4. Synology CodecPack / AME       (/var/packages/CodecPack/target/usr/bin/convert)
  5. System `convert` on PATH
  6. Pillow + pillow-heif           (only if vendored — Py 3.10+ and not default)
"""
import logging
import os
import platform
import re
import shutil
import subprocess

import fs_mode
import heif_images

LOGGER = logging.getLogger("heic_converter")

_PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_BIN_ROOT = os.path.join(_PKG_ROOT, "bin", "heif")


def _detect_arch():
    """Map uname -m to our bin/heif/<arch>/ layout."""
    m = platform.machine().lower()
    if m in ("x86_64", "amd64"):
        return "x86_64"
    if m in ("aarch64", "arm64", "armv8", "armv8l"):
        return "aarch64"
    if m.startswith("armv7"):
        return "armv7"
    return None


def _probe_cross_compiled_heif():
    """Check for heif-convert installed by spksrc cross-compilation."""
    binary = os.path.join(_PKG_ROOT, "bin", "heif-convert")
    lib_dir = os.path.join(_PKG_ROOT, "lib")
    plugin_dir = os.path.join(lib_dir, "libheif", "plugins")
    if os.path.isfile(binary) and not os.access(binary, os.X_OK):
        try:
            os.chmod(binary, 0o755)
        except OSError:
            pass
    if os.path.isfile(binary) and os.access(binary, os.X_OK):
        return {
            "cmd": "heif-convert",
            "binary": binary,
            "lib_dir": lib_dir if os.path.isdir(lib_dir) else None,
            "plugin_dir": plugin_dir if os.path.isdir(plugin_dir) else None,
            "source": "cross-compiled",
        }
    return None


def _probe_bundled_heif():
    """Check for legacy bundled per-architecture heif-convert."""
    arch = _detect_arch()
    if not arch:
        return None
    archdir = os.path.join(_BIN_ROOT, arch)
    binary = os.path.join(archdir, "heif-convert")
    lib_dir = os.path.join(archdir, "lib")
    plugin_dir = os.path.join(lib_dir, "libheif", "plugins")
    if os.path.isfile(binary) and not os.access(binary, os.X_OK):
        try:
            os.chmod(binary, 0o755)
        except OSError:
            pass
    if os.path.isfile(binary) and os.access(binary, os.X_OK):
        return {
            "cmd": "heif-convert",
            "binary": binary,
            "lib_dir": lib_dir if os.path.isdir(lib_dir) else None,
            "plugin_dir": plugin_dir if os.path.isdir(plugin_dir) else None,
            "source": "bundled",
        }
    return None


def _probe_magick(path, source):
    if os.path.isfile(path) and os.access(path, os.X_OK):
        lib = os.path.join(os.path.dirname(os.path.dirname(path)), "lib")
        return {
            "cmd": "convert",
            "binary": path,
            "lib_dir": lib if os.path.isdir(lib) else None,
            "plugin_dir": None,
            "source": source,
        }
    return None


def _probe_backends():
    b = _probe_cross_compiled_heif()
    if b:
        return b
    b = _probe_bundled_heif()
    if b:
        return b
    b = _probe_magick("/var/packages/imagemagick/target/bin/convert", "synocommunity")
    if b:
        return b
    b = _probe_magick("/var/packages/CodecPack/target/usr/bin/convert", "codecpack")
    if b:
        return b
    p = shutil.which("convert")
    if p:
        try:
            r = subprocess.run([p, "-list", "delegate"], capture_output=True, text=True, timeout=5)
            if "heif" not in r.stdout.lower() and "heic" not in r.stdout.lower():
                LOGGER.info("System convert at %s has no HEIC delegate, skipping", p)
                return None
        except Exception:
            pass
        return {"cmd": "convert", "binary": p, "lib_dir": None, "plugin_dir": None, "source": "system"}
    return None


_BACKEND = _probe_backends()
_PILLOW_OK = False
try:
    from PIL import Image  # noqa: F401
    import pillow_heif
    pillow_heif.register_heif_opener()
    _PILLOW_OK = True
except Exception:
    _PILLOW_OK = False

if _BACKEND and _PILLOW_OK:
    LOGGER.info("HEIC converter: %s (%s) at %s, Pillow fallback available",
                _BACKEND["cmd"], _BACKEND["source"], _BACKEND["binary"])
elif _BACKEND:
    LOGGER.info("HEIC converter: %s (%s) at %s", _BACKEND["cmd"], _BACKEND["source"], _BACKEND["binary"])
elif _PILLOW_OK:
    LOGGER.info("HEIC converter: Pillow + pillow-heif")
else:
    LOGGER.warning("HEIC converter: no backend available — HEIC files will stay as HEIC")


def backend_info():
    """Return a dict describing the active backend, for UI/status pages."""
    if _BACKEND:
        return {
            "available": True,
            "backend": _BACKEND["cmd"],
            "source": _BACKEND["source"],
            "binary": _BACKEND["binary"],
        }
    if _PILLOW_OK:
        return {"available": True, "backend": "pillow", "source": "vendored", "binary": None}
    return {"available": False, "backend": None, "source": None, "binary": None}


def is_heic(filename):
    ext = os.path.splitext(filename)[1].lower()
    return ext in (".heic", ".heif")


def can_convert():
    return _BACKEND is not None or _PILLOW_OK


def has_more_images(heic_path):
    """Does the file hold other full images besides the main one? They are
    not in the JPG."""
    found = heif_images.main_image(heic_path)
    return bool(found and found[1] > 1)


def _numbered(jpg_path):
    """{number: path} of the files heif-convert writes instead of jpg_path
    ("a.jpg" -> "a-1.jpg", "a-2.jpg") if a HEIC holds several images."""
    folder, name = os.path.split(jpg_path)
    stem, ext = os.path.splitext(name)
    pattern = re.compile(re.escape(stem) + r"-(\d+)" + re.escape(ext))
    found = {}
    for entry in os.listdir(folder or "."):
        m = pattern.fullmatch(entry)
        if m:
            found[int(m.group(1))] = os.path.join(folder, entry)
    return found


def _remove_numbered(jpg_path):
    try:
        for path in _numbered(jpg_path).values():
            os.remove(path)
    except OSError as e:
        LOGGER.warning("Could not remove a temporary file of %s: %s", jpg_path, e)


def _keep_main_image(heic_path, jpg_path):
    """Several images were written: the main one becomes jpg_path. False if
    it is not certain which one that is."""
    numbered = _numbered(jpg_path)
    main = heif_images.main_image(heic_path)
    if not main or sorted(numbered) != list(range(1, main[1] + 1)):
        return False
    os.replace(numbered[main[0]], jpg_path)
    LOGGER.info("%s holds %d images, the JPG shows the main one", heic_path, main[1])
    return True


def convert_to_jpg(heic_path, jpg_path=None, quality=85, mtime=None):
    """Convert HEIC to JPG. Returns output path on success, None on failure.

    If the HEIC holds several images, the JPG shows the main one.

    The JPG is written under a hidden name and gets its date (mtime,
    seconds) before it is renamed: Synology Photos may read it the moment
    it appears, and its shared space never picks up a later change (#4).
    """
    if not can_convert():
        return None

    if jpg_path is None:
        jpg_path = os.path.splitext(heic_path)[0] + ".jpg"
    folder, name = os.path.split(jpg_path)
    tmp_path = os.path.join(folder, "." + name + ".icloudsync-tmp.jpg")
    for p in (tmp_path, jpg_path):
        if os.path.islink(p):
            os.remove(p)  # converters would write through a link
    # Only then numbered files are written, and the folder has to be searched
    several = heif_images.main_image(heic_path) != (1, 1)
    if several:
        _remove_numbered(tmp_path)  # leftovers, and links like above

    result = None
    if _BACKEND:
        result = _convert_cli(heic_path, tmp_path, quality)
        if not result and _PILLOW_OK:
            LOGGER.info("CLI backend failed, falling back to Pillow for %s", heic_path)
            result = _convert_pillow(heic_path, tmp_path, quality)
    elif _PILLOW_OK:
        result = _convert_pillow(heic_path, tmp_path, quality)
    if several or not result:
        _remove_numbered(tmp_path)
    if not result:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return None
    if mtime:
        try:
            os.utime(tmp_path, (mtime, mtime))
        except OSError:
            pass  # the caller sets the date again
    try:
        os.replace(tmp_path, jpg_path)
    except OSError as e:
        LOGGER.error("Could not save %s: %s", jpg_path, e)
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return None
    return jpg_path


def _convert_cli(heic_path, jpg_path, quality):
    env = os.environ.copy()
    if _BACKEND.get("lib_dir"):
        existing = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = _BACKEND["lib_dir"] + (":" + existing if existing else "")
    if _BACKEND.get("plugin_dir"):
        env["LIBHEIF_PLUGIN_PATH"] = _BACKEND["plugin_dir"]

    if _BACKEND["cmd"] == "heif-convert":
        # heif-convert syntax: heif-convert [-q N] input output
        cmd = [_BACKEND["binary"], "-q", str(quality), heic_path, jpg_path]
    else:
        # ImageMagick convert syntax: convert input -quality N output
        cmd = [_BACKEND["binary"], heic_path, "-quality", str(quality), jpg_path]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180, env=env)
        if result.returncode == 0 and (os.path.isfile(jpg_path)
                                       or _BACKEND["cmd"] == "heif-convert"
                                       and _keep_main_image(heic_path, jpg_path)):
            fs_mode.ensure_readable(jpg_path)
            LOGGER.info("Converted %s -> %s (%s/%s)", heic_path, jpg_path,
                        _BACKEND["cmd"], _BACKEND["source"])
            return jpg_path
        LOGGER.error("%s failed for %s: %s", _BACKEND["cmd"], heic_path, (result.stderr or "").strip())
        return None
    except subprocess.TimeoutExpired:
        LOGGER.error("%s timed out for %s", _BACKEND["cmd"], heic_path)
        return None
    except Exception as e:
        LOGGER.error("%s error for %s: %s", _BACKEND["cmd"], heic_path, e)
        return None


def _convert_pillow(heic_path, jpg_path, quality):
    try:
        from PIL import Image
        img = Image.open(heic_path)
        exif = img.info.get("exif", b"")
        if exif:
            img.save(jpg_path, "JPEG", quality=quality, exif=exif)
        else:
            img.save(jpg_path, "JPEG", quality=quality)
        fs_mode.ensure_readable(jpg_path)
        LOGGER.info("Converted %s -> %s (Pillow)", heic_path, jpg_path)
        return jpg_path
    except Exception as e:
        LOGGER.error("Pillow conversion failed for %s: %s", heic_path, e)
        return None

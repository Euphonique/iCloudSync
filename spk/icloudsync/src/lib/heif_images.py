"""
Which images a HEIC file holds, and which of them is the main one.

A HEIC can hold several full images. heif-convert then writes one numbered
file per image and does not say which is the main one. This reads it from
the file's index (the "meta" box, ISO/IEC 23008-12), without decoding anything.
"""
import os
import struct

_MAX_INDEX = 16 * 1024 * 1024  # real ones have a few KB
_IMAGE_TYPES = {b"hvc1", b"av01", b"avc1", b"vvc1", b"jpeg", b"j2k1", b"lhv1", b"unci",
                b"grid", b"iovl", b"iden"}


def main_image(path):
    """(number, count): the main image's number among the full images of the
    file, counted from 1 like heif-convert does. None if that is not clear."""
    try:
        with open(path, "rb") as f:
            index = _read_index(f)
        if index is None:
            return None
        main, images = _images(index)
        return (images.index(main) + 1, len(images)) if main in images else None
    except (OSError, struct.error, IndexError):
        return None


def _read_index(f):
    """Content of the file's "meta" box, None if there is none."""
    end = f.seek(0, os.SEEK_END)
    pos = 0
    while pos + 8 <= end:
        f.seek(pos)
        size, kind = struct.unpack(">I4s", f.read(8))
        header = 8
        if size == 1:
            size, header = struct.unpack(">Q", f.read(8))[0], 16
        elif size == 0:
            size = end - pos
        if size < header:
            return None
        if kind == b"meta":
            return f.read(size - header) if size <= _MAX_INDEX else None
        pos += size
    return None


def _boxes(data, pos):
    """(type, content) of the boxes in data from pos on."""
    while pos + 8 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, pos)
        if size < 8 or pos + size > len(data):
            raise struct.error("broken box")
        yield kind, data[pos + 8:pos + size]
        pos += size


def _images(index):
    """(id of the main image, sorted ids of all full images).

    Same rules as libheif, whose order is the one by id: hidden images (the
    tiles of a large one), thumbnails and auxiliary images (depth, HDR gain
    map) do not count.
    """
    main, images, attached = None, set(), set()
    for kind, box in _boxes(index, 4):
        version = box[0] if box else 0
        if kind == b"pitm":
            main = struct.unpack_from(">I" if version else ">H", box, 4)[0]
        elif kind == b"iinf":
            for entry, item in _boxes(box, 8 if version else 6):
                if entry != b"infe" or item[0] < 2:
                    continue
                item_id, _, item_type = struct.unpack_from(">IH4s" if item[0] > 2 else ">HH4s", item, 4)
                if item_type in _IMAGE_TYPES and not item[3] & 1:
                    images.add(item_id)
        elif kind == b"iref":
            for reference, item in _boxes(box, 4):
                if reference in (b"thmb", b"auxl"):
                    attached.add(struct.unpack_from(">I" if version else ">H", item)[0])
    return main, sorted(images - attached)

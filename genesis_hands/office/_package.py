"""Bounded, deterministic ZIP and XML operations for the office templates."""

from io import BytesIO
from pathlib import PurePosixPath
import re
import stat
from xml.etree import ElementTree
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo
from zlib import error as CompressionError


MAX_DOCUMENT = 2 * 1024 * 1024
MAX_PART_BYTES = 1024 * 1024
PART_NAME = re.compile(r"[a-zA-Z0-9_.\[\]/-]+\Z")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pack(parts):
    with BytesIO() as output:
        with ZipFile(output, "w") as archive:
            for name, body in sorted(parts.items()):
                info = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.external_attr = 0o100644 << 16
                archive.writestr(info, body, compress_type=ZIP_DEFLATED)
        return output.getvalue()


def unpack(body):
    require(type(body) is bytes and 0 < len(body) <= MAX_DOCUMENT, "Invalid office package size")
    try:
        with ZipFile(BytesIO(body)) as archive:
            entries = archive.infolist()
            require(0 < len(entries) <= 50 and sum(info.file_size for info in entries) <= 4 * MAX_PART_BYTES,
                    "Office package limits exceeded")
            parts = {}
            for item in entries:
                name = item.filename
                path = PurePosixPath(name)
                require(not item.is_dir() and not path.is_absolute() and ".." not in path.parts
                        and path.as_posix() == name and PART_NAME.fullmatch(name) and name not in parts
                        and item.file_size <= MAX_PART_BYTES and item.flag_bits & 1 == 0
                        and item.compress_type in (ZIP_STORED, ZIP_DEFLATED)
                        and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG),
                        "Unsupported office package member")
                parts[name] = archive.read(item)
            return parts
    except (BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, CompressionError) as error:
        raise ValueError("Invalid office package") from error


def parse(body):
    upper = body.upper()
    require(b"<!DOCTYPE" not in upper and b"<!ENTITY" not in upper, "XML declarations are forbidden")
    try:
        return ElementTree.fromstring(body)
    except ElementTree.ParseError as error:
        raise ValueError("Invalid office XML") from error


def replace_once(body, old, new):
    require(body.count(old) == 1, "Expected exact workbook cell or cache is absent")
    return body.replace(old, new, 1)

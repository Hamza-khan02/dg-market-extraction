"""Safe reading of tender ZIP archives.

Nothing is extracted to disk: the wanted member is read into memory. Archives are
checked before any member is read:

* member names must stay inside the archive (no absolute paths, no ``..``)
* total uncompressed size and compression ratio are capped (zip-bomb guard)
* encrypted archives are rejected
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path, PurePosixPath

MAX_TOTAL_UNCOMPRESSED = 300 * 1024 * 1024
MAX_MEMBER = 60 * 1024 * 1024
MAX_RATIO = 200
MAX_MEMBERS = 2000

_SPREADSHEET = re.compile(r"\.(xls|xlsx|xlsm)$", re.I)


class UnsafeArchive(Exception):
    pass


def _is_safe_name(name: str) -> bool:
    if not name or name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name):
        return False
    parts = PurePosixPath(name.replace("\\", "/")).parts
    return ".." not in parts


def check_archive(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    infos = archive.infolist()
    if len(infos) > MAX_MEMBERS:
        raise UnsafeArchive(f"too many members ({len(infos)})")
    total = 0
    for info in infos:
        if not _is_safe_name(info.filename):
            raise UnsafeArchive(f"unsafe member path: {info.filename!r}")
        if info.flag_bits & 0x1:
            raise UnsafeArchive("archive is password-protected")
        total += info.file_size
        if info.compress_size and info.file_size / info.compress_size > MAX_RATIO and info.file_size > 1024 * 1024:
            raise UnsafeArchive(f"suspicious compression ratio in {info.filename!r}")
    if total > MAX_TOTAL_UNCOMPRESSED:
        raise UnsafeArchive(f"uncompressed size {total} exceeds limit")
    return infos


def find_boq_member(infos: list[zipfile.ZipInfo]) -> zipfile.ZipInfo | None:
    """The BOQ workbook: a spreadsheet whose name contains "boq", else the only spreadsheet."""
    sheets = [i for i in infos if not i.is_dir() and _SPREADSHEET.search(i.filename)]
    named = [i for i in sheets if "boq" in PurePosixPath(i.filename).name.lower()]
    if named:
        return named[0]
    return sheets[0] if len(sheets) == 1 else None


def read_boq_bytes(path: str | Path) -> tuple[str, bytes]:
    """(member name, content) of the BOQ workbook inside the archive.

    Raises ``UnsafeArchive`` for a dangerous archive, ``FileNotFoundError`` when the
    archive holds no BOQ workbook, ``zipfile.BadZipFile`` for a corrupt file.
    """
    with zipfile.ZipFile(path) as archive:
        infos = check_archive(archive)
        member = find_boq_member(infos)
        if member is None:
            raise FileNotFoundError("no BOQ workbook in archive: " + ", ".join(i.filename for i in infos[:10]))
        if member.file_size > MAX_MEMBER:
            raise UnsafeArchive(f"BOQ workbook too large ({member.file_size} bytes)")
        return member.filename, archive.read(member)

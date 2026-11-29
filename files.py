"""Helpers for saving received files safely."""

from pathlib import Path

from .protocol import clean_text

MAX_FILENAME_BYTES = 150

# Windows does not allow files with these names, with or without an extension.
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"}
WINDOWS_RESERVED |= {f"COM{n}" for n in range(1, 10)}
WINDOWS_RESERVED |= {f"LPT{n}" for n in range(1, 10)}


def safe_filename(name):
    """Turn a file name sent by the other computer into one that is safe to create.

    The result never contains a folder, so a file cannot be written outside the
    download folder, and it is valid on both Windows and Linux.
    """
    name = clean_text(name, 1000)
    name = name.replace("\\", "/").split("/")[-1]
    for character in '<>:"|?*':
        name = name.replace(character, "_")
    name = name.strip(" .")  # also stops hidden files such as ".bashrc"

    suffix = Path(name).suffix[:20]
    stem = name[: len(name) - len(suffix)]
    while stem and len((stem + suffix).encode("utf-8")) > MAX_FILENAME_BYTES:
        stem = stem[:-1]
    name = (stem + suffix).strip(" .")

    if not name:
        return "file"
    if name.split(".")[0].rstrip().upper() in WINDOWS_RESERVED:
        return "_" + name
    return name


def create_unique(folder, name):
    """Create a new empty file without ever replacing an existing one.

    If "photo.jpg" is taken, this creates "photo (1).jpg", and so on.
    """
    stem = Path(name).stem
    suffix = Path(name).suffix
    number = 0
    while True:
        candidate = folder / name
        if number:
            candidate = folder / f"{stem} ({number}){suffix}"
        if not candidate.exists():
            try:
                candidate.touch(exist_ok=False)
                return candidate
            except FileExistsError:
                pass  # someone else created it just now
        number += 1


def format_size(count):
    """Turn a number of bytes into text such as '3.4 MB'."""
    if count < 1024:
        count = int(count)
        return "1 byte" if count == 1 else f"{count} bytes"
    size = float(count)
    for unit in ("KB", "MB", "GB", "TB"):
        size /= 1024
        if size < 1024:
            break
    return f"{size:.1f} {unit}"

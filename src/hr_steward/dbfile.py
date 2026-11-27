"""One check shared by the code that creates SQLite files: never replace something else."""

from pathlib import Path

SQLITE_MAGIC = b"SQLite format 3\x00"


def is_folder(path: Path) -> bool:
    return path.is_dir()


def holds_something_else(path: Path) -> bool:
    """True when `path` is a non-empty file that is not a SQLite database."""
    if not path.is_file() or path.stat().st_size == 0:
        return False
    with path.open("rb") as handle:
        return handle.read(len(SQLITE_MAGIC)) != SQLITE_MAGIC

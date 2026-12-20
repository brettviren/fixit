"""Manage fixit-owned marked blocks in text files (shell rc files etc.)."""

from __future__ import annotations

from pathlib import Path


def markers(tag: str, comment: str = "#") -> tuple[str, str]:
    return f"{comment} fixit:begin {tag}", f"{comment} fixit:end {tag}"


def _span(lines: list[str], tag: str, comment: str) -> tuple[int, int] | None:
    begin, end = markers(tag, comment)
    if begin not in lines:
        return None
    i = lines.index(begin)
    j = lines.index(end, i) + 1 if end in lines[i:] else len(lines)
    return i, j


def get_block(path: Path, tag: str, comment: str = "#") -> list[str] | None:
    """Lines inside the block ``tag`` of ``path``, or None if absent."""
    path = Path(path)
    if not path.exists():
        return None
    lines = path.read_text().splitlines()
    span = _span(lines, tag, comment)
    if span is None:
        return None
    return lines[span[0] + 1:span[1] - 1]


def set_block(path: Path, tag: str, body: list[str], comment: str = "#") -> bool:
    """Insert or replace block ``tag``.  Returns True if ``path`` existed before."""
    path = Path(path)
    existed = path.exists()
    lines = path.read_text().splitlines() if existed else []
    begin, end = markers(tag, comment)
    block = [begin, *body, end]
    span = _span(lines, tag, comment)
    if span is None:
        lines += block
    else:
        lines[span[0]:span[1]] = block
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    return existed


def remove_block(path: Path, tag: str, comment: str = "#",
                 delete_if_empty: bool = False) -> bool:
    """Remove block ``tag``; optionally delete the file if nothing else is left."""
    path = Path(path)
    if not path.exists():
        return False
    lines = path.read_text().splitlines()
    span = _span(lines, tag, comment)
    if span is None:
        return False
    del lines[span[0]:span[1]]
    if delete_if_empty and not "".join(lines).strip():
        path.unlink()
    else:
        path.write_text("\n".join(lines) + ("\n" if lines else ""))
    return True

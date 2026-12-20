"""Read and write Mozilla's ``mozlz4`` files (e.g. ``search.json.mozlz4``).

The format is the magic ``b"mozLz40\\0"``, the uncompressed size as a 4-byte
little-endian integer, then one LZ4 *block*.  Pure Python, no dependencies.
Writing emits a valid literal-only LZ4 block: it is not compressed, which the
browser accepts and recompresses on its next save.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

MAGIC = b"mozLz40\0"


def lz4_block_decompress(src: bytes, size: int) -> bytes:
    out = bytearray()
    i, n = 0, len(src)
    while i < n:
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        out += src[i:i + lit]
        i += lit
        if i >= n:
            break
        offset = src[i] | (src[i + 1] << 8)
        i += 2
        if offset == 0:
            raise ValueError("bad lz4 offset")
        mlen = token & 15
        if mlen == 15:
            while True:
                b = src[i]
                i += 1
                mlen += b
                if b != 255:
                    break
        mlen += 4
        start = len(out) - offset
        if start < 0:
            raise ValueError("bad lz4 offset")
        for k in range(mlen):  # may overlap, so copy bytewise
            out.append(out[start + k])
    if len(out) != size:
        raise ValueError(f"lz4 size mismatch: {len(out)} != {size}")
    return bytes(out)


def lz4_block_store(data: bytes) -> bytes:
    """Encode ``data`` as a single literal-only LZ4 sequence."""
    n = len(data)
    if n < 15:
        return bytes([n << 4]) + data
    out = bytearray([0xF0])
    rest = n - 15
    while rest >= 255:
        out.append(255)
        rest -= 255
    out.append(rest)
    return bytes(out) + data


def read(path: Path) -> bytes:
    raw = Path(path).read_bytes()
    if raw[:8] != MAGIC:
        raise ValueError(f"{path}: not a mozlz4 file")
    (size,) = struct.unpack("<I", raw[8:12])
    return lz4_block_decompress(raw[12:], size)


def write(path: Path, data: bytes) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".fixit-tmp")
    tmp.write_bytes(MAGIC + struct.pack("<I", len(data)) + lz4_block_store(data))
    tmp.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(read(path))


def write_json(path: Path, obj: Any) -> None:
    write(path, json.dumps(obj, separators=(",", ":")).encode())

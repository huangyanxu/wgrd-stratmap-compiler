"""Eugen Systems `edat` v2 (.dat) archive reader and writer."""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path
from typing import Dict, List, Tuple


class EdatArchive:
    """Read-only random-access view over an `edat` v2 archive."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.entries: Dict[str, Tuple[int, int, bytes]] = {}
        self._ci_map: Dict[str, str] = {}
        self._parse_index()

    def _parse_index(self) -> None:
        with self.path.open("rb") as f:
            hdr = f.read(65)
            if len(hdr) < 65 or hdr[:4] != b"edat":
                raise ValueError(f"Not an edat archive: {self.path}")
            version = struct.unpack_from("<I", hdr, 4)[0]
            if version != 2:
                raise ValueError(f"Unsupported edat version {version} in {self.path}")
            dir_off, dir_size, data_off = struct.unpack_from("<III", hdr, 25)
            f.seek(dir_off)
            dd = f.read(dir_size)

        def walk(pos: int, end: int, prefix: str) -> None:
            while pos < end:
                gs, nx = struct.unpack_from("<II", dd, pos)
                if gs == 0:
                    foff, fsz = struct.unpack_from("<QQ", dd, pos + 8)
                    csum = dd[pos + 24 : pos + 40]
                    s = pos + 40
                    e = dd.index(0, s)
                    full = prefix + dd[s:e].decode("latin1")
                    self.entries[full] = (data_off + foff, fsz, csum)
                    self._ci_map[full.lower()] = full
                    if nx == 0:
                        break
                    pos += nx
                else:
                    s = pos + 8
                    e = dd.index(0, s)
                    cend = end if nx == 0 else pos + nx
                    walk(pos + gs, cend, prefix + dd[s:e].decode("latin1"))
                    if nx == 0:
                        break
                    pos += nx

        walk(0, dir_size, "")

    def list_files(self) -> List[str]:
        return sorted(self.entries.keys(), key=str.lower)

    def has_file(self, inner_path: str) -> bool:
        return inner_path.replace("/", "\\").lower() in self._ci_map

    def read_file(self, inner_path: str) -> bytes:
        key = self._ci_map[inner_path.replace("/", "\\").lower()]
        off, sz, _ = self.entries[key]
        with self.path.open("rb") as f:
            f.seek(off)
            return f.read(sz)

    def read_all(self) -> Dict[str, bytes]:
        out: Dict[str, bytes] = {}
        with self.path.open("rb") as f:
            for k, (off, sz, _) in self.entries.items():
                f.seek(off)
                out[k] = f.read(sz)
        return out


def read_edat(path: str | Path) -> Dict[str, bytes]:
    """Load all files from an `edat` v2 archive into memory."""
    return EdatArchive(path).read_all()


def write_edat(files: Dict[str, bytes], out_path: str | Path, align: int = 8192) -> Path:
    """Pack a mapping of `{relative_path: bytes}` into an `edat` v2 archive."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    root: dict = {}
    for raw_name in sorted(files.keys(), key=str.lower):
        norm = raw_name.replace("/", "\\").lstrip("\\")
        parts = norm.split("\\")
        cur = root
        for d in parts[:-1]:
            cur = cur.setdefault(d + "\\", {})
        cur[parts[-1]] = files[raw_name]

    data_chunks: List[bytes] = []
    cur_off = 0
    file_meta: Dict[str, Tuple[int, int, bytes]] = {}

    def assign(node: dict, prefix: str) -> None:
        nonlocal cur_off
        for k in sorted(node.keys(), key=str.lower):
            v = node[k]
            if isinstance(v, dict):
                assign(v, prefix + k)
            else:
                file_meta[prefix + k] = (cur_off, len(v), hashlib.md5(v).digest())
                data_chunks.append(v)
                pad = (4 - (len(v) % 4)) % 4
                if pad:
                    data_chunks.append(b"\x00" * pad)
                cur_off += len(v) + pad

    assign(root, "")

    def build_dir(node: dict, prefix: str) -> bytes:
        items: List[bytes] = []
        keys = sorted(node.keys(), key=str.lower)
        for idx, k in enumerate(keys):
            v = node[k]
            is_last = idx == len(keys) - 1
            if isinstance(v, dict):
                child = build_dir(v, prefix + k)
                nb = k.encode("latin1") + b"\x00"
                hdr_sz = 8 + len(nb)
                pad = hdr_sz & 1
                gs = hdr_sz + pad
                total = gs + len(child)
                nx = 0 if is_last else total
                items.append(struct.pack("<II", gs, nx) + nb + b"\x00" * pad + child)
            else:
                foff, fsz, csum = file_meta[prefix + k]
                nb = k.encode("latin1") + b"\x00"
                rec_len = 40 + len(nb)
                pad = rec_len & 1
                total = rec_len + pad
                nx = 0 if is_last else total
                items.append(
                    struct.pack("<IIQQ", 0, nx, foff, fsz) + csum + nb + b"\x00" * pad
                )
        return b"".join(items)

    dir_bytes = build_dir(root, "")
    dir_off = align
    data_off = ((dir_off + len(dir_bytes) + align - 1) // align) * align
    payload = b"".join(data_chunks)

    hdr = bytearray(65)
    hdr[0:4] = b"edat"
    struct.pack_into("<I", hdr, 4, 2)
    struct.pack_into("<I", hdr, 8, 1)
    struct.pack_into("<I", hdr, 25, dir_off)
    struct.pack_into("<I", hdr, 29, len(dir_bytes))
    struct.pack_into("<I", hdr, 33, data_off)
    struct.pack_into("<I", hdr, 37, len(payload))
    struct.pack_into("<I", hdr, 41, align)
    hdr[49:65] = hashlib.md5(dir_bytes).digest()

    with out.open("wb") as f:
        f.write(hdr)
        f.write(b"\x00" * (dir_off - len(hdr)))
        f.write(dir_bytes)
        f.write(b"\x00" * (data_off - dir_off - len(dir_bytes)))
        f.write(payload)
    return out

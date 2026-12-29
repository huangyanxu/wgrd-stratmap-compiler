"""Eugen Systems `TRAD` (.dic) localisation string table reader and writer."""
from __future__ import annotations

import hashlib
import struct
from typing import Dict, List, Tuple


def hash_token(token: str) -> bytes:
    """Compute an 8-byte deterministic hash for custom localisation tokens."""
    return hashlib.md5(token.encode("utf-8")).digest()[:8]


def read_dic(data: bytes) -> List[Tuple[bytes, str]]:
    """Parse a `TRAD` .dic binary into an ordered list of `(hash8, text)` pairs."""
    if len(data) < 8 or data[:4] != b"TRAD":
        raise ValueError("Not a TRAD localisation dictionary")
    cnt = struct.unpack_from("<I", data, 4)[0]
    out: List[Tuple[bytes, str]] = []
    p = 8
    for _ in range(cnt):
        h = data[p : p + 8]
        off, char_len = struct.unpack_from("<II", data, p + 8)
        p += 16
        text = data[off : off + char_len * 2].decode("utf-16-le")
        out.append((h, text))
    return out


def write_dic(entries: List[Tuple[bytes, str]]) -> bytes:
    """Serialize `(hash8, text)` entries into a byte-exact `TRAD` .dic binary."""
    hdr = bytearray(b"TRAD" + struct.pack("<I", len(entries)))
    str_base = 8 + len(entries) * 16
    str_blob = bytearray()
    for h, text in entries:
        if len(h) != 8:
            raise ValueError(f"Localisation hash must be 8 bytes, got {len(h)}")
        encoded = text.encode("utf-16-le")
        hdr.extend(h + struct.pack("<II", str_base + len(str_blob), len(text)))
        str_blob.extend(encoded)
    return bytes(hdr) + bytes(str_blob)


def dic_to_map(data: bytes) -> Dict[str, str]:
    """Convenience helper returning `{hex_hash: text}`."""
    return {h.hex(): s for h, s in read_dic(data)}

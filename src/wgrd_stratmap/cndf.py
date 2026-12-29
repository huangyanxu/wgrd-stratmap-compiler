"""Eugen Systems `EUG0/CNDF` (.ndfbin) reader and container writer."""
from __future__ import annotations

import struct
import zlib
from typing import Any, Dict, List, Tuple


def decompress_cndf(data: bytes) -> bytes:
    """Return uncompressed EUG0/CNDF payload (handles raw-deflate without Adler32 trailer)."""
    if data[:4] != b"EUG0" or data[8:12] != b"CNDF":
        raise ValueError("Not an EUG0/CNDF stream")
    flags = struct.unpack_from("<I", data, 12)[0]
    if not (flags & 0x80):
        return data
    # Compressed CNDF starts with u32 uncomp_sz @ 40, zlib hdr (78 DA) @ 44, raw deflate @ 46
    raw = zlib.decompressobj(-15).decompress(data[46:])
    # Reconstruct 40-byte uncompressed header + decompressed body
    toc_off, hdr_sz, _ = struct.unpack_from("<QQQ", data, 16)
    new_hdr = (
        b"EUG0"
        + struct.pack("<I", 0)
        + b"CNDF"
        + struct.pack("<IQQQ", flags & ~0x80, toc_off, hdr_sz, hdr_sz + len(raw))
    )
    return new_hdr + raw


def read_cndf_chunks(data: bytes) -> List[Tuple[bytes, int, bytes]]:
    """Read ordered list of `(tag, flags, payload)` chunks from an EUG0/CNDF binary."""
    raw = decompress_cndf(data)
    toc_off = struct.unpack_from("<Q", raw, 16)[0]
    if raw[toc_off : toc_off + 4] != b"TOC0":
        raise ValueError(f"Expected TOC0 at 0x{toc_off:X}")
    cnt = struct.unpack_from("<I", raw, toc_off + 4)[0]
    chunks: List[Tuple[bytes, int, bytes]] = []
    p = toc_off + 8
    for _ in range(cnt):
        tag = raw[p : p + 4]
        flg = struct.unpack_from("<I", raw, p + 4)[0]
        coff, csz = struct.unpack_from("<QQ", raw, p + 8)
        chunks.append((tag, flg, raw[coff : coff + csz]))
        p += 24
    return chunks


def write_cndf_chunks(chunks: List[Tuple[bytes, int, bytes]], flags: int = 0) -> bytes:
    """Serialize ordered `(tag, flags, payload)` chunks into an uncompressed EUG0/CNDF binary."""
    body = bytearray()
    recs: List[Tuple[bytes, int, int, int]] = []
    for tag, flg, payload in chunks:
        if len(tag) != 4:
            raise ValueError(f"Chunk tag must be 4 bytes, got {tag!r}")
        coff = 40 + len(body)
        body.extend(payload)
        recs.append((tag, flg, coff, len(payload)))
    toc_off = 40 + len(body)
    toc = bytearray(b"TOC0" + struct.pack("<I", len(recs)))
    for tag, flg, coff, csz in recs:
        toc.extend(tag + struct.pack("<IQQ", flg, coff, csz))
    total = toc_off + len(toc)
    hdr = b"EUG0" + struct.pack("<I", 0) + b"CNDF" + struct.pack("<IQQQ", flags, toc_off, 40, total)
    return hdr + bytes(body) + bytes(toc)


class CndfDocument:
    """High-level read-only parser for EUG0/CNDF objects, classes, strings, and IMPR paths."""

    def __init__(self, data: bytes) -> None:
        raw_chunks = read_cndf_chunks(data)
        self.chunks: Dict[str, bytes] = {t.decode("latin1"): b for t, _, b in raw_chunks}
        self.classes = self._read_str_list(self.chunks.get("CLAS", b""))
        self.props = self._read_props(self.chunks.get("PROP", b""))
        self.strings = self._read_str_list(self.chunks.get("STRG", b""))
        self.trans = self._read_str_list(self.chunks.get("TRAN", b""))
        self.imports = self._parse_impr(self.chunks.get("IMPR", b""))
        self.objects = self._parse_objects()

    @staticmethod
    def _read_str_list(buf: bytes) -> List[str]:
        i = 0
        out: List[str] = []
        while i < len(buf):
            n = struct.unpack_from("<I", buf, i)[0]
            i += 4
            out.append(buf[i : i + n].decode("latin1"))
            i += n
        return out

    @staticmethod
    def _read_props(buf: bytes) -> List[Tuple[str, int]]:
        i = 0
        out: List[Tuple[str, int]] = []
        while i < len(buf):
            n = struct.unpack_from("<I", buf, i)[0]
            i += 4
            s = buf[i : i + n].decode("latin1")
            i += n
            cid = struct.unpack_from("<I", buf, i)[0]
            i += 4
            out.append((s, cid))
        return out

    def _parse_impr(self, buf: bytes) -> Dict[int, str]:
        if not buf:
            return {}
        out: Dict[int, str] = {}

        def walk(off: int, prefix: str) -> None:
            if off + 12 > len(buf):
                return
            tran_id, imp_id, n_ch = struct.unpack_from("<III", buf, off)
            seg = self.trans[tran_id] if tran_id < len(self.trans) else ""
            path = f"{prefix}/{seg}" if (prefix and seg) else (prefix or seg)
            if imp_id != 0xFFFFFFFF:
                out[imp_id] = path
            for k in range(n_ch):
                rel = struct.unpack_from("<I", buf, off + 12 + k * 4)[0]
                walk(off + 12 + rel, path)

        walk(0, "")
        return out

    def _read_val(self, b: bytes, p: int, t: int) -> Tuple[Any, int]:
        if t == 0:
            return bool(b[p]), p + 1
        if t == 1:
            return b[p], p + 1
        if t == 2:
            return struct.unpack_from("<i", b, p)[0], p + 4
        if t == 3:
            return struct.unpack_from("<I", b, p)[0], p + 4
        if t == 5:
            return struct.unpack_from("<f", b, p)[0], p + 4
        if t == 6:
            return struct.unpack_from("<d", b, p)[0], p + 8
        if t in (7, 28):
            idx = struct.unpack_from("<I", b, p)[0]
            return (self.strings[idx] if idx < len(self.strings) else f"<STRG#{idx}>"), p + 4
        if t == 8:
            n = struct.unpack_from("<I", b, p)[0]
            return b[p + 4 : p + 4 + n].decode("utf-16-le", errors="replace"), p + 4 + n
        if t == 9:
            tag = struct.unpack_from("<I", b, p)[0]
            if tag == 0xFFFFFFFF:
                return None, p + 4
            if tag == 0xBBBBBBBB:
                oid, cid = struct.unpack_from("<II", b, p + 4)
                return ("OBJ", oid, cid), p + 12
            if tag == 0xAAAAAAAA:
                imp_id = struct.unpack_from("<I", b, p + 4)[0]
                return ("IMP", self.imports.get(imp_id, f"<IMPR#{imp_id}>")), p + 8
            return ("REF", tag), p + 4
        if t == 10:
            return struct.unpack_from("<ff", b, p), p + 8
        if t == 11:
            return struct.unpack_from("<fff", b, p), p + 12
        if t == 12:
            return struct.unpack_from("<ffff", b, p), p + 16
        if t == 13:
            return b[p : p + 4], p + 4
        if t in (15, 16, 17, 18):
            cnt = struct.unpack_from("<I", b, p)[0]
            p += 4
            arr = []
            for _ in range(cnt):
                et = struct.unpack_from("<I", b, p)[0]
                p += 4
                v, p = self._read_val(b, p, et)
                arr.append(v)
            return arr, p
        if t == 20:
            n = struct.unpack_from("<I", b, p)[0]
            return b[p + 4 : p + 4 + n], p + 4 + n
        if t == 25:
            return struct.unpack_from("<h", b, p)[0], p + 2
        if t == 26:
            return struct.unpack_from(">4i", b, p), p + 16
        if t == 29:
            return b[p : p + 8], p + 8
        if t == 31:
            return struct.unpack_from("<ii", b, p), p + 8
        if t == 34:
            kt = struct.unpack_from("<I", b, p)[0]
            k, p = self._read_val(b, p + 4, kt)
            vt = struct.unpack_from("<I", b, p)[0]
            v, p = self._read_val(b, p + 4, vt)
            return (k, v), p
        raise ValueError(f"Unsupported CNDF property type {t} at offset 0x{p:X}")

    def _parse_objects(self) -> List[Dict[str, Any]]:
        obje = self.chunks.get("OBJE", b"")
        topo = self.chunks.get("TOPO", b"")
        if not obje:
            return []
        objs: List[Dict[str, Any]] = []
        p = 0
        oid = 0
        while p + 4 <= len(obje):
            cid = struct.unpack_from("<I", obje, p)[0]
            p += 4
            cls_name = self.classes[cid] if cid < len(self.classes) else f"<CLAS#{cid}>"
            fields: Dict[str, Any] = {}
            while p + 4 <= len(obje):
                pid = struct.unpack_from("<I", obje, p)[0]
                p += 4
                if pid == 0xABABABAB:
                    break
                t = struct.unpack_from("<I", obje, p)[0]
                p += 4
                val, p = self._read_val(obje, p, t)
                pname = self.props[pid][0] if pid < len(self.props) else f"prop_{pid}"
                fields[pname] = val
            objs.append({"id": oid, "class": cls_name, "fields": fields})
            oid += 1
        return objs

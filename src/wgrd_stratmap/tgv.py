"""Eugen Systems `TGV` v2 texture codec (`L16_LIN`, `DXT1_SRGB`, `DXT5_LIN`, `ZIPO` zlib)."""
from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass
from typing import List, Sequence, Tuple


@dataclass
class TgvTexture:
    width: int
    height: int
    img_width: int
    img_height: int
    pixel_format: str
    mips: List[bytes]
    compressed: bool = True


def _format_padded_offset(fmt_len: int) -> int:
    # Verified on L16_LIN (7->36), DXT5_LIN (8->36), and DXT1_SRGB (9->40): 4-byte aligned
    return 28 + ((fmt_len + 3) & ~3)


def read_tgv(data: bytes) -> TgvTexture:
    """Decode an Eugen Systems `TGV` v2 texture (including `ZIPO` compressed mips)."""
    ver, is_z, w, h, iw, ih, mip_cnt, flen = struct.unpack_from("<IIIIIIHH", data, 0)
    if ver != 2:
        raise ValueError(f"Unsupported TGV version {ver}")
    fmt = data[28 : 28 + flen].decode("latin1")
    p = _format_padded_offset(flen)
    p += 16  # 16-byte MD5 checksum
    offs = struct.unpack_from(f"<{mip_cnt}I", data, p)
    szs = struct.unpack_from(f"<{mip_cnt}I", data, p + mip_cnt * 4)

    mips: List[bytes] = []
    for off, sz in zip(offs, szs):
        chunk = data[off : off + sz]
        if is_z:
            if chunk[:4] != b"ZIPO":
                raise ValueError(f"Expected ZIPO mip header at 0x{off:X}, got {chunk[:4]!r}")
            uncomp_sz = struct.unpack_from("<I", chunk, 4)[0]
            d = zlib.decompressobj(15)
            raw = d.decompress(chunk[8:]) + d.flush()
            if len(raw) != uncomp_sz:
                raise ValueError(f"TGV mip decompressed {len(raw)} != {uncomp_sz}")
            mips.append(raw)
        else:
            mips.append(chunk)

    return TgvTexture(
        width=w,
        height=h,
        img_width=iw,
        img_height=ih,
        pixel_format=fmt,
        mips=mips,
        compressed=bool(is_z),
    )


def write_tgv(tex: TgvTexture) -> bytes:
    """Serialize a `TgvTexture` into an Eugen Systems `TGV` v2 binary."""
    fmt_b = tex.pixel_format.encode("latin1")
    flen = len(fmt_b)
    pad_len = ((flen + 3) & ~3) - flen
    mip_cnt = len(tex.mips)
    encoded_mips: List[bytes] = []
    for raw in tex.mips:
        if tex.compressed:
            co = zlib.compressobj(6, zlib.DEFLATED, 15)
            z = co.compress(raw) + co.flush(zlib.Z_SYNC_FLUSH)
            encoded_mips.append(b"ZIPO" + struct.pack("<I", len(raw)) + z)
        else:
            encoded_mips.append(raw)

    csum = hashlib.md5(tex.mips[0]).digest() if tex.mips else b"\x00" * 16
    hdr_end = 28 + flen + pad_len + 16 + mip_cnt * 8
    offs: List[int] = []
    szs: List[int] = []
    cur = hdr_end
    for em in encoded_mips:
        offs.append(cur)
        szs.append(len(em))
        cur += len(em)

    out = bytearray()
    out.extend(
        struct.pack(
            "<IIIIIIHH",
            2,
            1 if tex.compressed else 0,
            tex.width,
            tex.height,
            tex.img_width,
            tex.img_height,
            mip_cnt,
            flen,
        )
    )
    out.extend(fmt_b)
    if pad_len:
        out.extend(b"\x00" * pad_len)
    out.extend(csum)
    out.extend(struct.pack(f"<{mip_cnt}I", *offs))
    out.extend(struct.pack(f"<{mip_cnt}I", *szs))
    for em in encoded_mips:
        out.extend(em)
    return bytes(out)


def encode_solid_dxt1(width: int, height: int, rgb: Tuple[int, int, int]) -> bytes:
    """Fast pure-Python solid-color DXT1 block encoder (useful for test/placeholder tiles)."""
    r, g, b = rgb
    c565 = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
    block = struct.pack("<HHI", c565, c565, 0)
    bw = max(1, width // 4)
    bh = max(1, height // 4)
    return block * (bw * bh)


def encode_l16_heightfield(grid: Sequence[Sequence[int]]) -> bytes:
    """Encode a 2D uint16 height grid into an `L16_LIN` `TGV` v2 binary."""
    h = len(grid)
    w = len(grid[0])
    raw = bytearray(w * h * 2)
    off = 0
    for row in grid:
        for v in row:
            struct.pack_into("<H", raw, off, max(0, min(65535, int(v))))
            off += 2
    return write_tgv(
        TgvTexture(
            width=w,
            height=h,
            img_width=w,
            img_height=h,
            pixel_format="L16_LIN",
            mips=[bytes(raw)],
            compressed=True,
        )
    )

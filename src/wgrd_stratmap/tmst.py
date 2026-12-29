"""Eugen Systems `TMST` + `FAT0` terrain texture pyramid reader and writer."""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import List, Tuple

from .tgv import TgvTexture, encode_solid_dxt1, read_tgv, write_tgv


@dataclass
class TmstPyramid:
    grid_x: int
    grid_y: int
    max_lod: int
    chunk_id: int
    root_tgv: bytes
    fat_entries: List[List[bytes]]


def pack_fat0(items: List[bytes]) -> bytes:
    """Pack a list of sub-blobs (typically 1 TGV) into an Eugen `FAT0` container."""
    n = len(items)
    base = 8 + n * 8
    hdr = bytearray(b"FAT0" + struct.pack("<I", n))
    body = bytearray()
    for it in items:
        hdr.extend(struct.pack("<II", base + len(body), len(it)))
        body.extend(it)
    return bytes(hdr) + bytes(body)


def unpack_fat0(blob: bytes) -> List[bytes]:
    """Unpack an Eugen `FAT0` container into its child byte blobs."""
    if blob[:4] != b"FAT0":
        raise ValueError(f"Expected FAT0 header, got {blob[:4]!r}")
    n = struct.unpack_from("<I", blob, 4)[0]
    out: List[bytes] = []
    for i in range(n):
        off, sz = struct.unpack_from("<II", blob, 8 + i * 8)
        out.append(blob[off : off + sz])
    return out


def read_tmst(index_bytes: bytes, chunk_bytes: bytes) -> TmstPyramid:
    """Read a `*.tmst_pc` index + `*.tmst_chunk_pc` payload pair."""
    if index_bytes[:4] != b"TMST" or index_bytes[-4:] != b"TMST":
        raise ValueError("Invalid TMST index magic/footer")
    chunk_id, gx, gy, max_lod, chk_sz, tbl_off, tbl_sz = struct.unpack_from("<7I", index_bytes, 0x10)
    n_entries = tbl_sz // 8
    recs = [struct.unpack_from("<II", index_bytes, tbl_off + i * 8) for i in range(n_entries)]
    o0, s0 = recs[0]
    root_tgv = chunk_bytes[o0 : o0 + s0]
    fats: List[List[bytes]] = []
    for off, sz in recs[1:]:
        fats.append(unpack_fat0(chunk_bytes[off : off + sz]))
    return TmstPyramid(
        grid_x=gx,
        grid_y=gy,
        max_lod=max_lod,
        chunk_id=chunk_id,
        root_tgv=root_tgv,
        fat_entries=fats,
    )


def write_tmst(pyr: TmstPyramid) -> Tuple[bytes, bytes]:
    """Write a `(tmst_pc_bytes, tmst_chunk_pc_bytes)` pair."""
    chk = bytearray(struct.pack("<I", pyr.chunk_id))
    recs: List[Tuple[int, int]] = []

    # Entry 0: raw root TGV
    o0 = len(chk)
    chk.extend(pyr.root_tgv)
    if len(chk) % 4:
        chk.extend(b"\x00" * (4 - len(chk) % 4))
    recs.append((o0, len(pyr.root_tgv)))

    # Entries 1..N-1: FAT0 containers
    for items in pyr.fat_entries:
        fb = pack_fat0(items)
        off = len(chk)
        chk.extend(fb)
        if len(chk) % 4:
            chk.extend(b"\x00" * (4 - len(chk) % 4))
        recs.append((off, len(fb)))

    tbl = bytearray()
    for off, sz in recs:
        tbl.extend(struct.pack("<II", off, sz))

    tbl_off = 0x50
    total_idx = tbl_off + len(tbl) + 4
    hdr = bytearray(tbl_off)
    hdr[0:4] = b"TMST"
    struct.pack_into("<I", hdr, 0x04, 4)
    hdr[0x08:0x0C] = b"PC\x00\x00"
    struct.pack_into("<I", hdr, 0x0C, total_idx)
    struct.pack_into("<7I", hdr, 0x10, pyr.chunk_id, pyr.grid_x, pyr.grid_y, pyr.max_lod, len(chk), tbl_off, len(tbl))
    struct.pack_into("<I", hdr, 0x2C, 1)
    struct.pack_into("<I", hdr, 0x34, 0x48)
    struct.pack_into("<I", hdr, 0x3C, 0x4C)
    hdr[0x44:0x50] = b"ATEXKEYSTEXF"
    return bytes(hdr) + bytes(tbl) + b"TMST", bytes(chk)


def build_solid_tmst(
    grid_n: int = 3,
    max_lod: int = 3,
    rgb: Tuple[int, int, int] = (72, 96, 68),
    tile_px: int = 512,
    chunk_id: int = 0x57475244,
) -> Tuple[bytes, bytes]:
    """Build a valid placeholder `TMST` + `FAT0` DXT1_SRGB pyramid for testing/prototyping."""
    mips: List[bytes] = []
    sz = tile_px
    while sz >= 4:
        mips.append(encode_solid_dxt1(sz, sz, rgb))
        sz //= 2
    tile_tgv = write_tgv(
        TgvTexture(
            width=tile_px,
            height=tile_px,
            img_width=384,
            img_height=384,
            pixel_format="DXT1_SRGB",
            mips=mips,
            compressed=True,
        )
    )
    # Count tiles: 1 (root) + sum_{l=0..max_lod-1} (grid_n * 2^l)^2
    n_sub = sum((grid_n * (1 << lod)) ** 2 for lod in range(max_lod))
    pyr = TmstPyramid(
        grid_x=grid_n,
        grid_y=grid_n,
        max_lod=max_lod,
        chunk_id=chunk_id,
        root_tgv=tile_tgv,
        fat_entries=[[tile_tgv] for _ in range(n_sub)],
    )
    return write_tmst(pyr)

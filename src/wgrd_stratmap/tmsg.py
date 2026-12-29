"""Eugen Systems `TMSG` (lowdef.tms / highdef.tms) terrain mesh encoder and decoder."""
from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from typing import List, Sequence, Tuple

Vec3 = Tuple[float, float, float]
VERTEX_TYPE_PATH = b"$/M3D/System/VertexType/TVertex_PositionIn4w_4w__NormalIn01_4ubn"


@dataclass
class TmsgTile:
    tx: int
    ty: int
    vertices: List[Vec3]
    normals: List[Vec3]
    indices: List[int]
    water_indices: List[int]


@dataclass
class TmsgMesh:
    grid_x: int
    grid_y: int
    sub_divs: int
    tile_w: float
    tile_h: float
    bmin: Vec3
    bmax: Vec3
    tiles: List[TmsgTile]


def encode_vbuf_mode0(pos_bytes: bytes, norm_bytes: bytes, use_zlib: bool = True) -> bytes:
    """Encode a Mode-0 VBUF (`pred_mode=0`, `SUBP enc=0`) supported natively by WarGame3.exe 0x005EFB70."""
    vbuf = bytearray(b"VBUF")
    vbuf.extend(struct.pack("<HBHHB", 8, 0xA1, 12, 2, 0))

    def add_subp(raw: bytes, elem_sz: int, attr_off: int) -> None:
        comp = 1 if use_zlib else 0
        payload = (struct.pack("<I", len(raw)) + zlib.compress(raw, 6)) if use_zlib else raw
        vbuf.extend(b"SUBP")
        vbuf.extend(struct.pack("<HBBBHHHB", 12, elem_sz, comp, 0, elem_sz, attr_off, 0, 0))
        vbuf.extend(struct.pack("<I", len(payload)))
        vbuf.extend(payload)
        pad = (4 - (len(payload) % 4)) % 4
        if pad:
            vbuf.extend(b"\x00" * pad)

    add_subp(pos_bytes, 8, 0)
    add_subp(norm_bytes, 4, 8)
    return bytes(vbuf)


def encode_ibuf(indices: Sequence[int], is_16bit: bool = True) -> bytes:
    """Encode triangle indices via prefix-delta + zlib (`WarGame3.exe 0x005BB550`)."""
    raw = bytearray()
    prev = 0
    if is_16bit:
        for idx in indices:
            raw.extend(struct.pack("<H", (idx - prev) & 0xFFFF))
            prev = idx
    else:
        for idx in indices:
            raw.extend(struct.pack("<I", (idx - prev) & 0xFFFFFFFF))
            prev = idx
    return struct.pack("<I", len(raw)) + zlib.compress(bytes(raw), 6)


def decode_ibuf(blob: bytes, is_16bit: bool = True) -> List[int]:
    """Decode prefix-delta + zlib index buffer (`WarGame3.exe 0x005BB550`)."""
    uncomp_sz = struct.unpack_from("<I", blob, 0)[0]
    raw = zlib.decompress(blob[4:])
    if len(raw) != uncomp_sz:
        raise ValueError(f"IBUF size mismatch: {len(raw)} != {uncomp_sz}")
    out: List[int] = []
    acc = 0
    if is_16bit:
        for (d,) in struct.iter_unpack("<H", raw):
            acc = (acc + d) & 0xFFFF
            out.append(acc)
    else:
        for (d,) in struct.iter_unpack("<I", raw):
            acc = (acc + d) & 0xFFFFFFFF
            out.append(acc)
    return out


def build_tmsg_from_heightgrid(
    height_grid: Sequence[Sequence[float]],
    grid_n: int = 3,
    world_size: float = 1966080.0,
    sub_divs: int = 8,
    cells_per_patch: int = 4,
    water_level: float | None = None,
    use_zlib: bool = True,
) -> bytes:
    """Compile a 2D height grid (world Z units) into a `TMSG` (`lowdef.tms` / `highdef.tms`) file."""
    H = len(height_grid)
    W = len(height_grid[0])
    min_z = min(min(row) for row in height_grid)
    max_z = max(max(row) for row in height_grid)
    bmin: Vec3 = (0.0, 0.0, max(1.0, float(min_z)))
    bmax: Vec3 = (world_size, world_size, max(bmin[2] + 1.0, float(max_z)))
    tile_sz = world_size / grid_n
    patch_sz = tile_sz / sub_divs

    sec1 = bytearray()
    sec2 = bytearray()
    sec3 = bytearray()

    for ty in range(grid_n):
        for tx in range(grid_n):
            pos_b = bytearray()
            nrm_b = bytearray()
            idxs: List[int] = []
            w_idxs: List[int] = []
            tile_patches: List[Tuple[int, int, int, int, int, int, float, float]] = []

            for py in range(sub_divs):
                for px in range(sub_divs):
                    base_v = len(pos_b) // 8
                    base_i = len(idxs)
                    base_w = len(w_idxs)
                    p_min_z = 1e18
                    p_max_z = -1e18
                    N = cells_per_patch + 1
                    patch_zs: List[float] = []

                    for cy in range(N):
                        wy = ty * tile_sz + py * patch_sz + (cy / cells_per_patch) * patch_sz
                        gy = min(H - 1, max(0, int(round((wy / world_size) * (H - 1)))))
                        for cx in range(N):
                            wx = tx * tile_sz + px * patch_sz + (cx / cells_per_patch) * patch_sz
                            gx = min(W - 1, max(0, int(round((wx / world_size) * (W - 1)))))
                            wz = max(bmin[2], float(height_grid[gy][gx]))
                            patch_zs.append(wz)
                            if wz < p_min_z:
                                p_min_z = wz
                            if wz > p_max_z:
                                p_max_z = wz
                            qx = max(0, min(32767, int(round((wx - bmin[0]) / (bmax[0] - bmin[0]) * 32767.0))))
                            qy = max(0, min(32767, int(round((wy - bmin[1]) / (bmax[1] - bmin[1]) * 32767.0))))
                            qz = max(0, min(32767, int(round((wz - bmin[2]) / (bmax[2] - bmin[2]) * 32767.0))))
                            pos_b.extend(struct.pack("<hhhh", qx, qy, qz, 0))

                            zl = float(height_grid[gy][max(0, gx - 1)])
                            zr = float(height_grid[gy][min(W - 1, gx + 1)])
                            zd = float(height_grid[max(0, gy - 1)][gx])
                            zu = float(height_grid[min(H - 1, gy + 1)][gx])
                            step = 2.0 * world_size / max(1, W - 1)
                            nx, ny, nz = -(zr - zl) / step, -(zu - zd) / step, 1.0
                            ln = math.sqrt(nx * nx + ny * ny + nz * nz)
                            nx, ny, nz = nx / ln, ny / ln, nz / ln
                            nrm_b.extend(
                                (
                                    max(0, min(255, int(round((nx * 0.5 + 0.5) * 255.0)))),
                                    max(0, min(255, int(round((ny * 0.5 + 0.5) * 255.0)))),
                                    max(0, min(255, int(round((nz * 0.5 + 0.5) * 255.0)))),
                                    0,
                                )
                            )

                    for cy in range(cells_per_patch):
                        for cx in range(cells_per_patch):
                            i00 = cy * N + cx
                            v00 = base_v + i00
                            v10 = v00 + 1
                            v01 = v00 + N
                            v11 = v01 + 1
                            idxs.extend((v00, v10, v11, v00, v11, v01))
                            if water_level is not None:
                                if min(patch_zs[i00], patch_zs[i00 + 1], patch_zs[i00 + N], patch_zs[i00 + N + 1]) <= water_level:
                                    w_idxs.extend((v00, v10, v11, v00, v11, v01))

                    tile_patches.append(
                        (
                            base_v,
                            (len(pos_b) // 8) - base_v,
                            base_i,
                            len(idxs) - base_i,
                            base_w,
                            len(w_idxs) - base_w,
                            p_min_z,
                            p_max_z,
                        )
                    )

            vcnt = len(pos_b) // 8
            icnt = len(idxs)
            wcnt = len(w_idxs)
            is_16_i = vcnt < 65536
            wide_sec2 = max(icnt, wcnt) >= 65536
            flags = (1 if is_16_i else 0) | (2 if is_16_i else 0) | (4 if wide_sec2 else 0)

            vb_off = len(sec3)
            vb = encode_vbuf_mode0(bytes(pos_b), bytes(nrm_b), use_zlib=use_zlib)
            sec3.extend(vb)
            if len(sec3) % 4:
                sec3.extend(b"\x00" * (4 - len(sec3) % 4))

            ib_off = len(sec3)
            ib = encode_ibuf(idxs, is_16bit=is_16_i)
            sec3.extend(ib)
            if len(sec3) % 4:
                sec3.extend(b"\x00" * (4 - len(sec3) % 4))

            b3_off = len(sec3)
            b3 = encode_ibuf(w_idxs, is_16bit=is_16_i)
            sec3.extend(b3)
            if len(sec3) % 4:
                sec3.extend(b"\x00" * (4 - len(sec3) % 4))

            s2_off = len(sec2)
            for p_rec in tile_patches:
                if wide_sec2:
                    sec2.extend(struct.pack("<6I2f", *p_rec))
                else:
                    sec2.extend(struct.pack("<6H2f", *p_rec))
            s2_sz = len(sec2) - s2_off

            sec1.extend(
                struct.pack(
                    "<12I",
                    flags,
                    vb_off,
                    len(vb),
                    vcnt,
                    ib_off,
                    len(ib),
                    icnt,
                    b3_off,
                    len(b3),
                    wcnt,
                    s2_off,
                    s2_sz,
                )
            )

    hdr = bytearray(0x368)
    hdr[0:4] = b"TMSG"
    struct.pack_into("<I", hdr, 0x04, 3)
    hdr[0x08:0x0C] = b"PC\x00\x00"
    struct.pack_into("<IIIff", hdr, 0x10, grid_n, grid_n, sub_divs, tile_sz, tile_sz)
    off1 = 0x368
    off2 = off1 + len(sec1)
    off3 = off2 + len(sec2)
    off4 = off3 + len(sec3)
    sec4 = b"\x00" * 548
    off5 = off4 + len(sec4)
    total = off5 + 4
    struct.pack_into("<I", hdr, 0x0C, total)
    struct.pack_into("<6I", hdr, 0x24, off1, len(sec1), off2, len(sec2), off3, len(sec3))
    hdr[0x3C : 0x3C + len(VERTEX_TYPE_PATH)] = VERTEX_TYPE_PATH
    struct.pack_into("<6f", hdr, 0x23C, *bmin, *bmax)
    struct.pack_into("<3I", hdr, 0x254, off4, len(sec4), off5)
    return bytes(hdr) + bytes(sec1) + bytes(sec2) + bytes(sec3) + sec4 + b"TMSG"


def read_tmsg_mode0(blob: bytes) -> TmsgMesh:
    """Decode a Mode-0 `TMSG` file using exact `WarGame3.exe` + `opengl.shc` math."""
    if blob[:4] != b"TMSG" or blob[-4:] != b"TMSG":
        raise ValueError("Invalid TMSG magic/footer")
    gx, gy, sub_divs, tw, th = struct.unpack_from("<IIIff", blob, 0x10)
    off1, sz1, off2, sz2, off3, sz3 = struct.unpack_from("<6I", blob, 0x24)
    bmin: Vec3 = struct.unpack_from("<3f", blob, 0x23C)
    bmax: Vec3 = struct.unpack_from("<3f", blob, 0x248)
    tiles: List[TmsgTile] = []

    for ty in range(gy):
        for tx in range(gx):
            ti = ty * gx + tx
            flags, vbo, vbs, vcnt, ibo, ibs, icnt, b3o, b3s, wcnt, s2o, s2s = struct.unpack_from(
                "<12I", blob, off1 + ti * 48
            )
            vb = blob[off3 + vbo : off3 + vbo + vbs]
            if vb[:4] != b"VBUF":
                raise ValueError(f"Tile {ti}: expected VBUF")
            hdr_sz, _, stride, n_subp, pred_mode = struct.unpack_from("<HBHHB", vb, 4)
            if pred_mode != 0:
                raise NotImplementedError(f"Tile {ti}: Mode {pred_mode} VBUF decoding not implemented (Mode 0 supported)")
            p = 4 + hdr_sz
            vdata = bytearray(vcnt * stride)
            for _ in range(n_subp):
                if vb[p : p + 4] != b"SUBP":
                    raise ValueError(f"Tile {ti}: expected SUBP")
                shdr, _, comp, enc, esz, aoff, _ = struct.unpack_from("<HBBBHHH", vb, p + 4)
                if enc != 0:
                    raise NotImplementedError(f"SUBP enc={enc} not supported")
                p += 4 + shdr
                dlen = struct.unpack_from("<I", vb, p)[0]
                p += 4
                chunk = vb[p : p + dlen]
                p += (dlen + 3) & ~3
                raw = zlib.decompress(chunk[4:]) if comp == 1 else chunk
                for vi in range(vcnt):
                    vdata[vi * stride + aoff : vi * stride + aoff + esz] = raw[vi * esz : (vi + 1) * esz]

            verts: List[Vec3] = []
            norms: List[Vec3] = []
            for vi in range(vcnt):
                qx, qy, qz, _ = struct.unpack_from("<hhhh", vdata, vi * 12)
                verts.append(
                    (
                        bmin[0] + (bmax[0] - bmin[0]) * (qx / 32767.0),
                        bmin[1] + (bmax[1] - bmin[1]) * (qy / 32767.0),
                        bmin[2] + (bmax[2] - bmin[2]) * (qz / 32767.0),
                    )
                )
                nx, ny, nz, _ = struct.unpack_from("<BBBB", vdata, vi * 12 + 8)
                norms.append((nx / 255.0 * 2.0 - 1.0, ny / 255.0 * 2.0 - 1.0, nz / 255.0 * 2.0 - 1.0))

            idxs = decode_ibuf(blob[off3 + ibo : off3 + ibo + ibs], is_16bit=bool(flags & 1))
            w_idxs = decode_ibuf(blob[off3 + b3o : off3 + b3o + b3s], is_16bit=bool(flags & 2))
            tiles.append(TmsgTile(tx=tx, ty=ty, vertices=verts, normals=norms, indices=idxs, water_indices=w_idxs))

    return TmsgMesh(grid_x=gx, grid_y=gy, sub_divs=sub_divs, tile_w=tw, tile_h=th, bmin=bmin, bmax=bmax, tiles=tiles)

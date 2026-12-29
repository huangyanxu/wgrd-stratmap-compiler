"""Eugen Systems `TStreamedMeshKdTree` (.kdt) encoder, decoder, and raycast verifier."""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

from .cndf import CndfDocument, write_cndf_chunks

Vec3 = Tuple[float, float, float]
Tri = Tuple[int, int, int]

_KDT_PROP_ORDER = [
    ("RTVersion", 7),
    ("BoundingBoxMin", 11),
    ("BoundingBoxMax", 11),
    ("TriangleCount", 3),
    ("OffsetOfMainNode", 3),
    ("OffsetOfTriangleIndexLists", 3),
    ("OffsetOfIndexBuffer", 3),
    ("OffsetOfCompressedSubtrees", 3),
    ("OffsetOfCompressedSubtreeIndexBuffer", 3),
    ("OffsetOfVertexBufferIndexes", 3),
    ("OffsetOfIndexBufferIndexes", 3),
    ("OffsetOfTriangleIndexBufferIndexes", 3),
    ("IsStreamPacked", 0),
    ("IsCompressed", 0),
    ("SubtreeCount", 3),
    ("Storage", 20),
]


def _zlib_sync_chunk(raw: bytes) -> bytes:
    co = zlib.compressobj(6, zlib.DEFLATED, 15)
    z = co.compress(raw) + co.flush(zlib.Z_SYNC_FLUSH)
    return struct.pack("<II", len(z) + 4, len(raw)) + z


def _unz_sync_chunk(buf: bytes, off: int) -> bytes:
    cwh, usz = struct.unpack_from("<II", buf, off)
    d = zlib.decompressobj(15)
    raw = d.decompress(buf[off + 8 : off + 4 + cwh]) + d.flush()
    if len(raw) != usz:
        raise ValueError(f"KDT chunk length mismatch: got {len(raw)}, expected {usz}")
    return raw


def encode_mtf_indices(indices: Sequence[int]) -> bytes:
    """Encode triangle vertex indices into WarGame3.exe's 8-entry MTF nibble stream (0x00695BD0)."""
    cache = [0, 1, 2, 3, 4, 5, 6, 7]
    last = 0
    nibbles: List[int] = []

    def push_byte(val: int) -> None:
        if len(nibbles) & 1:
            nibbles.append((val >> 4) & 0xF)
            nibbles.append(val & 0xF)
        else:
            nibbles.append(val & 0xF)
            nibbles.append((val >> 4) & 0xF)

    for idx in indices:
        if idx in cache:
            ci = cache.index(idx)
            nibbles.append(ci)
            if ci > 0:
                cache = [idx] + cache[:ci] + cache[ci + 1 :]
            last = idx
        elif 0 <= (idx - last) <= 6:
            nibbles.append(8 + (idx - last))
            cache = [idx] + cache[:7]
            last = idx
        else:
            delta = idx - last
            nibbles.append(15)
            if -64 <= delta <= 64:
                push_byte(delta + 0x40)
            else:
                hi_s = delta // 256
                lo = delta - hi_s * 256
                c = 0x80 | (hi_s + 0x40)
                if not (0x80 < c <= 0xFF and 0 <= lo <= 0xFF):
                    raise ValueError(f"Index delta {delta} exceeds 14-bit MTF delta range")
                push_byte(c)
                push_byte(lo)
            cache = [idx] + cache[:7]
            last = idx

    if len(nibbles) & 1:
        nibbles.append(0)
    out = bytearray(len(nibbles) // 2)
    for i in range(len(out)):
        out[i] = nibbles[2 * i] | (nibbles[2 * i + 1] << 4)
    return bytes(out)


def decode_mtf_indices(buf: bytes, count: int) -> List[int]:
    """Decode WarGame3.exe's 8-entry MTF nibble index stream (0x00695BD0)."""
    cache = [0, 1, 2, 3, 4, 5, 6, 7]
    last = 0
    pos = 0
    out: List[int] = []

    def rb(p: int) -> int:
        bi = p >> 1
        return ((buf[bi] & 0xF0) | (buf[bi + 1] & 0x0F)) if (p & 1) else buf[bi]

    for _ in range(count):
        b = buf[pos >> 1]
        nib = (b >> 4) if (pos & 1) else (b & 0xF)
        pos += 1
        if nib < 8:
            v = cache[nib]
            if nib > 0:
                cache = [v] + cache[:nib] + cache[nib + 1 :]
            last = v
        elif nib < 15:
            v = last + (nib & 7)
            cache = [v] + cache[:7]
            last = v
        else:
            c = rb(pos)
            pos += 2
            if c <= 0x80:
                delta = c - 0x40
            else:
                d = rb(pos)
                pos += 2
                delta = ((c & 0x7F) - 0x40) * 256 + d
            v = last + delta
            cache = [v] + cache[:7]
            last = v
        out.append(v)
    return out


def _encode_tri_index_list(tris: Sequence[int]) -> bytes:
    out = bytearray()
    prev = 0
    for j, t in enumerate(tris):
        d = t if j == 0 else (t - prev)
        if -64 <= d <= 63:
            out.append(d + 0x40)
        else:
            out.extend(struct.pack(">I", 0x80000000 | t))
        prev = t
    return bytes(out)


@dataclass
class DecodedKdTree:
    bmin: Vec3
    bmax: Vec3
    vertices: List[Vec3]
    triangles: List[Tri]
    subtree_nodes: List[List[int | float]]
    tri_index_lists: bytes

    def raycast_vertical(self, x: float, y: float) -> List[float]:
        """Simulate a vertical downward raycast at `(x, y)` returning hit Z values."""
        hits: List[float] = []
        nodes = self.subtree_nodes
        ti = self.tri_index_lists
        verts = self.vertices
        tris = self.triangles

        def pt_in_tri(px: float, py: float, a: Vec3, b: Vec3, c: Vec3) -> bool:
            d1 = (px - b[0]) * (a[1] - b[1]) - (a[0] - b[0]) * (py - b[1])
            d2 = (px - c[0]) * (b[1] - c[1]) - (b[0] - c[0]) * (py - c[1])
            d3 = (px - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (py - a[1])
            return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))

        def visit(ni: int) -> None:
            w0 = int(nodes[ni][0])
            w1 = nodes[ni][1]
            if w0 & 0x80000000:
                p = w0 & 0x0FFFFFFF
                prev = 0
                for j in range(int(w1)):
                    b = ti[p]
                    p += 1
                    if (b & 0x80) == 0:
                        v = (b - 0x40) if j == 0 else (prev + b - 0x40)
                    else:
                        v = ((b & 0x7F) << 24) | (ti[p] << 16) | (ti[p + 1] << 8) | ti[p + 2]
                        p += 3
                    prev = v
                    ta, tb, tc = tris[v]
                    va, vb, vc = verts[ta], verts[tb], verts[tc]
                    if pt_in_tri(x, y, va, vb, vc):
                        hits.append((va[2] + vb[2] + vc[2]) / 3.0)
            elif w0 & 0x40000000:
                ax = w0 & 3
                rni = ni + ((w0 & 0x0FFFFFFC) // 8)
                pf = float(w1)
                if ax == 0:
                    if x <= pf:
                        visit(ni + 1)
                    if x >= pf:
                        visit(rni)
                elif ax == 1:
                    if y <= pf:
                        visit(ni + 1)
                    if y >= pf:
                        visit(rni)
                else:
                    visit(ni + 1)
                    visit(rni)
            else:
                ax = w0 & 3
                side = (w0 >> 29) & 1
                pf = float(w1)
                if ax == 0:
                    if (side == 0 and x <= pf) or (side == 1 and x >= pf):
                        visit(ni + 1)
                elif ax == 1:
                    if (side == 0 and y <= pf) or (side == 1 and y >= pf):
                        visit(ni + 1)
                else:
                    visit(ni + 1)

        if nodes:
            visit(0)
        return hits


def build_kdt_fields(
    vertices: Sequence[Vec3],
    triangles: Sequence[Tri],
    bmin: Vec3 | None = None,
    bmax: Vec3 | None = None,
    max_leaf: int = 16,
    max_depth: int = 18,
) -> Dict[str, object]:
    """Build a WarGame3.exe-compatible 1-subtree compressed `TStreamedMeshKdTree` field dict."""
    if not vertices or not triangles:
        raise ValueError("KDT requires at least one vertex and one triangle")
    if bmin is None:
        bmin = (
            min(v[0] for v in vertices),
            min(v[1] for v in vertices),
            min(v[2] for v in vertices),
        )
    if bmax is None:
        bmax = (
            max(v[0] for v in vertices),
            max(v[1] for v in vertices),
            max(v[2] for v in vertices),
        )
    span = [max(bmax[a] - bmin[a], 1e-5) for a in range(3)]

    def quant(p: Vec3) -> Tuple[int, int, int]:
        return (
            max(0, min(32767, int(round((p[0] - bmin[0]) / span[0] * 32767.0)))),
            max(0, min(32767, int(round((p[1] - bmin[1]) / span[1] * 32767.0)))),
            max(0, min(32767, int(round((p[2] - bmin[2]) / span[2] * 32767.0)))),
        )

    n_v = len(vertices)
    n_t = len(triangles)
    qpts = [quant(v) for v in vertices]

    # 1. Vertex buffer v0 (linear i-1 predictor tree) + v1 (zero UVs)
    v0 = bytearray(struct.pack("<IHH", n_v, 0x7FFF, 0))
    for i, (qx, qy, qz) in enumerate(qpts):
        if i == 0:
            dx, dy, dz = qx, qy, qz
        else:
            px, py, pz = qpts[0] if i == 1 else qpts[i - 1]
            dx = (qx - px) & 0x7FFF
            dy = (qy - py) & 0x7FFF
            dz = (qz - pz) & 0x7FFF
        v0.extend(struct.pack("<HHH", dx, dy, dz))
    if n_v > 2:
        v0.extend(b"\x00" * (n_v - 2))
    v0_chunk = _zlib_sync_chunk(bytes(v0))
    v1_chunk = _zlib_sync_chunk(b"\x00" * (n_v * 4))

    # 2. Index buffer (MTF nibble stream + zlib)
    flat_idx: List[int] = []
    for a, b, c in triangles:
        flat_idx.extend((a, b, c))
    mtf_raw = encode_mtf_indices(flat_idx)
    co = zlib.compressobj(6, zlib.DEFLATED, 15)
    mtf_z = co.compress(mtf_raw) + co.flush(zlib.Z_SYNC_FLUSH)
    ib_blob = struct.pack("<III", len(flat_idx), len(mtf_z) + 4, len(mtf_raw)) + mtf_z

    # 3. Compressed KD-tree subtree + TriangleIndexLists
    tri_boxes = [
        (
            (
                min(vertices[a][0], vertices[b][0], vertices[c][0]),
                min(vertices[a][1], vertices[b][1], vertices[c][1]),
                min(vertices[a][2], vertices[b][2], vertices[c][2]),
            ),
            (
                max(vertices[a][0], vertices[b][0], vertices[c][0]),
                max(vertices[a][1], vertices[b][1], vertices[c][1]),
                max(vertices[a][2], vertices[b][2], vertices[c][2]),
            ),
        )
        for a, b, c in triangles
    ]
    sub_bytes = bytearray()
    ti_bytes = bytearray()
    cur_plane = [0, 0, 0]

    def emit_leaf(tlist: List[int]) -> None:
        cnt_m1 = len(tlist) - 1
        if cnt_m1 < 0x1F:
            sub_bytes.append(0x80 | cnt_m1)
        else:
            sub_bytes.extend((0x80 | 0x1F, cnt_m1))
        ti_bytes.extend(_encode_tri_index_list(tlist))

    def emit_node(tlist: List[int], lo: Vec3, hi: Vec3, depth: int) -> None:
        nonlocal cur_plane
        if len(tlist) <= max_leaf or depth >= max_depth:
            if len(tlist) <= 256:
                emit_leaf(tlist)
                return
        extents = [hi[a] - lo[a] for a in range(3)]
        axis = 0 if extents[0] >= extents[1] else 1
        if extents[2] > max(extents[0], extents[1]) * 1.5:
            axis = 2
        mids = sorted((tri_boxes[t][0][axis] + tri_boxes[t][1][axis]) * 0.5 for t in tlist)
        split_f = mids[len(mids) // 2]
        q = max(0, min(32767, int(round((split_f - bmin[axis]) / span[axis] * 32767.0))))
        plane_f = bmin[axis] + span[axis] * (q / 32767.0)
        left_t = [t for t in tlist if tri_boxes[t][0][axis] <= plane_f]
        right_t = [t for t in tlist if tri_boxes[t][1][axis] >= plane_f]
        if not left_t or not right_t or (len(left_t) == len(tlist) and len(right_t) == len(tlist)):
            if len(tlist) <= 256:
                emit_leaf(tlist)
                return
            mid = len(tlist) // 2
            left_t, right_t = tlist[:mid], tlist[mid:]

        delta = q - cur_plane[axis]
        is_neg = 1 if delta < 0 else 0
        mag = abs(delta)
        if mag < 512:
            sub_bytes.append(0x40 | (axis << 3) | (is_neg << 1) | ((mag >> 8) & 1))
            sub_bytes.append(mag & 0xFF)
        else:
            sub_bytes.append(0x40 | (axis << 3) | 0x04 | (is_neg << 1))
            sub_bytes.append((mag >> 8) & 0xFF)
            sub_bytes.append(mag & 0xFF)
        cur_plane[axis] = q
        saved = cur_plane[:]
        lhi = list(hi)
        lhi[axis] = plane_f
        rlo = list(lo)
        rlo[axis] = plane_f
        emit_node(left_t, lo, (lhi[0], lhi[1], lhi[2]), depth + 1)
        cur_plane = saved
        emit_node(right_t, (rlo[0], rlo[1], rlo[2]), hi, depth + 1)

    emit_node(list(range(n_t)), bmin, bmax, 0)
    ti_chunk = _zlib_sync_chunk(bytes(ti_bytes))
    sub_chunk = _zlib_sync_chunk(bytes(sub_bytes))

    # 4. MainNode (6 BBox clip planes + 1 PORTAL to Subtree 0)
    main_nodes = b"".join(
        [
            struct.pack("<If", 0x00000000, bmax[0]),
            struct.pack("<If", 0x20000000, bmin[0]),
            struct.pack("<If", 0x20000001, bmin[1]),
            struct.pack("<If", 0x00000001, bmax[1]),
            struct.pack("<If", 0x00000002, bmax[2]),
            struct.pack("<If", 0x20000002, bmin[2]),
            struct.pack("<If", 0x50000000, (bmin[0] + bmax[0]) * 0.5),
        ]
    )

    st = bytearray()
    st.extend(v0_chunk)
    st.extend(v1_chunk)
    off_vb_idx = len(st)
    st.extend(struct.pack("<I", 0))
    off_ib = len(st)
    st.extend(ib_blob)
    off_ib_idx = len(st)
    st.extend(struct.pack("<I", 0))
    off_ti = len(st)
    st.extend(ti_chunk)
    off_ti_idx = len(st)
    st.extend(struct.pack("<I", 0))
    off_main = len(st)
    st.extend(main_nodes)
    off_cs_idx = len(st)
    st.extend(struct.pack("<I", 0))
    off_cs = len(st)
    st.extend(sub_chunk)

    return {
        "RTVersion": "1.1.4",
        "BoundingBoxMin": bmin,
        "BoundingBoxMax": bmax,
        "TriangleCount": n_t,
        "OffsetOfMainNode": off_main,
        "OffsetOfTriangleIndexLists": off_ti,
        "OffsetOfIndexBuffer": off_ib,
        "OffsetOfCompressedSubtrees": off_cs,
        "OffsetOfCompressedSubtreeIndexBuffer": off_cs_idx,
        "OffsetOfVertexBufferIndexes": off_vb_idx,
        "OffsetOfIndexBufferIndexes": off_ib_idx,
        "OffsetOfTriangleIndexBufferIndexes": off_ti_idx,
        "IsStreamPacked": True,
        "IsCompressed": True,
        "SubtreeCount": 1,
        "Storage": bytes(st),
    }


def write_kdt(
    vertices: Sequence[Vec3],
    triangles: Sequence[Tri],
    bmin: Vec3 | None = None,
    bmax: Vec3 | None = None,
) -> bytes:
    """Build a complete EUG0/CNDF `.kdt` binary file ready for `WarGame3.exe`."""
    flds = build_kdt_fields(vertices, triangles, bmin=bmin, bmax=bmax)
    clas = struct.pack("<I", len("TStreamedMeshKdTree")) + b"TStreamedMeshKdTree"
    prop = bytearray()
    for pname, _ in _KDT_PROP_ORDER:
        pb = pname.encode("latin1")
        prop.extend(struct.pack("<I", len(pb)) + pb + struct.pack("<I", 0))
    ver_b = str(flds["RTVersion"]).encode("latin1")
    strg = struct.pack("<I", len(ver_b)) + ver_b

    obje = bytearray(struct.pack("<I", 0))  # class id 0
    for pid, (pname, t) in enumerate(_KDT_PROP_ORDER):
        val = flds[pname]
        obje.extend(struct.pack("<II", pid, t))
        if t == 0:
            obje.append(1 if val else 0)
        elif t == 3:
            obje.extend(struct.pack("<I", int(val)))
        elif t == 7:
            obje.extend(struct.pack("<I", 0))  # STRG[0] == RTVersion
        elif t == 11:
            vx, vy, vz = val  # type: ignore[misc]
            obje.extend(struct.pack("<fff", float(vx), float(vy), float(vz)))
        elif t == 20:
            blob = bytes(val)  # type: ignore[arg-type]
            obje.extend(struct.pack("<I", len(blob)) + blob)
    obje.extend(struct.pack("<I", 0xABABABAB))

    topo = struct.pack("<I", 0)
    chnk = struct.pack("<II", 0, 1)
    chunks = [
        (b"OBJE", 0, bytes(obje)),
        (b"TOPO", 0, topo),
        (b"CHNK", 0, chnk),
        (b"CLAS", 0, clas),
        (b"PROP", 0, bytes(prop)),
        (b"STRG", 0, strg),
        (b"TRAN", 0, b""),
        (b"IMPR", 0, b""),
        (b"EXPR", 0, b""),
    ]
    return write_cndf_chunks(chunks, flags=0)


def read_kdt(data: bytes) -> DecodedKdTree:
    """Decode a single-subtree compressed `.kdt` file (including vertices, indices, and subtree 0)."""
    doc = CndfDocument(data)
    if not doc.objects or doc.objects[0]["class"] != "TStreamedMeshKdTree":
        raise ValueError("CNDF does not contain a TStreamedMeshKdTree root object")
    f = doc.objects[0]["fields"]
    st: bytes = f["Storage"]
    bmin: Vec3 = f["BoundingBoxMin"]
    bmax: Vec3 = f["BoundingBoxMax"]

    v_off = struct.unpack_from("<I", st, f["OffsetOfVertexBufferIndexes"])[0]
    v0 = _unz_sync_chunk(st, v_off)
    n_v, qmax = struct.unpack_from("<IH", v0, 0)
    parents = [0, 0]
    tp = 8 + 6 * n_v
    for i in range(2, n_v):
        b0 = v0[tp]
        tp += 1
        if b0 == 0:
            parents.append(i - 1)
        else:
            b1 = v0[tp]
            tp += 1
            parents.append(i - (((b0 & 0x7F) << 8) | b1))
    qpts = [(0, 0, 0)] * n_v
    for i in range(n_v):
        dx, dy, dz = struct.unpack_from("<HHH", v0, 8 + i * 6)
        px, py, pz = qpts[parents[i]]
        qpts[i] = ((px + dx) & qmax, (py + dy) & qmax, (pz + dz) & qmax)
    verts: List[Vec3] = [
        (
            bmin[0] + (bmax[0] - bmin[0]) * (x / 32767.0),
            bmin[1] + (bmax[1] - bmin[1]) * (y / 32767.0),
            bmin[2] + (bmax[2] - bmin[2]) * (z / 32767.0),
        )
        for x, y, z in qpts
    ]

    ib_off = f["OffsetOfIndexBuffer"] + struct.unpack_from("<I", st, f["OffsetOfIndexBufferIndexes"])[0]
    n_idx, csz, _ = struct.unpack_from("<III", st, ib_off)
    ib_raw = zlib.decompressobj(15).decompress(st[ib_off + 12 : ib_off + 8 + csz])
    flat = decode_mtf_indices(ib_raw, n_idx)
    tris: List[Tri] = [(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat), 3)]

    ti_raw = _unz_sync_chunk(
        st, f["OffsetOfTriangleIndexLists"] + struct.unpack_from("<I", st, f["OffsetOfTriangleIndexBufferIndexes"])[0]
    )
    s_raw = _unz_sync_chunk(
        st, f["OffsetOfCompressedSubtrees"] + struct.unpack_from("<I", st, f["OffsetOfCompressedSubtreeIndexBuffer"])[0]
    )

    nodes: List[List[int | float]] = []
    cp = [0, 0, 0]
    stk: List[Tuple[int, List[int]]] = []
    sp = 0
    tpos = 0
    while sp < len(s_raw):
        tag = s_raw[sp]
        sp += 1
        if tag & 0x80:
            c1 = tag & 0x1F
            if c1 == 0x1F:
                c1 = s_raw[sp]
                sp += 1
            tcnt = c1 + 1
            ni = len(nodes)
            nodes.append([0x80000000 | tpos, tcnt])
            for _ in range(tcnt):
                tpos += 4 if (ti_raw[tpos] & 0x80) else 1
            if stk:
                pi, sp_save = stk.pop()
                nodes[pi][0] = int(nodes[pi][0]) | ((ni - pi + 1) * 8)
                cp = sp_save
        else:
            two = (tag >> 6) & 1
            side = (tag >> 5) & 1
            ax = (tag >> 3) & 3
            is16 = (tag >> 2) & 1
            neg = (tag >> 1) & 1
            if is16:
                mag = (s_raw[sp] << 8) | s_raw[sp + 1]
                sp += 2
            else:
                mag = ((tag & 1) << 8) | s_raw[sp]
                sp += 1
            cp[ax] = (cp[ax] + (-mag if neg else mag)) & 0xFFFF
            pf = bmin[ax] + (bmax[ax] - bmin[ax]) * (cp[ax] / 32767.0)
            ni = len(nodes)
            if two:
                nodes.append([0x40000000 | ax, pf])
                stk.append((ni, cp[:]))
            else:
                nodes.append([(side << 29) | ax, pf])

    return DecodedKdTree(bmin=bmin, bmax=bmax, vertices=verts, triangles=tris, subtree_nodes=nodes, tri_index_lists=ti_raw)

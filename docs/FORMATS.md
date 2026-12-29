# Wargame: Red Dragon Strategic Map (`CampDyn`) Binary Formats

All binary layouts documented below were statically reverse-engineered from `WarGame3.exe` (Steam Build `130278` / Data `131544`), `opengl.shc`, and verified via round-trip encoding/decoding against vanilla `CampDyn_2nd_Korean_War_v11.dat`, `DataMap.dat`, and `ZZ_Win.dat`.

---

## 1. `edat` v2 (`.dat` Archive)

- **Header (`65` bytes)**:
  - `0x00..0x04`: `"edat"`
  - `0x04..0x08`: `u32 version = 2`
  - `0x08..0x0C`: `u32 flags`
  - `0x19..0x1D`: `u32 dir_offset` (typically `8192`)
  - `0x1D..0x21`: `u32 dir_size`
  - `0x21..0x25`: `u32 data_offset` (8192-byte aligned)
  - `0x25..0x29`: `u32 data_size`
  - `0x29..0x2D`: `u32 alignment` (`8192`)
  - `0x31..0x41`: `16B MD5` of directory bytes
- **Directory Tree**: Radix-trie of variable-length records:
  - Directory node (`group_size != 0`): `u32 group_size`, `u32 next_sibling_rel` (`0` if last), NUL-terminated path prefix (padded to even length), followed by child records spanning `[pos + group_size, pos + next_sibling_rel)`.
  - File leaf (`group_size == 0`): `u32 0`, `u32 next_sibling_rel`, `u64 rel_file_offset` (relative to `data_offset`), `u64 file_size`, `16B MD5`, NUL-terminated filename.

---

## 2. `EUG0/CNDF` (`.ndfbin` & `.kdt` Wrapper)

- **Header (`40` bytes)**:
  - `0x00..0x04`: `"EUG0"`, `0x04..0x08`: `u32 0`, `0x08..0x0C`: `"CNDF"`, `0x0C..0x10`: `u32 flags` (`0x80` = compressed).
  - `0x10..0x18`: `u64 toc_offset`, `0x18..0x20`: `u64 header_size` (`40`), `0x20..0x28`: `u64 file_size`.
- **Compression (`flags & 0x80`)**: `u32` uncompressed size at `0x28`, `0x78 0xDA` zlib header at `0x2C`, followed by **raw deflate stream without 4-byte Adler32 trailer** -> decompress via `zlib.decompressobj(-15).decompress(buf[46:])`.
- **TOC (`TOC0`)**: `"TOC0"`, `u32 chunk_count`, then `chunk_count × (4B tag, u32 flags, u64 offset, u64 size)`.
- **Chunks**: `OBJE` (objects delimited by `0xABABABAB`), `TOPO` (object class IDs), `CHNK`, `CLAS`, `PROP`, `STRG`, `TRAN`, `IMPR` (prefix tree `(tran_id, imp_id, n_children, rel_offsets_from_node+12[])`), `EXPR`.
- **Notable Property Type IDs**: `0=Bool`, `2=Int32`, `3=UInt32`, `5=Float32`, `7=STRG idx`, `8=UTF-16LE WideString`, `9=Ref (0xBBBBBBBB=local, 0xAAAAAAAA=IMPR, 0xFFFFFFFF=null)`, `11=Vec3(3×f32)`, `20=Blob(u32 len + bytes)`, `25=Int16`, `26=GUID(16B)`, `28=STRG idx`, `29=LocalisationHash(8B)`, `31=Int32Pair`, `34=MapItem`.

---

## 3. `TStreamedMeshKdTree` (`.kdt`)

Stored as a single-object uncompressed `EUG0/CNDF` (`CLAS="TStreamedMeshKdTree"`) with properties `RTVersion="1.1.4"`, `BoundingBoxMin`, `BoundingBoxMax`, `TriangleCount`, `SubtreeCount`, `IsStreamPacked=True`, `IsCompressed=True`, section offsets, and binary `Storage` blob.

- **Zone Picking Convention** (`campagnedynamiquezone\leveldesign.kdt`): Sector polygon `i` is triangulated at constant `Z = i * 1000.0`; vertical raycast returns hit `Z`, dividing by `1000` yields the sector index.
- **Zlib Sync-Flush Chunks**: `[u32 comp_len_plus_4][u32 uncomp_len][zlib_sync_flush bytes]`.
- **Storage Sections**:
  1. **Vertex Buffer** (`v0` + `v1`, indexed by `OffsetOfVertexBufferIndexes[s]`):
     - `v0`: `u32 n_v`, `u16 qmax (0x7FFF)`, `u16 0`, `n_v × (u16 dx, dy, dz)` quantized residuals, followed by predictor tree (`0x00` => `parent = i - 1`; `b0 != 0` => `parent = i - (((b0 & 0x7F) << 8) | b1)`). Reconstructed via `q[i] = (q[parent[i]] + delta[i]) & qmax` and `pos = bmin + (bmax - bmin) * (q / 32767.0)` (`0x005CF540` / `0x005D7B0F` / `0x00660EB0`).
     - `v1`: `n_v × u32` packed UVs (`u16 u, u16 v`).
  2. **Index Buffer** (`OffsetOfIndexBuffer + OffsetOfIndexBufferIndexes[s]`):
     - `u32 n_indices`, `u32 comp_size_plus_4`, `u32 uncomp_size`, zlib payload of an **8-entry MTF nibble stream** (`0x00695BD0`):
       - `nib 0..7`: cache hit at slot `nib` (move to front).
       - `nib 8..14`: `last + (nib & 7)`, push to front.
       - `nib 15`: read 2-nibble byte `c` (odd nibble boundary packs `(buf[b]&0xF0)|(buf[b+1]&0x0F)`). If `c <= 0x80`, `delta = c - 0x40`; else read second byte `d`, `delta = ((c & 0x7F) - 0x40) * 256 + d`.
  3. **TriangleIndexLists** (`OffsetOfTriangleIndexLists + OffsetOfTriangleIndexBufferIndexes[s]`):
     - Zlib chunk of per-leaf delta-varint streams (`0x00698CB1`): if `(b & 0x80) == 0`, signed delta `b - 0x40` (from `0` on first tri, else `prev`); if `b & 0x80`, 4-byte big-endian 31-bit absolute triangle index `((b & 0x7F)<<24)|(b1<<16)|(b2<<8)|b3`.
  4. **MainNode** (`OffsetOfMainNode`): Array of 8-byte `(u32 w0, u32/f32 w1)` nodes (`0x00699563` / `0x0069887F`):
     - `bit 31 = 1`: Leaf (`w0 & 0x0FFFFFFF` = tri list byte offset, `w1` = tri count).
     - `bit 28 = 1`: Subtree Portal (`(w0 >> 2) & 0x03FFFFFF` = `subtree_id`).
     - `bit 30 = 1`: 2-child internal node (`w0 & 3` = axis, left = `node + 8`, right = `node + (w0 & 0x0FFFFFFC)`, `w1` = `f32` plane).
     - `bit 30 = 0, bit 28 = 0`: 1-child internal node at `node + 8` (`bit 29 = 0` => `<`, `bit 29 = 1` => `>=`, `w0 & 3` = axis, `w1` = `f32` plane).
  5. **CompressedSubtrees** (`OffsetOfCompressedSubtrees + OffsetOfCompressedSubtreeIndexBuffer[s]`):
     - Zlib chunk of depth-first pre-order node stream (`0x006912A0`):
       - Tag bit 7 = 1 (Leaf): `cnt_m1 = tag & 0x1F` (if `0x1F`, read extra `u8`), `tri_count = cnt_m1 + 1`.
       - Tag bit 7 = 0 (Internal): `two_ch=(tag>>6)&1`, `side=(tag>>5)&1`, `axis=(tag>>3)&3`, `is16=(tag>>2)&1`, `isneg=(tag>>1)&1`; 16-bit big-endian magnitude if `is16` else 9-bit `((tag&1)<<8)|next_byte`; accumulates `cur_plane[axis]` in `[0..32767]`, dequantized via `bmin + (bmax - bmin) * (q / 32767.0)` (`0x00691DC2`).

---

## 4. `TMSG` (`lowdef.tms` / `highdef.tms`)

- **Header (`0x368` bytes)**:
  - `0x00`: `"TMSG"`, `0x04`: `u32 version = 3`, `0x08`: `"PC\0\0"`, `0x0C`: `u32 total_file_size`
  - `0x10..0x24`: `u32 grid_x`, `u32 grid_y` (`3×3` lowdef, `6×6` highdef), `u32 sub_divs` (`8`), `f32 tile_w`, `f32 tile_h` (`655360.0` / `327680.0`)
  - `0x24..0x3C`: `off1, sz1` (`Sec1` tile descriptors), `off2, sz2` (`Sec2` sub-patches), `off3, sz3` (`Sec3` mesh buffers)
  - `0x3C`: VertexType string (`"$/M3D/System/VertexType/TVertex_PositionIn4w_4w__NormalIn01_4ubn"`)
  - `0x23C..0x254`: `f32[3] BBoxMin`, `f32[3] BBoxMax`
  - `0x254..0x260`: `off4, sz4` (`Sec4`, `548` zero bytes on `lowdef.tms`), `off5` (`Sec5`, empty -> followed by closing `"TMSG"` tag)
- **`Sec1` (48 bytes / tile)**:
  - `flags` (`bit 0` = 16-bit ground `ibuf`, `bit 1` = 16-bit water `blk3`, `bit 2` = 32-byte wide `Sec2` entries when `icnt >= 65536`), `(vbuf_off, vbuf_sz, vcnt)`, `(ibuf_off, ibuf_sz, icnt)`, `(blk3_off, blk3_sz, b3cnt)`, `(sec2_off, sec2_sz)`.
- **`Sec2` (`8×8 = 64` sub-patches / tile)**:
  - Compact (`flags & 4 == 0`, 20 B): `6 × u16` (`base_v, n_v, base_i, n_i, base_b3, n_b3`) + `2 × f32` (`min_z, max_z`).
  - Wide (`flags & 4 != 0`, 32 B): `6 × u32` + `2 × f32`.
- **`Sec3` — `VBUF` (`0x005EFB70` / `0x00599BD0` / `0x00599C40` / `0x005F1120`)**:
  - `"VBUF"` + `<HBHHB` (`hdr_sz=8, ver=0xA1, stride=12, n_subp=2, pred_mode`).
  - **Native Mode 0 (`pred_mode=0`)**: skips prediction block; each `"SUBP"` has `<HBBBHHHB` (`hdr_sz=12, p0=elem_sz, comp, enc=0, elem_sz, attr_off, extra=0, pad=0`) + `u32 data_len` + 4-byte-aligned payload (`comp=0`: raw memcpy `0x00583EF0`; `comp=1`: `u32 uncomp_sz + zlib` `0x00587B50`), scatter-copied straight into the vertex buffer (`0x005CDAF0`/`0x005CDBA0`).
  - **Vertex Attributes (`opengl.shc` verified)**:
    - `PositionIn4w_4w` (`+0`, 8 B, `<hhhh`): signed `int16` in `[0..32767]`, `world = lerp(BBoxMin, BBoxMax, ivec4(pos)/32767.0)`, `w = 0`.
    - `NormalIn01_4ubn` (`+8`, 4 B, `<BBBB`): `uint8` in `[0..255]`, `normal = (vec3(n)/255.0) * 2.0 - 1.0`.
- **`Sec3` — `IBUF` & `blk3` (`0x005BB550`)**: `u32 uncomp_sz` + zlib-compressed prefix-delta `u16` (if flag bit set) or `u32` indices.

---

## 5. `TGV` v2 & `TMST` + `FAT0`

- **`TGV` v2**: `<IIIIIIHH` (`ver=2, is_z, w, h, img_w, img_h, mips, fmt_len`), ASCII format string (`L16_LIN`, `DXT1_SRGB`, `DXT5_LIN`) padded to 4-byte alignment (`((fmt_len + 3) & ~3)`), `16B MD5`, `mips × u32 offsets`, `mips × u32 sizes`. Compressed mips start with `"ZIPO" + u32 uncomp_sz + zlib(Z_SYNC_FLUSH)`.
- **`TMST`**: `0x50`-byte header (`"TMST"`, `ver=4`, `"PC\0\0"`, `file_sz`, `chunk_id`, `gx, gy, max_lod`, `chunk_file_sz`, `tbl_off=0x50`, `tbl_sz`, sub-headers), followed by `(u32 offset, u32 size)` pairs into `.tmst_chunk_pc` (which starts with the matching 4-byte `chunk_id`), closed by `"TMST"`. Entry 0 is a raw root `TGV`; entries `1..N-1` are `FAT0` containers (`"FAT0"`, `u32 count`, `count × (u32 off, u32 sz)`, inner `TGV`s).

---

## 6. `leveldesign.scenario`, `effetmap.xyz`, & `TRAD (.dic)`

- **`leveldesign.scenario`**: 28-byte `"SCENARIO\r\n..."` header + `u32 ver(4)` + `u32 type(3)` + `AREA` polygon meshes + embedded `EUG0/CNDF` (`PlayableSector`, `SectorLink_Wargame`, `UnitSpawnPosition_Wargame`).
- **`effetmap.xyz`**: 28-byte header (`"XYZ0"` + big-endian Py2.5 magic `0a 0d f2 b3` + big-endian `>I` uncompressed marshal size + `16B` source MD5) followed by `zlib`-compressed Python 2.5 `marshal` code object (starts directly with `'c'`). Uses a tiny declarative subset of Python 2.5 opcodes (`LOAD_CONST`, `LOAD_NAME`, `LOAD_GLOBAL`, `LOAD_FAST`, `LOAD_ATTR`, `BUILD_LIST`, `IMPORT_NAME`, `STORE_NAME`, `STORE_FAST`, `STORE_ATTR`, `DELETE_NAME`, `CALL_FUNCTION`, `MAKE_FUNCTION`, `RETURN_VALUE`).
- **`TRAD` (`.dic`)**: `"TRAD"` + `u32 count` + `count × (8B hash, u32 byte_offset, u32 char_len)` + concatenated UTF-16LE strings.

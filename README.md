# WGRD Strategic Map Compiler (`wgrd-stratmap-compiler`)

Open-source binary codec library and strategic campaign map (`CampDyn`) compiler for **Wargame: Red Dragon** (Eugen Systems IRISZOOM Engine, Steam Build `131544`).

> **Zero external dependencies for all core binary codecs** (100% pure Python 3.10+ standard library). Optional `Pillow` / `numpy` add-ons can be installed for satellite imagery & DEM raster conversion.

## Supported Formats (100% Reverse-Engineered & Verified)

| Module | File / Container | Read | Write | Verification Status |
| :--- | :--- | :---: | :---: | :--- |
| `edat.py` | `.dat` (`edat` v2 archives) | ✅ | ✅ | Byte-exact round-trip on all 47 files (105 MB) of `CampDyn_2nd_Korean_War_v11.dat` |
| `cndf.py` | `.ndfbin` (`EUG0/CNDF` + `IMPR` tree + raw deflate) | ✅ | ✅ | Byte-exact wrapper round-trip + full parser across `mapinfo`, `ndfscripting`, `leveldesign.scenario` |
| `kdt.py` | `leveldesign.kdt` / `occlusioninfo_terrainonly.kdt` (`TStreamedMeshKdTree`) | ✅ | ✅ | Predictor-tree verts + MTF nibble indices + compressed KD-tree subtrees + delta-varint `TriangleIndexLists`; 235/235 raycast-verified |
| `tmsg.py` | `lowdef.tms` / `highdef.tms` (`TMSG` terrain meshes) | ✅ | ✅ | Mode-0 `VBUF` (`pred_mode=0`, `SUBP enc=0`, zlib) + delta `IBUF`/`blk3` + 20B/32B `Sec2` sub-patches + shader-exact `int16/32767.0` positions |
| `tgv.py` | `.tgv_pc` (`TGV` v2 + `ZIPO` zlib, `L16_LIN`, `DXT1_SRGB`, `DXT5_LIN`) | ✅ | ✅ | Verified against `heightfieldhighdef.tgv_pc` (`3840×3840 L16_LIN`), `div_map.tgv_pc` (`4096×4096 DXT5_LIN`), and `TMST` DXT1 tiles |
| `tmst.py` | `lowdef/highdef.tmst_pc` + `*.tmst_chunk_pc` (`TMST` + `FAT0`) | ✅ | ✅ | Verified 190-tile `lowdef` (`1+9+36+144`) & 181-tile `highdef` (`1+36+144`) pyramids |
| `scenario.py` | `leveldesign.scenario` (`SCENARIO` + `AREA` + embedded `CNDF`) | ✅ | ✅ | Verified sector polygons (`AREA`), `PlayableSector`, `SectorLink_Wargame`, `UnitSpawnPosition_Wargame` |
| `effetmap.py` | `effetmap.xyz` (`XYZ0` + Python 2.5 `marshal` bytecode) | ✅ | ✅ | Decompiles & recompiles full 5,096-line `CampDyn_2nd_Korean_War` campaign script with 100% AST equivalence |
| `dic.py` | `leveldesignlocalisation.dic` (`TRAD` UTF-16LE string table) | ✅ | ✅ | Byte-exact round-trip on vanilla `.dic` |

See [docs/FORMATS.md](docs/FORMATS.md) for the complete binary specification of every format.

## Quick Start

```bash
# Install in editable mode (no external dependencies required)
pip install -e .

# Inspect a vanilla .dat archive
wgrd-mapc inspect "C:\Program Files (x86)\Steam\steamapps\common\Wargame Red Dragon\Maps\WarGame\PC\CampDyn_2nd_Korean_War_v11.dat"

# Decompile a campaign script (effetmap.xyz -> readable Python)
wgrd-mapc decompile-script effetmap.xyz effetmap.py

# Compile a modified Python campaign script back into Python 2.5 effetmap.xyz
wgrd-mapc compile-script effetmap.py effetmap_out.xyz

# Build the minimal example strategic map project
wgrd-mapc build examples/minimal_campaign/map.json -o out/minimal_test

# Run unit tests
python -m unittest discover -s tests -v
```

## Architecture & Workflow for New Strategic Maps

A custom strategic campaign map (e.g., *Merged Korean Peninsula + Western Japan — Red/Pact Side*) compiles from human-editable source assets into three game outputs:

1. **Map Archive (`CampDyn_<Name>_v11.dat`)**:
   - `output\heightfieldhighdef.tgv_pc` (`3840×3840 L16_LIN` heightmap)
   - `output\lowdef.tms` (`3×3` tiles) & `output\highdef.tms` (`6×6` tiles)
   - `output\lowdef.tmst_pc` / `lowdef.tmst_chunk_pc` & `output\highdef.tmst_pc` / `highdef.tmst_chunk_pc` (DXT1 terrain satellite texture pyramids)
   - `output\occlusioninfo_terrainonly.kdt` (terrain raycast KD-tree)
   - `output\mapinfo.win` (boilerplate strategic `1,966,080 × 1,966,080` map descriptor)
2. **Strategic Scenario & Zone Hit-Test (`DataMap.dat` overlay)**:
   - `map\scenario\campdyn_<name>\leveldesign.scenario` (`AREA` sector meshes + embedded `CNDF` topology)
   - `map\scenario\campdyn_<name>\campagnedynamiquezone\leveldesign.kdt` (zone-ID picking mesh with `Z = zone_idx * 1000.0`)
3. **Campaign Script & Localisation (`ZZ_Win.dat` overlay)**:
   - `pc\python\0110\map\scenario\campdyn_<name>\scriptingforalternative1\effetmap.xyz`
   - `pc\localisation\<lang>\map\scenario\campdyn_<name>\leveldesignlocalisation.dic`

## Safety Note

This compiler **never modifies your Steam installation in-place** unless you explicitly export or copy built archives into a backed-up game directory. All tests are read-only against vanilla game files.

## Roadmap

- [x] Reverse-engineer & round-trip verify all 9 strategic map binary codecs (`edat`, `CNDF`, `KDT`, `TMSG`, `TGV`, `TMST`, `scenario`, `effetmap.xyz`, `TRAD`)
- [x] Pure-Python compiler CLI & unit test suite
- [ ] In-game smoke test of a rebuilt `CampDyn` map inside `WarGame3.exe` (verify live rendering of Mode-0 `VBUF` + rebuilt `KDT` + compiled `effetmap.xyz`)
- [ ] Real-world DEM (SRTM/ETOPO) + satellite imagery (DXT1 fast compressor) importer
- [ ] GeoJSON sector polygon -> `AREA` + `leveldesign.kdt` + `leveldesign.scenario` pipeline
- [ ] Example mod project: *2nd Korean War — Red Side + Western Japan Extended Theater*

"""High-level strategic campaign map (`CampDyn`) project compiler."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .dic import hash_token, write_dic
from .edat import write_edat
from .effetmap import compile_effetmap_xyz
from .kdt import write_kdt
from .scenario import polygon_to_zone_mesh
from .tgv import encode_l16_heightfield
from .tmsg import build_tmsg_from_heightgrid
from .tmst import build_solid_tmst


def _synth_heightgrid(size: int, max_z: float, water_z: float) -> List[List[float]]:
    grid: List[List[float]] = []
    for y in range(size):
        row: List[float] = []
        ny = (y / max(1, size - 1)) * 2.0 - 1.0
        for x in range(size):
            nx = (x / max(1, size - 1)) * 2.0 - 1.0
            r = math.sqrt(nx * nx + ny * ny)
            h = max(0.0, 1.0 - r * 1.15) * max_z
            h += 0.15 * max_z * math.sin(nx * 4.0) * math.cos(ny * 4.0)
            row.append(max(water_z * 0.25, h))
        grid.append(row)
    return grid


def build_project(manifest_path: str | Path, out_dir: str | Path) -> Dict[str, Path]:
    """Compile a JSON strategic map manifest into WGRD binary artifacts.

    Outputs under `out_dir`:
      - `CampDyn_<name>_v11.dat`: terrain meshes (`lowdef.tms`, `highdef.tms`), heightfield TGV,
        TMST+FAT0 texture pyramids, and terrain occlusion KDT.
      - `leveldesign.kdt`: zone-picking KD-tree (`Z = zone_idx * 1000.0`).
      - `effetmap.xyz`: compiled Python 2.5 campaign script (if `script` is configured).
      - `leveldesignlocalisation.dic`: compiled `TRAD` string table (if `strings` is configured).
    """
    mpath = Path(manifest_path)
    cfg: Dict[str, Any] = json.loads(mpath.read_text(encoding="utf-8"))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    name = cfg["name"]
    world_size = float(cfg.get("world_size", 1966080.0))
    max_z = float(cfg.get("max_elevation", 28000.0))
    water_z = float(cfg.get("water_level", 4000.0))
    hf_res = int(cfg.get("heightfield_res", 128))

    hgrid = _synth_heightgrid(hf_res, max_z, water_z)
    hgrid_u16 = [[int(round(min(max_z, max(0.0, z)) / max_z * 65535.0)) for z in row] for row in hgrid]

    low_tms = build_tmsg_from_heightgrid(
        hgrid,
        grid_n=3,
        world_size=world_size,
        sub_divs=8,
        cells_per_patch=int(cfg.get("lowdef_cells_per_patch", 2)),
        water_level=water_z,
    )
    high_tms = build_tmsg_from_heightgrid(
        hgrid,
        grid_n=6,
        world_size=world_size,
        sub_divs=8,
        cells_per_patch=int(cfg.get("highdef_cells_per_patch", 2)),
        water_level=water_z,
    )
    hf_tgv = encode_l16_heightfield(hgrid_u16)
    low_tmst_idx, low_tmst_chk = build_solid_tmst(grid_n=3, max_lod=3, rgb=(68, 92, 64))
    high_tmst_idx, high_tmst_chk = build_solid_tmst(grid_n=6, max_lod=2, rgb=(68, 92, 64))

    # Build terrain occlusion KDT from coarse height grid
    kdt_n = min(32, hf_res)
    t_verts: List[Tuple[float, float, float]] = []
    t_tris: List[Tuple[int, int, int]] = []
    for y in range(kdt_n):
        wy = (y / (kdt_n - 1)) * world_size
        gy = int(round((y / (kdt_n - 1)) * (hf_res - 1)))
        for x in range(kdt_n):
            wx = (x / (kdt_n - 1)) * world_size
            gx = int(round((x / (kdt_n - 1)) * (hf_res - 1)))
            t_verts.append((wx, wy, hgrid[gy][gx]))
    for y in range(kdt_n - 1):
        for x in range(kdt_n - 1):
            v00 = y * kdt_n + x
            t_tris.append((v00, v00 + 1, v00 + kdt_n + 1))
            t_tris.append((v00, v00 + kdt_n + 1, v00 + kdt_n))
    occ_kdt = write_kdt(t_verts, t_tris)

    dat_files: Dict[str, bytes] = {
        r"output\lowdef.tms": low_tms,
        r"output\highdef.tms": high_tms,
        r"output\heightfieldhighdef.tgv_pc": hf_tgv,
        r"output\lowdef.tmst_pc": low_tmst_idx,
        r"output\lowdef.tmst_chunk_pc": low_tmst_chk,
        r"output\highdef.tmst_pc": high_tmst_idx,
        r"output\highdef.tmst_chunk_pc": high_tmst_chk,
        r"output\occlusioninfo_terrainonly.kdt": occ_kdt,
    }
    dat_path = write_edat(dat_files, out / f"CampDyn_{name}_v11.dat")
    outputs: Dict[str, Path] = {"map_dat": dat_path}

    # Zone picking KDT from sector polygons
    sectors_cfg = cfg.get("sectors", [])
    if sectors_cfg:
        polys = [(int(s["zone_id"]), [tuple(pt) for pt in s["polygon"]]) for s in sectors_cfg]
        zv, zt = polygon_to_zone_mesh(polys, z_step=1000.0)
        z_kdt_path = out / "leveldesign.kdt"
        z_kdt_path.write_bytes(write_kdt(zv, zt))
        outputs["zone_kdt"] = z_kdt_path

    # Campaign script -> effetmap.xyz
    script_rel = cfg.get("script")
    if script_rel:
        script_src = (mpath.parent / script_rel).read_text(encoding="utf-8")
        xyz_path = out / "effetmap.xyz"
        xyz_path.write_bytes(compile_effetmap_xyz(script_src, filename="effetmap.py"))
        outputs["effetmap_xyz"] = xyz_path

    # Localisation strings -> leveldesignlocalisation.dic
    strings_cfg: Dict[str, str] = cfg.get("strings", {})
    if strings_cfg:
        dic_entries = [(hash_token(k), v) for k, v in strings_cfg.items()]
        dic_path = out / "leveldesignlocalisation.dic"
        dic_path.write_bytes(write_dic(dic_entries))
        outputs["dic"] = dic_path

    return outputs

"""Comprehensive unit & integration tests for all WGRD strategic map binary codecs."""
from __future__ import annotations

import ast
import math
import os
import tempfile
import unittest
from pathlib import Path

from wgrd_stratmap.builder import build_project
from wgrd_stratmap.cndf import CndfDocument, read_cndf_chunks, write_cndf_chunks
from wgrd_stratmap.dic import hash_token, read_dic, write_dic
from wgrd_stratmap.edat import EdatArchive, read_edat, write_edat
from wgrd_stratmap.effetmap import compile_effetmap_xyz, decompile_effetmap_xyz
from wgrd_stratmap.kdt import decode_mtf_indices, encode_mtf_indices, read_kdt, write_kdt
from wgrd_stratmap.scenario import parse_scenario, polygon_to_zone_mesh
from wgrd_stratmap.tgv import TgvTexture, encode_l16_heightfield, encode_solid_dxt1, read_tgv, write_tgv
from wgrd_stratmap.tmsg import build_tmsg_from_heightgrid, read_tmsg_mode0
from wgrd_stratmap.tmst import build_solid_tmst, read_tmst

STEAM_WGRD = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Wargame Red Dragon")


class TestOfflineCodecs(unittest.TestCase):
    def test_edat_roundtrip(self) -> None:
        files = {
            r"output\a.bin": b"hello world" * 100,
            r"output\sub\b.txt": b"eugen systems",
            r"root.dat": bytes(range(256)),
        }
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "test.dat"
            write_edat(files, out)
            got = read_edat(out)
            self.assertEqual(got, files)

    def test_dic_roundtrip(self) -> None:
        entries = [
            (hash_token("SEOUL"), "Seoul / 首尔"),
            (hash_token("PYONGYANG"), "Pyongyang / 平壤"),
            (hash_token("OSAKA"), "Osaka / 大阪"),
        ]
        blob = write_dic(entries)
        self.assertEqual(read_dic(blob), entries)

    def test_mtf_indices_roundtrip(self) -> None:
        seq = [0, 1, 2, 0, 3, 1, 4, 3, 0, 500, 501, 502, 12, 13, 14, 1500, 1499, 10]
        enc = encode_mtf_indices(seq)
        dec = decode_mtf_indices(enc, len(seq))
        self.assertEqual(dec, seq)

    def test_kdt_zone_build_decode_raycast(self) -> None:
        polys = [
            (0, [(0.0, 0.0), (100000.0, 0.0), (100000.0, 100000.0), (0.0, 100000.0)]),
            (1, [(100000.0, 0.0), (200000.0, 0.0), (200000.0, 100000.0), (100000.0, 100000.0)]),
            (2, [(0.0, 100000.0), (200000.0, 100000.0), (200000.0, 200000.0), (0.0, 200000.0)]),
        ]
        verts, tris = polygon_to_zone_mesh(polys, z_step=1000.0)
        blob = write_kdt(verts, tris)
        kdt = read_kdt(blob)
        self.assertEqual(len(kdt.triangles), len(tris))
        self.assertIn(0, [round(z) for z in kdt.raycast_vertical(50000.0, 50000.0)])
        self.assertIn(1000, [round(z) for z in kdt.raycast_vertical(150000.0, 50000.0)])
        self.assertIn(2000, [round(z) for z in kdt.raycast_vertical(100000.0, 150000.0)])

    def test_tmsg_mode0_roundtrip(self) -> None:
        N = 48
        hgrid = [
            [4000.0 + 12000.0 * (0.5 + 0.5 * math.sin(x / 7.0) * math.cos(y / 7.0)) for x in range(N)]
            for y in range(N)
        ]
        blob = build_tmsg_from_heightgrid(hgrid, grid_n=3, sub_divs=8, cells_per_patch=2, water_level=6000.0)
        mesh = read_tmsg_mode0(blob)
        self.assertEqual(len(mesh.tiles), 9)
        self.assertTrue(all(len(t.vertices) > 0 and len(t.indices) > 0 for t in mesh.tiles))
        self.assertTrue(any(len(t.water_indices) > 0 for t in mesh.tiles))

    def test_tgv_and_tmst_roundtrip(self) -> None:
        grid = [[(x * 512 + y * 512) & 0xFFFF for x in range(32)] for y in range(32)]
        hf_blob = encode_l16_heightfield(grid)
        tex = read_tgv(hf_blob)
        self.assertEqual((tex.width, tex.height, tex.pixel_format), (32, 32, "L16_LIN"))
        self.assertEqual(len(tex.mips[0]), 32 * 32 * 2)

        idx_b, chk_b = build_solid_tmst(grid_n=3, max_lod=2, tile_px=64)
        pyr = read_tmst(idx_b, chk_b)
        self.assertEqual((pyr.grid_x, pyr.grid_y, pyr.max_lod), (3, 3, 2))
        self.assertEqual(len(pyr.fat_entries), 9 + 36)
        root_t = read_tgv(pyr.root_tgv)
        self.assertEqual(root_t.pixel_format, "DXT1_SRGB")

    def test_effetmap_py25_roundtrip(self) -> None:
        src = (
            "import test_mod\n"
            "IR_1 = Foo(Name='Red', Value=-42, Items=[1, 2, 3])\n"
            "IR_1.Flag = True\n"
            "def launch(launcher):\n"
            "    import sub.mod\n"
            "    return sub.mod.run(launcher, [IR_1])\n"
        )
        xyz = compile_effetmap_xyz(src)
        rt = decompile_effetmap_xyz(xyz)
        self.assertEqual(ast.dump(ast.parse(src)), ast.dump(ast.parse(rt)))

    def test_full_minimal_project_build(self) -> None:
        manifest = Path(__file__).resolve().parents[1] / "examples" / "minimal_campaign" / "map.json"
        with tempfile.TemporaryDirectory() as td:
            out = build_project(manifest, td)
            self.assertIn("map_dat", out)
            self.assertIn("zone_kdt", out)
            self.assertIn("effetmap_xyz", out)
            self.assertIn("dic", out)
            arc = EdatArchive(out["map_dat"])
            self.assertEqual(len(arc.list_files()), 8)
            kdt = read_kdt(out["zone_kdt"].read_bytes())
            self.assertIn(0, [round(z) for z in kdt.raycast_vertical(500000.0, 1300000.0)])
            self.assertIn(1000, [round(z) for z in kdt.raycast_vertical(500000.0, 500000.0)])


@unittest.skipUnless(STEAM_WGRD.exists(), "Local Steam Wargame: Red Dragon install not found")
class TestVanillaGameReadOnlyVerification(unittest.TestCase):
    def test_vanilla_kdt_and_scenario_and_dic_and_effetmap(self) -> None:
        dm = EdatArchive(STEAM_WGRD / r"Data\WarGame\PC\48574\DataMap.dat")
        # 1. CNDF byte-exact wrapper + KDT full decode & rebuild raycast
        dbg_kdt_raw = dm.read_file(r"map\scenario\campdyn_debug\campagnedynamiquezone\leveldesign.kdt")
        self.assertEqual(write_cndf_chunks(read_cndf_chunks(dbg_kdt_raw)), dbg_kdt_raw)
        orig_kdt = read_kdt(dbg_kdt_raw)
        self.assertEqual(len(orig_kdt.triangles), 235)
        self.assertEqual(sorted(set(round(v[2]) for v in orig_kdt.vertices)), [i * 1000 for i in range(16)])

        rebuilt = read_kdt(write_kdt(orig_kdt.vertices, orig_kdt.triangles, orig_kdt.bmin, orig_kdt.bmax))
        for a, b, c in orig_kdt.triangles:
            cx = (orig_kdt.vertices[a][0] + orig_kdt.vertices[b][0] + orig_kdt.vertices[c][0]) / 3.0
            cy = (orig_kdt.vertices[a][1] + orig_kdt.vertices[b][1] + orig_kdt.vertices[c][1]) / 3.0
            ez = round((orig_kdt.vertices[a][2] + orig_kdt.vertices[b][2] + orig_kdt.vertices[c][2]) / 3.0)
            self.assertIn(ez, [round(z) for z in rebuilt.raycast_vertical(cx, cy)])

        # 2. Scenario embedded CNDF extraction
        scen = parse_scenario(dm.read_file(r"map\scenario\campdyn_2nd_korean_war\leveldesign.scenario"))
        self.assertGreater(len(scen.sectors), 30)
        self.assertGreater(len(scen.links), 80)

        # 3. DIC byte-exact round-trip & 2KW effetmap.xyz 5,096-line AST round-trip
        zz = EdatArchive(STEAM_WGRD / r"Data\WarGame\PC\48574\ZZ_Win.dat")
        dic_raw = zz.read_file(r"pc\localisation\us\map\scenario\campdyn_2nd_korean_war\leveldesignlocalisation.dic")
        self.assertEqual(write_dic(read_dic(dic_raw)), dic_raw)

        xyz_raw = zz.read_file(r"pc\python\0110\map\scenario\campdyn_2nd_korean_war\scriptingforalternative1\effetmap.xyz")
        src1 = decompile_effetmap_xyz(xyz_raw)
        xyz_rt = compile_effetmap_xyz(src1)
        src2 = decompile_effetmap_xyz(xyz_rt)
        self.assertEqual(ast.dump(ast.parse(src1)), ast.dump(ast.parse(src2)))

        # 4. Vanilla TGV & TMST read verification
        m2kw = EdatArchive(STEAM_WGRD / r"Maps\WarGame\PC\CampDyn_2nd_Korean_War_v11.dat")
        hf = read_tgv(m2kw.read_file(r"output\heightfieldhighdef.tgv_pc"))
        self.assertEqual((hf.width, hf.height, hf.pixel_format), (3840, 3840, "L16_LIN"))
        self.assertEqual(len(hf.mips[0]), 3840 * 3840 * 2)

        pyr = read_tmst(
            m2kw.read_file(r"output\lowdef.tmst_pc"),
            m2kw.read_file(r"output\lowdef.tmst_chunk_pc"),
        )
        self.assertEqual((pyr.grid_x, pyr.grid_y, pyr.max_lod), (3, 3, 3))
        self.assertEqual(len(pyr.fat_entries), 189)
        root_t = read_tgv(pyr.root_tgv)
        self.assertEqual((root_t.width, root_t.height, root_t.pixel_format), (512, 512, "DXT1_SRGB"))


if __name__ == "__main__":
    unittest.main()

"""Command-line interface for `wgrd-stratmap-compiler` (`wgrd-mapc`)."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import List, Optional

from .builder import build_project
from .edat import EdatArchive, write_edat
from .effetmap import compile_effetmap_xyz, decompile_effetmap_xyz
from .kdt import read_kdt


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wgrd-mapc",
        description="Open-source Wargame: Red Dragon Strategic Map (CampDyn) Compiler",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="List entries inside an edat v2 .dat archive")
    p_ins.add_argument("dat_file", type=Path)

    p_unp = sub.add_parser("unpack", help="Extract all files from an edat v2 .dat archive")
    p_unp.add_argument("dat_file", type=Path)
    p_unp.add_argument("-o", "--output", type=Path, required=True)

    p_pck = sub.add_parser("pack", help="Pack a directory into an edat v2 .dat archive")
    p_pck.add_argument("input_dir", type=Path)
    p_pck.add_argument("-o", "--output", type=Path, required=True)

    p_dec = sub.add_parser("decompile-script", help="Decompile effetmap.xyz to Python source")
    p_dec.add_argument("xyz_file", type=Path)
    p_dec.add_argument("py_out", type=Path)

    p_cmp = sub.add_parser("compile-script", help="Compile Python source to Python 2.5 effetmap.xyz")
    p_cmp.add_argument("py_file", type=Path)
    p_cmp.add_argument("xyz_out", type=Path)

    p_kdt = sub.add_parser("inspect-kdt", help="Decode and summarize a TStreamedMeshKdTree (.kdt) file")
    p_kdt.add_argument("kdt_file", type=Path)

    p_bld = sub.add_parser("build", help="Compile a strategic map JSON manifest into binary outputs")
    p_bld.add_argument("manifest", type=Path)
    p_bld.add_argument("-o", "--output", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "inspect":
        arc = EdatArchive(args.dat_file)
        files = arc.list_files()
        total = sum(arc.entries[k][1] for k in files)
        print(f"{args.dat_file.name}: {len(files)} files, {total:,} bytes")
        for k in files:
            _, sz, _ = arc.entries[k]
            print(f"  {sz:12,d}  {k}")
        return 0

    if args.cmd == "unpack":
        arc = EdatArchive(args.dat_file)
        for k, data in arc.read_all().items():
            dst = args.output / Path(k.replace("\\", "/"))
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        print(f"Extracted {len(arc.entries)} files -> {args.output}")
        return 0

    if args.cmd == "pack":
        files = {}
        for p in sorted(args.input_dir.rglob("*")):
            if p.is_file():
                rel = str(p.relative_to(args.input_dir)).replace("/", "\\")
                files[rel] = p.read_bytes()
        write_edat(files, args.output)
        print(f"Packed {len(files)} files -> {args.output}")
        return 0

    if args.cmd == "decompile-script":
        src = decompile_effetmap_xyz(args.xyz_file.read_bytes())
        args.py_out.parent.mkdir(parents=True, exist_ok=True)
        args.py_out.write_text(src, encoding="utf-8")
        print(f"Decompiled {len(src.splitlines())} lines -> {args.py_out}")
        return 0

    if args.cmd == "compile-script":
        blob = compile_effetmap_xyz(args.py_file.read_text(encoding="utf-8"), filename=args.py_file.name)
        args.xyz_out.parent.mkdir(parents=True, exist_ok=True)
        args.xyz_out.write_bytes(blob)
        print(f"Compiled {len(blob):,} bytes -> {args.xyz_out}")
        return 0

    if args.cmd == "inspect-kdt":
        kdt = read_kdt(args.kdt_file.read_bytes())
        zs = sorted(set(round(v[2]) for v in kdt.vertices))
        print(f"{args.kdt_file.name}: {len(kdt.vertices)} verts, {len(kdt.triangles)} tris, {len(kdt.subtree_nodes)} subtree nodes")
        print(f"  BBoxMin={kdt.bmin}, BBoxMax={kdt.bmax}")
        print(f"  Distinct rounded Z levels ({len(zs)}): {zs[:20]}")
        return 0

    if args.cmd == "build":
        res = build_project(args.manifest, args.output)
        for k, p in res.items():
            print(f"  [{k}] {p} ({p.stat().st_size:,} B)")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

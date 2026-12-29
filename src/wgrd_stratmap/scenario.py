"""Eugen Systems `leveldesign.scenario` (SCENARIO + AREA + embedded CNDF) parser."""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

from .cndf import CndfDocument


@dataclass
class ScenarioSummary:
    area_bytes_len: int
    embedded_cndf_offset: int
    sectors: List[Dict[str, Any]] = field(default_factory=list)
    links: List[Dict[str, Any]] = field(default_factory=list)
    spawns: List[Dict[str, Any]] = field(default_factory=list)
    all_objects_count: int = 0


def parse_scenario(data: bytes) -> ScenarioSummary:
    """Parse a strategic `leveldesign.scenario` file and extract sectors, links, and spawns."""
    if not data.startswith(b"SCENARIO"):
        raise ValueError("Not a WGRD leveldesign.scenario file")
    eug_off = data.find(b"EUG0")
    if eug_off < 0:
        raise ValueError("No embedded EUG0/CNDF found inside leveldesign.scenario")

    doc = CndfDocument(data[eug_off:])
    sectors: List[Dict[str, Any]] = []
    links: List[Dict[str, Any]] = []
    spawns: List[Dict[str, Any]] = []

    for obj in doc.objects:
        cls = obj["class"]
        if "PlayableSector" in cls:
            sectors.append(obj)
        elif "SectorLink" in cls:
            links.append(obj)
        elif "SpawnPosition" in cls:
            spawns.append(obj)

    return ScenarioSummary(
        area_bytes_len=eug_off,
        embedded_cndf_offset=eug_off,
        sectors=sectors,
        links=links,
        spawns=spawns,
        all_objects_count=len(doc.objects),
    )


def polygon_to_zone_mesh(
    polygons: List[Tuple[int, List[Tuple[float, float]]]],
    z_step: float = 1000.0,
) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]]]:
    """Fan-triangulate simple convex/star polygons into a KDT zone mesh (`Z = zone_idx * 1000.0`)."""
    verts: List[Tuple[float, float, float]] = []
    tris: List[Tuple[int, int, int]] = []
    for zone_idx, ring in polygons:
        if len(ring) < 3:
            continue
        z = float(zone_idx) * z_step
        base = len(verts)
        for x, y in ring:
            verts.append((float(x), float(y), z))
        for i in range(1, len(ring) - 1):
            tris.append((base, base + i, base + i + 1))
    return verts, tris

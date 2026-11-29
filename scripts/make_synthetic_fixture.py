"""Generate schematic DXF inputs and independent generator-reference data.

Synthetic fixtures are for development/demo only, not real engineering cases.
Ground truth is exported from design parameters, never from recognition output.
"""
from __future__ import annotations

import csv
import html
import json
import math
from pathlib import Path

import ezdxf
from ezdxf import units

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "synthetic_dev"
COLORS = {"wall": "#536477", "column": "#c77736", "beam": "#9061aa",
          "slab": "#dce7ec", "door": "#20966e", "window": "#2985bb"}


def generate(name, length, width, angle=0, offset=(0, 0), neutral_layers=False,
             missing_dimensions=False):
    folder = OUT / name
    folder.mkdir(parents=True, exist_ok=True)
    doc = ezdxf.new("R2010")
    doc.units = units.MM
    doc.header["$MEASUREMENT"] = 1
    doc.layers.new("ANNOTATION", dxfattribs={"color": 7})
    for i, category in enumerate(COLORS, 1):
        doc.layers.new(f"G{i}" if neutral_layers else category.upper(),
                       dxfattribs={"color": i})
    msp = doc.modelspace()
    radians = math.radians(angle)

    def xy(x, y):
        return (round(offset[0] + x * math.cos(radians) - y * math.sin(radians), 6),
                round(offset[1] + x * math.sin(radians) + y * math.cos(radians), 6))

    def text(value, x, y, height=110):
        return msp.add_text(value, dxfattribs={"height": height, "insert": xy(x, y),
                            "rotation": angle, "layer": "ANNOTATION"})

    specs = []

    def add(cid, category, x, y, l, w, h, z=0, host=""):
        specs.append(dict(component_id=cid, category=category, x=x, y=y,
                          length=l, width=w, height=h, z=z, host_id=host))

    # Gross wall footprints; door/window symbols designate openings to cut later.
    add("S1", "slab", 0, 0, length, width, None if missing_dimensions else 150, -150)
    add("W1", "wall", 0, 0, length, 200, 3000)
    add("W2", "wall", 0, width - 200, length, 200, 3000)
    add("W3", "wall", 0, 200, 200, width - 400, 3000)
    add("W4", "wall", length - 200, 200, 200, width - 400,
        None if missing_dimensions else 3000)
    for i, (x, y) in enumerate([(200, 200), (length - 600, 200),
                               (200, width - 600), (length - 600, width - 600)], 1):
        add(f"C{i}", "column", x, y, 400, 400, 3000)
    add("B1", "beam", 200, 250, length - 400, 300, 500, 2500)
    add("B2", "beam", 200, width - 550, length - 400, 300, 500, 2500)
    add("D1", "door", 1200, 0, 900, 200, 2100, 0, "W1")
    add("N1", "window", length / 2 - 750, width - 200, 1500, 200, 1500, 900, "W2")

    rows, polygons = [], []
    for spec in specs:
        cid, category = spec["component_id"], spec["category"]
        x, y, l, w = (spec[k] for k in ("x", "y", "length", "width"))
        layer = f"G{list(COLORS).index(category) + 1}" if neutral_layers else category.upper()
        local = [(x, y), (x + l, y), (x + l, y + w), (x, y + w)]
        pts = [xy(*p) for p in local]
        if category in ("door", "window"):
            block = doc.blocks.new(cid + "_SYMBOL")
            block.add_lwpolyline([(0, 0), (l, 0), (l, w), (0, w)], close=True)
            if category == "door":
                block.add_line((0, 0), (0, l))
                block.add_arc((0, 0), l, 0, 90)
            else:
                block.add_line((0, w / 2), (l, w / 2))
            entity = msp.add_blockref(block.name, xy(x, y),
                                      dxfattribs={"rotation": angle, "layer": layer})
        else:
            entity = msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})
        id_label = text(cid, x + l / 2, y + w / 2, 100)
        height = spec["height"]
        annotation = text(
            f"{cid} {category.upper()} L={l:g} W={w:g} "
            f"H={height if height is not None else 'UNKNOWN'} Z={spec['z']} mm"
            + (f" HOST={spec['host_id']}" if spec["host_id"] else ""),
            0, -700 - len(rows) * 190)
        rows.append({
            "case_id": name, "dataset_kind": "synthetic_dev", "storey_id": "L1",
            "component_id": cid, "category": category,
            "x_mm": xy(x, y)[0], "y_mm": xy(x, y)[1], "z_mm": spec["z"],
            "length_mm": l, "width_mm": w, "height_mm": height,
            "rotation_deg": angle, "host_id": spec["host_id"],
            "expected_geometry_status": "unresolved" if height is None else "resolved",
            "source_entity_id": entity.dxf.handle,
            "id_label_entity_id": id_label.dxf.handle,
            "schedule_entity_id": annotation.dxf.handle,
            "footprint_mm": pts,
        })
        polygons.append((cid, category, pts))

    text("SYNTHETIC DEV / NOT REAL CONSTRUCTION DOCUMENTS", 0, width + 650, 180)
    text(f"{name} | units:mm | storey:L1 | angle:{angle}deg", 0, width + 350, 130)
    dim = msp.add_aligned_dim(p1=xy(0, 0), p2=xy(length, 0), distance=-400,
                              override={"dimtxt": 120, "dimasz": 80, "dimclrd": 7})
    dim.render()
    path = folder / "plan.dxf"
    doc.saveas(path)
    (folder / "reference.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    with (folder / "reference.csv").open("w", encoding="utf-8-sig", newline="") as file:
        columns = [k for k in rows[0] if k != "footprint_mm"]
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    make_preview(folder, name, polygons, rows)
    return {"case_id": name, "dataset_kind": "synthetic_dev", "input": f"{name}/plan.dxf",
            "component_count": len(rows), "categories": sorted(COLORS),
            "expected_unresolved_ids": [r["component_id"] for r in rows if r["height_mm"] is None],
            "rotation_deg": angle, "offset_mm": offset, "neutral_layers": neutral_layers}


def make_preview(folder, name, polygons, rows):
    coords = [p for _, _, pts in polygons for p in pts]
    xmin, xmax = min(p[0] for p in coords), max(p[0] for p in coords)
    ymin, ymax = min(p[1] for p in coords), max(p[1] for p in coords)
    scale = min(780 / (xmax - xmin), 440 / (ymax - ymin))

    def display(p):
        return (70 + (p[0] - xmin) * scale, 100 + (ymax - p[1]) * scale)

    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="1000" viewBox="0 0 1000 1000">',
           '<rect width="1000" height="1000" fill="#f8fafb"/>',
           '<g font-family="Arial, sans-serif" fill="#24394a">',
           f'<text x="40" y="35" font-size="23">{name} — SYNTHETIC DEV</text>',
           '<text x="40" y="62" font-size="14">Schematic fixture / mm / not a construction document / preview from generator</text>']
    for cid, category, pts in polygons:
        mapped = [display(p) for p in pts]
        points = " ".join(f"{x:.2f},{y:.2f}" for x, y in mapped)
        svg.append(f'<polygon points="{points}" fill="{COLORS[category]}" fill-opacity="0.45" stroke="{COLORS[category]}" stroke-width="2"/>')
        if category != "slab":
            x, y = display(((pts[0][0] + pts[2][0]) / 2, (pts[0][1] + pts[2][1]) / 2))
            if cid == "W1":
                y += 22
            elif cid == "W2":
                y -= 18
            elif cid == "W3":
                x -= 23
            elif cid == "W4":
                x += 23
            svg.append(f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="middle" font-size="12">{cid}</text>')
    svg.append('<text x="40" y="590" font-size="16">Generator reference schedule: ID / category / L x W x H / base Z / host</text>')
    for i, row in enumerate(rows):
        h = row["height_mm"] if row["height_mm"] is not None else "UNKNOWN"
        label = (f'{row["component_id"]} / {row["category"]} / {row["length_mm"]} x {row["width_mm"]} x {h}'
                 f' / Z={row["z_mm"]} / {row["host_id"] or "-"}')
        svg.append(f'<text x="40" y="{620 + i * 23}" font-size="14">{html.escape(label)}</text>')
    svg.append('<text x="40" y="958" font-size="13">Gross wall footprints include opening zones; door/window hosts are listed above.</text>')
    svg.append('</g></svg>')
    (folder / "preview.svg").write_text("\n".join(svg), encoding="utf-8")


def validate(manifest):
    for case in manifest:
        folder = OUT / case["case_id"]
        doc = ezdxf.readfile(folder / "plan.dxf")
        audit = doc.audit()
        assert not audit.errors and not audit.fixes, (case["case_id"], audit.errors, audit.fixes)
        assert doc.units == units.MM
        rows = json.loads((folder / "reference.json").read_text(encoding='utf-8'))
        assert len(rows) == 13 and len({r["category"] for r in rows}) == 6
        for row in rows:
            entity = doc.entitydb[row["source_entity_id"]]
            assert entity.dxftype() in {"LWPOLYLINE", "INSERT"}
            annotation = doc.entitydb[row["schedule_entity_id"]].dxf.text
            if row["height_mm"] is None:
                assert "H=UNKNOWN" in annotation
            if entity.dxftype() == "LWPOLYLINE":
                points = [(p[0], p[1]) for p in entity.get_points()]
            else:
                outline = next(e for e in entity.virtual_entities() if e.dxftype() == "LWPOLYLINE")
                points = [(p[0], p[1]) for p in outline.get_points()]
            for actual, expected in zip(points, row["footprint_mm"], strict=True):
                assert math.dist(actual, expected) < 1e-4
            assert abs(math.dist(points[0], points[1]) - row["length_mm"]) < 1e-4
            assert abs(math.dist(points[1], points[2]) - row["width_mm"]) < 1e-4
            if row["host_id"]:
                assert any(r["component_id"] == row["host_id"] and r["category"] == "wall" for r in rows)
        print(f"PASS {case['case_id']}: DXF audit, mm units, 13 components, 6 categories, geometry and source references")


if __name__ == "__main__":
    cases = [generate("demo_01_basic", 6000, 4500),
             generate("demo_02_rotated", 8000, 5000, angle=30, offset=(12000, -3000)),
             generate("demo_03_incomplete", 7000, 4800, neutral_layers=True, missing_dimensions=True)]
    (OUT / "manifest.json").write_text(json.dumps({
        "dataset_kind": "synthetic_dev", "real_engineering_cases": 0,
        "purpose": "pipeline development and controlled demo; not formal accuracy evidence",
        "cases": cases}, indent=2), encoding="utf-8")
    validate(cases)

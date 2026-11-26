from __future__ import annotations
import csv
import hashlib
import json
import math
from pathlib import Path

CATEGORIES = ('wall', 'column', 'beam', 'slab', 'door', 'window')
EXTENDED_CATEGORIES = ('roof','stair','railing','curtain_wall')
MEASURABLE_CATEGORIES = (*CATEGORIES,*EXTENDED_CATEGORIES)
IFC_CLASSES = dict(zip(CATEGORIES, ('IfcWall', 'IfcColumn', 'IfcBeam', 'IfcSlab', 'IfcDoor', 'IfcWindow')))
IFC_CLASSES['reference'] = 'IfcBuildingElementProxy'
IFC_CLASSES.update(roof='IfcRoof',stair='IfcStair',railing='IfcRailing',curtain_wall='IfcCurtainWall')
COLORS_EXTRA={'roof':'#94a9b9','stair':'#c7a179','railing':'#63768a','curtain_wall':'#81c6d7'}
COLORS = dict(zip(CATEGORIES, ('#63778a', '#d58b47', '#9672ad', '#c5dce7', '#27a47a', '#378bc7')))
COLORS.update(COLORS_EXTRA)


def dump_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')


def write_csv(path, rows, fields=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = fields or list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                         for k, v in row.items()} for row in rows)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

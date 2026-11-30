"""Bounded architectural loops from literal CAD lines, not room infill.

Known wall/column layers only. Keep source ancestry and original evidence;
parallel pairs need matching endpoints and unambiguous partners. No gap healing.
"""
from collections import defaultdict
import hashlib
import math
import re

from shapely import maximum_inscribed_circle
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union


def source_plan_outlines(drawing):
    from .architectural import entity_architectural_category
    from .candidates import parallel_wall_pairs
    entities = drawing['entities']
    inserts = {tuple([*e.get('block_path', []), e['entity_id']]): e for e in entities if e['type'] == 'INSERT'}
    groups = defaultdict(list)
    result = []

    def emit(poly, sources, basis):
        category = entity_architectural_category(sources[0])
        paths = sorted({e['uid'] for e in sources})
        key = 'outline-' + hashlib.sha256((basis + '|'.join(paths) + poly.wkt).encode()).hexdigest()[:16]
        result.append(dict(uid=key, entity_id=key, type='LWPOLYLINE', closed=True, curved=False,
            layer=sources[0]['layer'], source_file=sources[0].get('source_file', drawing['source_file']),
            block_path=sources[0].get('block_path', []), status='derived', source_type='DERIVED',
            points_mm=[[*p, 0.] for p in poly.exterior.coords[:-1]],
            footprint_holes_mm=[[list(p) for p in ring.coords[:-1]] for ring in poly.interiors],
            source_entities=sources, outline_basis=basis, source_category=category,
            **({'intake_hint': sources[0]['intake_hint']} if sources[0].get('intake_hint') else {}),
            **({'storey_id': sources[0]['storey_id']} if sources[0].get('storey_id') else {})))

    for e in entities:
        category = entity_architectural_category(e)
        if category not in ('wall', 'column') or e.get('native_component') or e.get('status') == 'parse_error':
            continue
        parents = [inserts.get(tuple(e.get('block_path', [])[:i])) for i in range(1, len(e.get('block_path', [])) + 1)]
        if any(p and re.search(r'TTLB|ANNO|DIM|图框|标注|图例|家具|FURN', p['layer'] + ' ' + p.get('block_name', ''), re.I) for p in parents):
            continue
        points = e.get('curve_points_mm') or e.get('points_mm', [])
        if len(points) < 2 or max(p[2] for p in points) - min(p[2] for p in points) > .1:
            continue
        if e['type'] == 'CIRCLE' and category == 'column' and len(points) >= 16:
            p = Polygon([v[:2] for v in points])
            if p.is_valid and 100 <= math.sqrt(p.area / math.pi) * 2 <= 1600:
                emit(p, [e], 'source_sampled_circular_column')
            continue
        if e['type'] not in ('LINE', 'LWPOLYLINE', 'POLYLINE') or e.get('curved') or e.get('closed'):
            continue
        key = (e.get('source_file', drawing['source_file']), e['layer'], tuple(e.get('block_path', [])),
               e.get('storey_id'), round(points[0][2], 2), category)
        groups[key].append(e)
    for rows in groups.values():
        # A bounded supplement must not turn a dense hatch into an unbounded
        # topology job. Keep original input and let other supported paths run.
        if len(rows) > 4000:
            continue
        lines = [LineString([p[:2] for p in e['points_mm']]) for e in rows]
        used = set()
        for p in polygonize(unary_union(lines)):
            if p.area < 2500:
                continue
            category = entity_architectural_category(rows[0])
            if category == 'wall' and maximum_inscribed_circle(p, tolerance=1.).length * 2 > 650:
                continue  # Closed room outlines are not solid walls.
            if category == 'column':
                r = p.minimum_rotated_rectangle
                sizes = [math.dist(a, b) for a, b in zip(r.exterior.coords, list(r.exterior.coords)[1:])]
                if not sizes or min(sizes) < 100 or max(sizes) > 2000 or max(sizes) / min(sizes) > 5:
                    continue
            sources = [e for e, line in zip(rows, lines) if line.intersection(p.boundary).length > 1]
            if sources:
                emit(p, sources, 'source_closed_architectural_line_network')
                used.update(e['uid'] for e in sources)
        remaining = [e for e in rows if e['type'] == 'LINE' and e['uid'] not in used]
        if entity_architectural_category(rows[0]) != 'wall' or len(remaining) > 500:
            continue
        lookup = {e['entity_id']: e for e in remaining}
        for pair in parallel_wall_pairs(dict(source_file=drawing['source_file'], entities=remaining)):
            sources = [lookup[eid] for eid in pair['evidence_entity_ids']]
            emit(Polygon([p[:2] for p in pair['points_mm']]), sources,
                 'source_paired_wall_lines_with_derived_end_caps')
    return result


def ai_source_outlines(drawing):
    """A model chooses actual entity membership; closed source ink computes the polygon."""
    from .common import CATEGORIES
    by_uid={e['uid']:e for e in drawing['entities']};result=[]
    for obj in drawing.get('intake_objects',[]):
        if obj['role'] not in CATEGORIES or obj['confidence']<.85:continue
        sources={}
        for uid in obj['source_uids']:
            e=by_uid[uid]
            if e['type']=='INSERT':
                prefix=[*e.get('block_path',[]),e['entity_id']]
                for child in drawing['entities']:
                    if child.get('source_file')==e.get('source_file') and child.get('block_path',[])[:len(prefix)]==prefix:sources[child['uid']]=child
            else:sources[uid]=e
        rows=[e for e in sources.values() if e['type'] in ('LINE','LWPOLYLINE','POLYLINE','ARC','CIRCLE','ELLIPSE','SPLINE') and e.get('status')!='parse_error' and not e.get('native_component')]
        if not rows or len({e.get('source_file',drawing['source_file']) for e in rows})!=1:continue
        lines=[];polys=[]
        for e in rows:
            pts=[p[:2] for p in (e.get('curve_points_mm') or e.get('points_mm',[]))]
            if len(pts)<2:continue
            if e.get('closed') and len(pts)>2:
                p=Polygon(pts)
                if p.is_valid:polys.append(p)
                if pts[-1]!=pts[0]:pts.append(pts[0])
            lines.append(LineString(pts))
        if not lines:continue
        polys.extend(polygonize(unary_union(lines)))
        outer=[p for p in polys if p.is_valid and p.area>=2500 and all(p.buffer(.5).covers(line) for line in lines)]
        if not outer:continue
        p=min(outer,key=lambda p:p.area)
        key='ai-outline-'+hashlib.sha256((obj['role']+'|'+','.join(sorted(sources))+'|'+p.wkt).encode()).hexdigest()[:16]
        result.append(dict(uid=key,entity_id=key,layer=rows[0]['layer'],type='LWPOLYLINE',closed=True,
            points_mm=[[*xy,0.] for xy in p.exterior.coords[:-1]],footprint_holes_mm=[list(r.coords) for r in p.interiors],
            block_path=[],source_file=rows[0].get('source_file',drawing['source_file']),status='derived',source_entities=rows,
            outline_basis='ai_selected_source_closed_assembly',intake_hint=dict(role=obj['role'],basis='llm_source_group_inference_requires_review',
                group_id=obj['object_id'],confidence=obj['confidence'],reason=obj['reason'],evidence_uids=obj['source_uids'])))
    return result

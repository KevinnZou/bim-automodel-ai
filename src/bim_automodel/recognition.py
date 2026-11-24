"""Bounded rules for rectangular footprints and explicit dimension schedules.

No reference.json/CSV is read here. Missing dimensions remain None.
"""
from __future__ import annotations
import math
import re
import numpy as np
from shapely.geometry import Point, Polygon
from .common import CATEGORIES

ALIASES = {'wall': ['WALL', '墙'], 'column': ['COLUMN', 'COL', '柱'],
           'beam': ['BEAM', '梁'], 'slab': ['SLAB', '楼板', '板'],
           'door': ['DOOR', '门'], 'window': ['WINDOW', '窗']}
NUM = r'(?:-?\d+(?:\.\d+)?|UNKNOWN)'
SCHEDULE = re.compile(rf'^([A-Za-z][\w-]*)\s+(WALL|COLUMN|BEAM|SLAB|DOOR|WINDOW)\s+'
                      rf'L=({NUM})\s+W=({NUM})\s+H=({NUM})\s+Z=({NUM})\s*(mm|cm|m)\b(?:\s+HOST=([\w-]+))?', re.I)


def category_from_layer(layer):
    upper = layer.upper()
    for cat, names in ALIASES.items():
        if any((name in upper if not name.isascii() else re.search(r'(^|[^A-Z])' + name + r'([^A-Z]|$)', upper)) for name in names):
            return cat
    return 'unknown'


def rectangle(points):
    if len(points) == 5 and np.linalg.norm(np.array(points[0]) - points[-1]) < 1e-5:
        points = points[:-1]
    if len(points) != 4 or max(p[2] for p in points) - min(p[2] for p in points) > .1:
        return None
    p = np.array(points, dtype=float)[:, :2]
    edges = np.roll(p, -1, axis=0) - p
    lengths = np.linalg.norm(edges, axis=1)
    if min(lengths) < .001:
        return None
    if any(abs(np.dot(edges[i], edges[(i + 1) % 4]) / (lengths[i] * lengths[(i + 1) % 4])) > 1e-5 for i in range(4)):
        return None
    poly = Polygon(p)
    if not poly.is_valid or poly.area <= 0:
        return None
    # Normalize reflected/reversed footprints to a right-handed local frame.
    if edges[0, 0] * edges[1, 1] - edges[0, 1] * edges[1, 0] < 0:
        p = p[[1, 0, 3, 2]]
        edges = np.roll(p, -1, axis=0) - p
    return dict(footprint_mm=p.tolist(), x_mm=float(p[0, 0]), y_mm=float(p[0, 1]),
                length_mm=float(np.linalg.norm(edges[0])), width_mm=float(np.linalg.norm(edges[1])),
                rotation_deg=math.degrees(math.atan2(edges[0, 1], edges[0, 0])))


def recognize(drawing, case_id, mode='rules', settings=None):
    settings = settings or {}
    tolerance = float(settings.get('dimension_tolerance_mm', 2))
    label_distance = float(settings.get('label_distance_mm', 50))
    entities = drawing['entities']
    labels = [r for r in entities if re.fullmatch(r'[A-Za-z][\w-]{0,30}', r.get('text', '').strip()) and r.get('points_mm')]
    schedules = {}
    for r in entities:
        m = SCHEDULE.match(r.get('text', '').strip())
        if m:
            label, category, l, w, h, z, unit, host = m.groups()
            factor = {'mm': 1., 'cm': 10., 'm': 1000.}[unit.lower()]
            schedules.setdefault(label, []).append(dict(category=category.lower(),
                length_mm=None if l.upper() == 'UNKNOWN' else float(l) * factor,
                width_mm=None if w.upper() == 'UNKNOWN' else float(w) * factor,
                height_mm=None if h.upper() == 'UNKNOWN' else float(h) * factor,
                z_mm=None if z.upper() == 'UNKNOWN' else float(z) * factor,
                host_label=host, entity=r))
    components = []
    for r in entities:
        if r['type'] not in ('LWPOLYLINE', 'POLYLINE') or not r.get('closed') or r.get('status') == 'parse_error':
            continue
        geometry = None if r.get('curved') else rectangle(r.get('points_mm', []))
        points = r.get('points_mm', [])
        if not points:
            continue
        poly = Polygon([p[:2] for p in points])
        if poly.is_empty:
            continue
        center = poly.centroid
        nearest = sorted([(center.distance(Point(x['points_mm'][0][:2])), x) for x in labels], key=lambda x: x[0])
        label_rec = nearest[0][1] if nearest and nearest[0][0] <= label_distance else None
        # Coincident wall/window labels: require layer or schedule geometry evidence.
        if label_rec:
            tied = [x for distance, x in nearest if abs(distance - nearest[0][0]) < 1e-5]
            if len(tied) > 1:
                layer_category = category_from_layer(r['layer'])
                compatible = []
                for candidate in tied:
                    rows = schedules.get(candidate['text'].strip(), [])
                    if len(rows) != 1:
                        continue
                    row = rows[0]
                    if layer_category != 'unknown' and row['category'] != layer_category:
                        continue
                    if geometry and any(row[f] is not None and abs(row[f] - geometry[f]) > tolerance for f in ('length_mm', 'width_mm')):
                        continue
                    compatible.append(candidate)
                label_rec = compatible[0] if len(compatible) == 1 else None
        label = label_rec['text'].strip() if label_rec else r['uid']
        candidates = schedules.get(label, []) if label_rec else []
        schedule = candidates[0] if len(candidates) == 1 else None
        category = category_from_layer(r['layer'])
        warnings = []
        if len(candidates) > 1:
            warnings.append('AMBIGUOUS_SCHEDULE')
        if schedule:
            if category != 'unknown' and category != schedule['category']:
                warnings.append('CATEGORY_CONFLICT')
                category = 'unknown'
            else:
                category = schedule['category']
        if not geometry:
            warnings.append('UNSUPPORTED_NON_RECTANGULAR_OR_CURVED_FOOTPRINT')
            geometry = dict(footprint_mm=[p[:2] for p in points], x_mm=None, y_mm=None,
                            length_mm=None, width_mm=None, rotation_deg=None)
        comp = dict(component_id=f'{case_id}:{r["uid"]}', case_id=case_id, storey_id='UNASSIGNED',
                    label=label, category=category, source_file=drawing['source_file'],
                    source_entity_ids=[*r['block_path'], r['entity_id']], candidate_uid=r['uid'],
                    layer=r['layer'], geometry_status='unresolved', semantic_confidence=None,
                    confidence_basis='deterministic_rule_score_not_calibrated',
                    height_mm=None, z_mm=None, host_id=None, warnings=warnings, dimension_evidence=[], **geometry)
        storeys = [re.search(r'\bstorey:([\w-]+)', e.get('text', ''), re.I) for e in entities]
        names = {m.group(1) for m in storeys if m}
        if len(names) == 1:
            comp['storey_id'] = next(iter(names))
        comp['semantic_confidence'] = 0.95 if schedule else (0.75 if category != 'unknown' else None)
        for field in ('x_mm', 'y_mm', 'length_mm', 'width_mm', 'rotation_deg'):
            if comp[field] is not None:
                comp['dimension_evidence'].append(dict(field=field, value=comp[field], source_type='CAD_GEOMETRY',
                    source_file=drawing['source_file'], entity_ids=comp['source_entity_ids'],
                    calculation=f'WCS rectangle {field}; DXF unit scale={drawing["unit_scale_to_mm"]}; block transform in entities.json'))
        if label_rec:
            comp['label_entity_id'] = label_rec['entity_id']
        if schedule:
            comp['schedule_entity_id'] = schedule['entity']['entity_id']
            comp['requested_host_label'] = schedule['host_label']
            for field in ('height_mm', 'z_mm'):
                comp[field] = schedule[field]
                if comp[field] is not None:
                    comp['dimension_evidence'].append(dict(field=field, value=comp[field], source_type='SCHEDULE',
                        source_file=drawing['source_file'], entity_ids=[schedule['entity']['entity_id'], label_rec['entity_id']],
                        calculation=f'explicit {field} in schedule row {label}: {schedule["entity"]["text"]}'))
            for field in ('length_mm', 'width_mm'):
                if comp[field] is not None and schedule[field] is not None and abs(comp[field] - schedule[field]) > tolerance:
                    comp['warnings'].append('SCHEDULE_GEOMETRY_MISMATCH')
            comp['semantic_evidence'] = [schedule['entity']['entity_id'], label_rec['entity_id']]
        else:
            comp['warnings'].append('NO_SUPPORTED_DIMENSION_SCHEDULE')
            comp['semantic_evidence'] = [r['entity_id']] if category != 'unknown' else []
        update_status(comp)
        components.append(comp)
    return components


def update_status(c):
    required = ('x_mm', 'y_mm', 'length_mm', 'width_mm', 'height_mm', 'z_mm', 'rotation_deg')
    complete = c['category'] in CATEGORIES and all(c.get(k) is not None and math.isfinite(c[k]) for k in required)
    positive = all(c.get(k) is not None and c[k] > 0 for k in ('length_mm', 'width_mm', 'height_mm'))
    blocking = {'CATEGORY_CONFLICT', 'SCHEDULE_GEOMETRY_MISMATCH', 'UNSUPPORTED_NON_RECTANGULAR_OR_CURVED_FOOTPRINT'}
    c['geometry_status'] = 'resolved' if complete and positive and not blocking.intersection(c['warnings']) else 'unresolved'


def bind_topology(components):
    walls = [c for c in components if c['category'] == 'wall' and c['geometry_status'] == 'resolved']
    edges = []
    for c in components:
        if c['category'] not in ('door', 'window'):
            continue
        possible = []
        if c['geometry_status'] == 'resolved':
            p = Polygon(c['footprint_mm'])
            for w in walls:
                if c['source_file'] != w['source_file'] or c['storey_id'] != w['storey_id']:
                    continue
                if c.get('requested_host_label') and c['requested_host_label'] != w['label']:
                    continue
                coverage = p.intersection(Polygon(w['footprint_mm'])).area / p.area
                if coverage > .99 and c['z_mm'] >= w['z_mm'] - .1 and c['z_mm'] + c['height_mm'] <= w['z_mm'] + w['height_mm'] + .1:
                    possible.append(w)
        if len(possible) == 1:
            c['host_id'] = possible[0]['component_id']
            edges.append(dict(type='opening_in_wall', component_id=c['component_id'], host_id=c['host_id']))
        else:
            c['geometry_status'] = 'unresolved'
            c['warnings'].append('HOST_WALL_MISSING_OR_AMBIGUOUS')
    # Wall adjacency is reported, not automatically healed.
    for i, w in enumerate(walls):
        for other in walls[i + 1:]:
            if Polygon(w['footprint_mm']).distance(Polygon(other['footprint_mm'])) < 1:
                edges.append(dict(type='wall_adjacent', component_id=w['component_id'], host_id=other['component_id']))
    return edges

"""Bounded rules for rectangular footprints and explicit dimension schedules.

No reference.json/CSV is read here. Missing dimensions remain None.
"""
from __future__ import annotations
import math
import re
import numpy as np
from shapely.geometry import LineString, Point, Polygon
from .common import CATEGORIES
from .schedules import extract_tables

ALIASES = {'wall': ['WALL', 'WALLS', '墙'], 'column': ['COLUMN', 'COLUMNS', 'COL', 'COLS', '柱'],
           'beam': ['BEAM', 'BEAMS', '梁'], 'slab': ['SLAB', 'SLABS', '楼板', '板'],
           'door': ['DOOR', 'DOORS', '门'], 'window': ['WINDOW', 'WINDOWS', 'GLAZING', '窗']}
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
    for row in extract_tables(entities):
        schedules.setdefault(row['label'], []).append(row)
    from .candidates import derived_candidates
    plan=drawing.get('understanding_plan',{})
    interpretations={r['candidate_uid']:r for r in plan.get('candidates',[])} if mode=='fusion' else {}
    derived = derived_candidates(drawing,include_unknown=mode=='expanded_rules' or bool(interpretations))
    # Derived candidates retain their contributing LINE IDs in a separate archive.
    drawing['derived_candidates'] = derived
    components = []
    drawing['excluded_candidates']=[]
    for r in [*entities, *derived]:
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
        source = r.get('source_file', drawing['source_file'])
        interpretation=interpretations.get(r['uid'])
        confident=bool(interpretation and interpretation['confidence']>=.7)
        if confident and interpretation['decision']=='ignore':
            drawing['excluded_candidates'].append(interpretation)
            continue
        nearest = sorted([(center.distance(Point(x['points_mm'][0][:2])), x) for x in labels
                          if x.get('source_file', drawing['source_file']) == source], key=lambda x: x[0])
        label_rec = nearest[0][1] if nearest and nearest[0][0] <= label_distance else None
        ai_label=False
        if confident and interpretation['decision']=='include' and interpretation['label_entity_id']:
            label_rec=next(e for e in labels if e['entity_id']==interpretation['label_entity_id'])
            ai_label=True
        # Coincident wall/window labels: require layer or schedule geometry evidence.
        if label_rec and not ai_label:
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
                    if geometry and all(row.get(f) is not None for f in ('length_mm','width_mm')) and not (
                        abs(row['length_mm']-geometry['length_mm'])<=tolerance and abs(row['width_mm']-geometry['width_mm'])<=tolerance or
                        abs(row['length_mm']-geometry['width_mm'])<=tolerance and abs(row['width_mm']-geometry['length_mm'])<=tolerance):
                        continue
                    compatible.append(candidate)
                label_rec = compatible[0] if len(compatible) == 1 else None
        label = label_rec['text'].strip() if label_rec else r['uid']
        candidates = schedules.get(label, []) if label_rec else []
        schedule = candidates[0] if len(candidates) == 1 else None
        if schedule and geometry and all(schedule.get(f) is not None for f in ('length_mm','width_mm')):
            if abs(schedule['length_mm']-geometry['length_mm'])>tolerance and abs(schedule['length_mm']-geometry['width_mm'])<=tolerance and abs(schedule['width_mm']-geometry['length_mm'])<=tolerance:
                shifted=points[1:]+points[:1]
                geometry=rectangle(shifted)
        category = category_from_layer(r['layer'])
        intake_hint=r.get('intake_hint',{})
        intake_used=bool(category=='unknown' and not schedule and mode!='layer_baseline'
            and intake_hint.get('basis')=='llm_source_group_inference_requires_review'
            and intake_hint.get('role') in CATEGORIES)
        if intake_used:category=intake_hint['role']
        warnings = []
        if confident and interpretation['decision']=='include':
            if category!='unknown' and category!=interpretation['category']:warnings.append('LAYER_CATEGORY_OVERRIDDEN_BY_SOURCE_ASSOCIATION')
            category=interpretation['category']
        if len(candidates) > 1:
            warnings.append('AMBIGUOUS_SCHEDULE')
        if schedule and mode != 'layer_baseline':
            if category != 'unknown' and category != schedule['category']:
                warnings.append('CATEGORY_CONFLICT')
                category = 'unknown'
            else:
                category = schedule['category']
        if not geometry:
            warnings.append('UNSUPPORTED_NON_RECTANGULAR_OR_CURVED_FOOTPRINT')
            geometry = dict(footprint_mm=[p[:2] for p in points], x_mm=None, y_mm=None,
                            length_mm=None, width_mm=None, rotation_deg=None)
        if r['uid'].startswith('parallel-') and (category!='wall' or not schedule or schedule['category']!='wall'):
            warnings.append('PARALLEL_PAIR_WALL_SOURCE_REQUIRED')
        comp = dict(component_id=f'{case_id}:{r["uid"]}', case_id=case_id, storey_id='UNASSIGNED',
                    label=label, category=category, source_file=source,
                    source_entity_ids=r.get('evidence_entity_ids') or [*r['block_path'], r['entity_id']], candidate_uid=r['uid'],
                    layer=r['layer'], geometry_status='unresolved', semantic_confidence=None,
                    confidence_basis='deterministic_rule_score_not_calibrated',
                    height_mm=None, z_mm=None, host_id=None, warnings=warnings, dimension_evidence=[], **geometry)
        storeys = [re.search(r'\bstorey:([\w-]+)', e.get('text', ''), re.I) for e in entities]
        names = {m.group(1) for m in storeys if m}
        if len(names) == 1:
            comp['storey_id'] = next(iter(names))
        if r.get('storey_id'):
            comp['storey_id'] = r['storey_id']
        comp['semantic_confidence'] = 0.95 if schedule else (0.75 if category != 'unknown' else None)
        if intake_used:
            comp.update(source_entity_paths=[r['uid']],semantic_confidence=intake_hint['confidence'],
                        confidence_basis='llm_self_report_not_calibrated')
        for field in ('x_mm', 'y_mm', 'length_mm', 'width_mm', 'rotation_deg'):
            if comp[field] is not None:
                comp['dimension_evidence'].append(dict(field=field, value=comp[field], source_type='DERIVED' if r.get('status')=='derived' else r.get('geometry_source_type','CAD_GEOMETRY'),
                    source_file=source, entity_ids=comp['source_entity_ids'],
                    calculation=f'WCS rectangle {field}; {r.get("derivation","source closed outline")}; source unit scale={drawing["unit_scale_to_mm"]}; block transforms and per-sheet calibration in entities.json'))
        if label_rec:
            comp['label_entity_id'] = label_rec['entity_id']
        if interpretation:
            comp['drawing_interpretation']=interpretation
        if r.get('derivation'):
            comp['geometry_derivation']=r['derivation']
        if schedule:
            comp['schedule_entity_id'] = schedule['entity']['entity_id']
            comp['source_schedule_category']=schedule['category']
            comp['source_schedule_category_evidence']=schedule.get('semantic_evidence',[schedule['entity']['entity_id']])
            comp['requested_host_label'] = schedule['host_label']
            for field in ('height_mm', 'z_mm'):
                comp[field] = schedule[field]
                if comp[field] is not None:
                    comp['dimension_evidence'].append(dict(field=field, value=comp[field], source_type='SCHEDULE',
                        source_file=schedule['entity'].get('source_file', source), entity_ids=[*schedule.get('field_entities',{}).get(field,[schedule['entity']['entity_id']]), label_rec['entity_id']],
                        calculation=f'explicit {field} in schedule row {label}: {schedule.get("display_text",schedule["entity"]["text"])}'))
            for field in ('length_mm', 'width_mm'):
                if comp[field] is not None and schedule[field] is not None and abs(comp[field] - schedule[field]) > tolerance:
                    comp['warnings'].append('SCHEDULE_GEOMETRY_MISMATCH')
            comp['semantic_evidence'] = [*schedule.get('semantic_evidence',[schedule['entity']['entity_id']]), label_rec['entity_id']]
        else:
            comp['warnings'].append('NO_SUPPORTED_DIMENSION_SCHEDULE')
            comp['semantic_evidence'] = comp['source_entity_ids'] if category != 'unknown' else []
        update_status(comp)
        components.append(comp)
    return components


def update_status(c):
    required = ('x_mm', 'y_mm', 'length_mm', 'width_mm', 'height_mm', 'z_mm', 'rotation_deg')
    complete = c['category'] in CATEGORIES and all(c.get(k) is not None and math.isfinite(c[k]) for k in required)
    positive = all(c.get(k) is not None and c[k] > 0 for k in ('length_mm', 'width_mm', 'height_mm'))
    blocking = {'CATEGORY_CONFLICT', 'SCHEDULE_GEOMETRY_MISMATCH', 'UNSUPPORTED_NON_RECTANGULAR_OR_CURVED_FOOTPRINT','PARALLEL_PAIR_WALL_SOURCE_REQUIRED'}
    c['geometry_status'] = 'resolved' if complete and positive and not blocking.intersection(c['warnings']) else 'unresolved'


def bind_topology(components):
    merge_split_hosts(components)
    def footprint(c):return Polygon(c['footprint_mm'],c.get('footprint_holes_mm',[]))
    walls = [c for c in components if c['category'] == 'wall' and c['geometry_status'] == 'resolved']
    edges = []
    for c in components:
        if c['category'] not in ('door', 'window') and not c.get('is_untyped_opening'):
            continue
        possible = []
        if c['geometry_status'] == 'resolved' or (c.get('is_untyped_opening') and c['geometry_status']=='unclassified_opening'):
            p = footprint(c)
            for w in walls:
                if c['source_file'] != w['source_file'] or c['storey_id'] != w['storey_id']:
                    continue
                if c.get('requested_host_label') and c['requested_host_label'] != w['label']:
                    continue
                coverage = p.intersection(footprint(w)).area / p.area
                contained=coverage>.99
                if not contained and c.get('modeling_basis')=='source_custom_object' and not w.get('footprint_kind'):
                    # A source frame can be deeper than its partition. Require
                    # its complete centre line inside a parallel host; area
                    # containment alone would discard valid 200mm frames in
                    # 100mm walls. Perpendicular or overhanging openings fail.
                    angle=math.radians(c['rotation_deg']);wall_angle=math.radians(w['rotation_deg'])
                    if abs(math.sin(angle-wall_angle))<1e-5:
                        ux,uy=math.cos(angle),math.sin(angle);center=p.centroid
                        half=c['length_mm']/2
                        axis=LineString([(center.x-ux*half,center.y-uy*half),(center.x+ux*half,center.y+uy*half)])
                        contained=footprint(w).buffer(.1).covers(axis)
                if contained and c['z_mm'] >= w['z_mm'] - .1 and c['z_mm'] + c['height_mm'] <= w['z_mm'] + w['height_mm'] + .1:
                    possible.append(w)
        if len(possible) == 1:
            host=possible[0]
            c['host_id'] = host['component_id']
            # A window frame can be thinner than its host wall. Its opening
            # must cut the full wall, while the filling retains source depth.
            if c.get('modeling_basis')=='source_custom_object' and not host.get('footprint_kind'):
                angle=math.radians(c['rotation_deg']);ux,uy=math.cos(angle),math.sin(angle);nx,ny=-uy,ux
                wall_angle=math.radians(host['rotation_deg'])
                if abs(math.sin(angle-wall_angle))<1e-5:
                    amin=min(x*ux+y*uy for x,y in c['footprint_mm'])
                    amax=max(x*ux+y*uy for x,y in c['footprint_mm'])
                    bmin=min(x*nx+y*ny for x,y in host['footprint_mm'])-.1
                    bmax=max(x*nx+y*ny for x,y in host['footprint_mm'])+.1
                    points=[[ux*a+nx*b,uy*a+ny*b] for a,b in [(amin,bmin),(amax,bmin),(amax,bmax),(amin,bmax)]]
                    c['opening_geometry']=dict(footprint_kind='polygon',footprint_mm=points,footprint_holes_mm=[],
                        x_mm=points[0][0],y_mm=points[0][1],rotation_deg=0.,
                        source_entity_ids=sorted(set(c['source_entity_ids']+host['source_entity_ids'])),
                        calculation='Opening length from source filling; cut depth spans the source host footprint with 0.1mm Boolean tolerance.')
            edges.append(dict(type='opening_in_wall', component_id=c['component_id'], host_id=c['host_id']))
            if c.get('is_untyped_opening'):c['geometry_status']='unclassified_opening'
        else:
            c['geometry_status'] = 'unresolved'
            c['warnings'].append('HOST_WALL_MISSING_OR_AMBIGUOUS')
    # Wall adjacency is reported, not automatically healed.
    for i, w in enumerate(walls):
        for other in walls[i + 1:]:
            if (w['case_id'],w['storey_id'])!=(other['case_id'],other['storey_id']):continue
            if footprint(w).distance(footprint(other)) < 1:
                edges.append(dict(type='wall_adjacent', component_id=w['component_id'], host_id=other['component_id']))
    resolved=[c for c in components if c['geometry_status']=='resolved']
    for beam in [c for c in resolved if c['category']=='beam']:
        for column in [c for c in resolved if c['category']=='column']:
            same_scope=(beam['case_id'],beam['storey_id'])==(column['case_id'],column['storey_id'])
            vertical=min(beam['z_mm']+beam['height_mm'],column['z_mm']+column['height_mm'])-max(beam['z_mm'],column['z_mm'])
            if same_scope and vertical>0 and footprint(beam).intersection(footprint(column)).area>1:
                edges.append(dict(type='beam_column_intersection',component_id=beam['component_id'],host_id=column['component_id'],basis='source footprints and vertical intervals; not a structural analysis'))
    for slab in [c for c in resolved if c['category']=='slab']:
        for element in [c for c in resolved if c['category'] in ('wall','column')]:
            if (slab['case_id'],slab['storey_id'])!=(element['case_id'],element['storey_id']):continue
            if abs(element['z_mm']-slab['z_mm']-slab['height_mm'])<1 and footprint(slab).covers(footprint(element)):
                edges.append(dict(type='base_at_slab_top',component_id=element['component_id'],host_id=slab['component_id'],basis='source footprints and elevations'))
    return edges


def merge_split_hosts(components):
    """Join a unique pair of collinear source walls crossed by one opening.

    No gaps are healed, corners bridged, elevations changed or endpoints moved.
    The replacement rectangle must equal the union of both source footprints.
    """
    from shapely.ops import unary_union
    for opening in list(components):
        if opening.get('modeling_basis')!='source_custom_object' or opening['category'] not in ('door','window'):continue
        footprint=Polygon(opening['footprint_mm'])
        candidates=[w for w in components if w['category']=='wall' and w.get('modeling_basis')=='source_custom_object' and
            (w['case_id'],w['storey_id'])==(opening['case_id'],opening['storey_id']) and
            abs(w['z_mm']-opening['z_mm'])<=.1 and w['height_mm']>=opening['height_mm'] and
            Polygon(w['footprint_mm']).intersection(footprint).area>1]
        if any(Polygon(w['footprint_mm']).buffer(.01).covers(footprint) for w in candidates) or len(candidates)!=2:continue
        a,b=candidates
        if abs(a['z_mm']-b['z_mm'])>.01 or abs(a['height_mm']-b['height_mm'])>.01:continue
        if abs(math.sin(math.radians(a['rotation_deg']-b['rotation_deg'])))>1e-5:continue
        pa,pb=Polygon(a['footprint_mm']),Polygon(b['footprint_mm'])
        if pa.distance(pb)>.01:continue
        union=unary_union([pa,pb]);rect=union.minimum_rotated_rectangle
        if union.geom_type!='Polygon' or not union.buffer(.01).covers(footprint) or rect.symmetric_difference(union).area>1:continue
        geometry=rectangle([[x,y,0] for x,y in list(rect.exterior.coords)[:-1]])
        if geometry is None:continue
        # Preserve the long-axis convention for source wall/opening orientation.
        if geometry['width_mm']>geometry['length_mm']:
            points=geometry['footprint_mm'][1:]+geometry['footprint_mm'][:1]
            geometry=rectangle([[x,y,0] for x,y in points])
        ids=sorted(set(a['source_entity_ids']+b['source_entity_ids']))
        merged={**a,**geometry,'source_entity_ids':ids,
            'source_entity_paths':sorted(set(a.get('source_entity_paths',[])+b.get('source_entity_paths',[]))),
            'merged_source_components':[a['component_id'],b['component_id']],
            'geometry_derivation':'Exact union of touching collinear source walls crossed by one source opening'}
        merged['dimension_evidence']=[]
        for field in ('x_mm','y_mm','z_mm','length_mm','width_mm','height_mm','rotation_deg'):
            prior=next((e for e in a['dimension_evidence'] if e['field']==field),{})
            merged['dimension_evidence'].append({**prior,'field':field,'value':merged[field],
                'source_type':prior.get('source_type') if field in ('height_mm','z_mm') else 'DERIVED',
                'entity_ids':prior.get('entity_ids',[]) if prior.get('source_type')=='DEMO_PARAMETER' else ids,
                'calculation':merged['geometry_derivation']+'; '+prior.get('calculation','')})
        components.remove(a);components.remove(b);components.append(merged)

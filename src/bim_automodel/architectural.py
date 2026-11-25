"""Source-outline architectural demonstration, independent of dimension tables.

Only explicitly architectural layers are eligible. Display parameters supply
missing vertical dimensions and are archived separately from CAD measurements.
Plans remain separate; no cross-plan floor alignment is guessed.
"""
from __future__ import annotations
from collections import Counter
import hashlib
import math
import re
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union
from .recognition import category_from_layer, rectangle
from .schedules import extract_tables

DEFAULTS={'wall_height_mm':3000.,'column_height_mm':3000.,'beam_height_mm':500.,
    'slab_height_mm':150.,'door_height_mm':2100.,'window_height_mm':1500.,'window_sill_mm':900.}
NAMES={'wall':'示意墙','column':'示意柱','beam':'示意梁','slab':'示意板','door':'示意门','window':'示意窗'}


def architectural_category(layer):
    if re.search(r'ANNO|TTLB|TEXT|DIM|HATCH|图框|标注|文字|家具',layer,re.I):return None
    category=category_from_layer(layer)
    return category if category!='unknown' else None


def has_dimension_schedule(drawing):
    from .recognition import SCHEDULE
    return any(SCHEDULE.match(e.get('text','').strip()) for e in drawing['entities']) or bool(extract_tables(drawing['entities']))


def plan_regions(drawing):
    frames=[]
    for e in drawing['entities']:
        if not re.search(r'TTLB|SHEET|BORDER|图框',e['layer'],re.I):continue
        geometry=rectangle(e.get('points_mm',[]))
        if geometry and min(geometry['length_mm'],geometry['width_mm'])>20000:
            polygon=Polygon(geometry['footprint_mm'])
            if any(f['polygon'].buffer(.5).covers(polygon) for f in frames):continue
            frames=[f for f in frames if not polygon.buffer(.5).covers(f['polygon'])]
            frames.append({'polygon':polygon,'source_entity_ids':[e['entity_id']]})
    frames.sort(key=lambda f:(-f['polygon'].centroid.y,f['polygon'].centroid.x))
    texts=[e for e in drawing['entities'] if e.get('text') and e.get('points_mm')]
    result=[]
    for i,frame in enumerate(frames):
        titles=[e for e in texts if re.search(r'平面图|floor\s*plan|roof\s*plan',e['text'],re.I)
            and frame['polygon'].covers(Point(e['points_mm'][0][:2]))]
        title=titles[0]['text'].strip() if len(titles)==1 else f'图幅 {i+1}'
        result.append(dict(region_id=f'plan_{i+1}',label=title,bounds=list(frame['polygon'].bounds),
            boundary_mm=[list(p) for p in frame['polygon'].exterior.coords],
            title_entity_id=titles[0]['entity_id'] if len(titles)==1 else None,
            frame_entity_ids=frame['source_entity_ids']))
    return result or [dict(region_id='modelspace',label='模型空间',bounds=None,title_entity_id=None,frame_entity_ids=[])]


def outline_polygon(entity):
    points=entity.get('points_mm',[])
    if entity['type'] not in ('LWPOLYLINE','POLYLINE') or len(points)<3 or entity.get('curved'):return None,'unsupported_outline'
    if max(p[2] for p in points)-min(p[2] for p in points)>.5:return None,'non_planar'
    points=[[round(p[0],2),round(p[1],2)] for p in points]
    gap=math.dist(points[0],points[-1])
    implicit=not entity.get('closed') and gap>.5
    basis='derived_closure' if implicit else 'source_closed_outline'
    edges=[(b[0]-a[0],b[1]-a[1]) for a,b in zip(points,points[1:]) if math.dist(a,b)>.5]
    closing=(points[0][0]-points[-1][0],points[0][1]-points[-1][1])
    aligned=any(abs(closing[0]*dy-closing[1]*dx)<=1e-5*gap*math.hypot(dx,dy) for dx,dy in edges)
    if implicit and gap>600 and not aligned:
        # Reconstruct only a narrow, orthogonal missing side; reject broad gaps.
        dx,dy=max(edges,key=lambda e:math.hypot(*e));length=math.hypot(dx,dy);ux,uy=dx/length,dy/length
        along=closing[0]*ux+closing[1]*uy;across=-closing[0]*uy+closing[1]*ux
        if min(abs(along),abs(across))>600:return None,'ambiguous_open_ends'
        bends=([points[-1][0]+along*ux,points[-1][1]+along*uy],[points[-1][0]-across*uy,points[-1][1]+across*ux])
        candidates=[Polygon(points+[p]) for p in bends]
        candidates=[p for p in candidates if p.is_valid and p.area>=2500 and 2*p.area/p.length<=1000]
        if len(candidates)!=1:return None,'ambiguous_open_ends'
        polygon=candidates[0];basis='derived_orthogonal_closure'
    else:polygon=Polygon(points)
    if not polygon.is_valid or polygon.area<2500:return None,'invalid_or_tiny_outline'
    if implicit and 2*polygon.area/polygon.length>1000:return None,'open_outline_too_wide'
    return polygon,basis


def build_architectural_demo(drawing,case_id,options=None):
    options=options or {}
    parameters={key:float(options.get(key,value)) for key,value in DEFAULTS.items()}
    if any(not math.isfinite(v) or not 50<=v<=20000 for v in parameters.values()):
        raise ValueError('Demonstration dimensions must be finite and between 50 and 20000 mm.')
    eligible=[e for e in drawing['entities'] if architectural_category(e['layer']) and e.get('points_mm')]
    regions=plan_regions(drawing)
    for region in regions:
        scope=Polygon(region['boundary_mm']) if region['bounds'] else None
        region['architectural_entity_count']=sum(scope is None or all(scope.buffer(.5).covers(Point(p[:2])) for p in e['points_mm']) for e in eligible)
    available=[r for r in regions if r['architectural_entity_count'] and not re.search('屋顶|roof',r['label'],re.I)]
    if not available:return None
    region_id=options.get('region_id') or available[0]['region_id']
    region=next((r for r in available if r['region_id']==region_id),None)
    if region is None:raise ValueError('Selected drawing plan is unavailable.')
    scope=Polygon(region['boundary_mm']) if region['bounds'] else None
    grouped={};rejected=[]
    for e in eligible:
        if scope is not None and not all(scope.buffer(.5).covers(Point(p[:2])) for p in e['points_mm']):continue
        polygon,basis=outline_polygon(e)
        if polygon is None:
            rejected.append(dict(source_entity_path=e['uid'],reason=basis));continue
        category=architectural_category(e['layer'])
        # A broad filled region on a wall layer may be a room or annotation.
        if category=='wall' and 2*polygon.area/polygon.length>1000:
            rejected.append(dict(source_entity_path=e['uid'],reason='wall_outline_too_wide'));continue
        grouped.setdefault((e.get('source_file',drawing['source_file']),category),[]).append((polygon,e,basis))
    components=[]
    for (source,category),sources in grouped.items():
        combined=unary_union([p for p,_,_ in sources])
        polygons=list(combined.geoms) if combined.geom_type=='MultiPolygon' else [combined]
        for polygon in sorted(polygons,key=lambda p:p.bounds):
            if polygon.geom_type!='Polygon' or polygon.area<2500:continue
            contributors=[(e,basis) for p,e,basis in sources if p.intersection(polygon).area>1]
            ids=sorted({h for e,_ in contributors for h in [*e.get('block_path',[]),e['entity_id']]})
            paths=sorted(e['uid'] for e,_ in contributors)
            key='arch-'+hashlib.sha256((source+'|'+category+'|'+polygon.wkt).encode()).hexdigest()[:14]
            xmin,ymin,xmax,ymax=polygon.bounds
            c=dict(component_id=f'{case_id}:{key}',candidate_uid=key,case_id=case_id,
                storey_id=region['label'],label=f'{NAMES[category]} {sum(x["category"]==category for x in components)+1:03}',
                category=category,source_file=source,source_entity_ids=ids,source_entity_paths=paths,
                layer=';'.join(sorted({e['layer'] for e,_ in contributors})),geometry_status='resolved',
                semantic_confidence=None,confidence_basis='architectural_layer_demo_requires_review',
                modeling_basis='architectural_demo',geometry_derivation='Union of source architectural outlines; no furniture or cross-plan alignment.',
                footprint_kind='polygon',footprint_mm=list(map(list,polygon.exterior.coords))[:-1],
                footprint_holes_mm=[list(map(list,ring.coords))[:-1] for ring in polygon.interiors],
                x_mm=xmin,y_mm=ymin,length_mm=xmax-xmin,width_mm=ymax-ymin,rotation_deg=0.,
                height_mm=parameters[f'{category}_height_mm'],z_mm=parameters['window_sill_mm'] if category=='window' else 0.,
                host_id=None,warnings=['DEMO_VERTICAL_DIMENSIONS'],dimension_evidence=[],modeling_assumptions=[])
            if any(basis.startswith('derived_') for _,basis in contributors):
                c['warnings'].append('DEMO_OPEN_OUTLINE_CLOSED')
                c['modeling_assumptions'].append(dict(parameter='outline_closure',value='straight or uniquely valid narrow orthogonal connection of source endpoints',verified=False,source_entity_paths=[e['uid'] for e,basis in contributors if basis.startswith('derived_')]))
            for field in ('x_mm','y_mm','length_mm','width_mm','rotation_deg'):
                c['dimension_evidence'].append(dict(field=field,value=c[field],source_type='DERIVED',source_file=source,entity_ids=ids,
                    calculation='Source polygon union and axis-aligned bounds; inferred closures explicitly recorded.'))
            for field in ('height_mm','z_mm'):
                item=dict(parameter=f'{category}_{field}',value=c[field],unit='mm',verified=False)
                c['modeling_assumptions'].append(item)
                c['dimension_evidence'].append(dict(field=field,value=c[field],source_type='DEMO_PARAMETER',source_file=source,entity_ids=[],calculation='Adjustable demonstration parameter; not a CAD dimension.'))
            components.append(c)
    if not components:return None
    metadata=dict(profile='architectural_demo',parameters=parameters,selected_region=region,available_regions=available,
        ignored_regions=[r for r in regions if r not in available],rejected_source_entities=rejected,
        ignored_nonarchitectural_entities=len(drawing['entities'])-len(eligible),
        component_counts=dict(Counter(c['category'] for c in components)),
        verified=False,note='Simplified source-outline model with explicit vertical parameters. Plans are independent, not aligned storeys; review against CAD.')
    return components,metadata

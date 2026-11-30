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
from .plan_semantics import eligible_floor

DEFAULTS={'wall_height_mm':3000.,'column_height_mm':3000.,'beam_height_mm':500.,
    'slab_height_mm':150.,'door_height_mm':2100.,'window_height_mm':1500.,'window_sill_mm':900.}
NAMES={'wall':'示意墙','column':'示意柱','beam':'示意梁','slab':'示意板','door':'示意门','window':'示意窗'}


def architectural_category(layer):
    if re.search(r'ANNO|TTLB|TEXT|DIM|HATCH|图框|标注|文字|家具|FURN|LEGEND|图例',layer,re.I):return None
    category=category_from_layer(layer)
    return category if category!='unknown' else None


def entity_architectural_category(entity):
    hint = entity.get('intake_hint', {})
    if hint.get('basis')=='llm_source_group_inference_requires_review' and hint.get('role') in ('annotation','furniture','sanitary'):return None
    if hint.get('basis')=='llm_source_group_inference_requires_review' and hint.get('role') in NAMES:return hint['role']
    category = architectural_category(entity['layer'])
    if category:return category
    if hint.get('role') in NAMES and hint.get('basis') == 'llm_source_group_inference_requires_review':
        return hint['role']
    return None


def has_dimension_schedule(drawing):
    from .recognition import SCHEDULE
    return any(SCHEDULE.match(e.get('text','').strip()) for e in drawing['entities']) or bool(extract_tables(drawing['entities']))


def complete_mixed_outlines(components,drawing,metadata,case_id):
    """Keep ordinary closed wall/column outlines alongside native CAD objects.

    Native import must not erase an ordinary polyline on the same sheet. Only
    the additional area is modeled; annotation ancestry and existing solids
    are excluded. Heights remain explicit floor-span assumptions.
    """
    if metadata.get('profile')!='source_architectural':return []
    from shapely.affinity import translate
    from .extended_building import make_component
    from .interior import polygon_of,polygons
    inserts={tuple([*e.get('block_path',[]),e['entity_id']]):e for e in drawing['entities'] if e['type']=='INSERT'}
    regions={r['region_id']:Polygon(r['boundary_mm']) for r in metadata.get('available_regions',[]) if r.get('boundary_mm')}
    result=[]
    from .plan_outlines import source_plan_outlines,ai_source_outlines
    candidates=[*drawing['entities'],*source_plan_outlines(drawing),*ai_source_outlines(drawing)]
    levels=metadata.get('storeys') or [dict(label=sid,elevation_mm=next(c.get('storey_elevation_mm',0.) for c in components if c['storey_id']==sid),
        height_mm=metadata.get('parameters',{}).get('wall_height_mm',3000.),region_id=metadata.get('selected_region',{}).get('region_id'),
        alignment={'translation_mm':[0.,0.]}) for sid in dict.fromkeys(c['storey_id'] for c in components)]
    for level in levels:
        scope=regions.get(level.get('region_id'));tx,ty=level['alignment']['translation_mm']
        occupied={cat:unary_union([polygon_of(c) for c in components if c['storey_id']==level['label'] and c['category']==cat and c['geometry_status']=='resolved']) for cat in NAMES}
        for e in candidates:
            if e.get('native_component') or e.get('status')=='parse_error':continue
            category=entity_architectural_category(e)
            if category not in occupied or e['type'] not in ('LWPOLYLINE','POLYLINE'):continue
            ancestors=[inserts.get(tuple(e.get('block_path',[])[:i])) for i in range(1,len(e.get('block_path',[]))+1)]
            if any(a and re.search(r'TTLB|ANNO|DIM|图框|标注|图例|家具|FURN',a['layer'],re.I) for a in ancestors):continue
            if e.get('storey_id') and e['storey_id']!=level['label']:continue
            if scope is None and len(metadata.get('storeys',[]))>1 and not e.get('storey_id'):continue
            # No endpoint completion in this supplement; only actual loops.
            pts=e.get('points_mm',[])
            if not pts or not (e.get('closed') or math.dist(pts[0][:2],pts[-1][:2])<.5):continue
            p,basis=outline_polygon(e)
            if p is None or (category=='wall' and 2*p.area/p.length>1000):continue
            if category not in ('wall','column') and not e.get('intake_hint'):continue
            if category in ('door','window') and not (100<=min(p.bounds[2]-p.bounds[0],p.bounds[3]-p.bounds[1])<=1200 and max(p.bounds[2]-p.bounds[0],p.bounds[3]-p.bounds[1])<=12000):continue
            if category=='beam' and 2*p.area/p.length>1500:continue
            if scope is not None and not scope.buffer(1).covers(p):continue
            p=translate(p,tx,ty)
            additional=p.difference(occupied[category].buffer(.5))
            if additional.area<max(2500,p.area*.02):continue
            for part in polygons(additional):
                if part.area<2500:continue
                basis=e.get('outline_basis','source_additional_closed_outline_with_assumed_height')
                assumptions=[dict(parameter='additional_outline_height_mm',value=level.get('height_mm',3000.),verified=False)]
                if 'derived_end_caps' in basis:assumptions.append(dict(parameter='wall_end_caps',value='measured aligned LINE endpoints; caps derived',verified=False))
                height=level.get('height_mm',3000.) if category in ('wall','column') else metadata.get('parameters',{}).get(f'{category}_height_mm',DEFAULTS[f'{category}_height_mm'])
                z=level['elevation_mm']+(metadata.get('parameters',{}).get('window_sill_mm',900.) if category=='window' else max(0.,level.get('height_mm',3000.)-height) if category=='beam' else 0.)
                assumptions[0]['value']=height
                c=make_component(part,category,level,e.get('source_entities',[e]),case_id,basis,z,height,assumptions)
                c['label']='补充源'+NAMES[category][2:]+' '+c['candidate_uid'][-5:]
                result.append(c)
            occupied[category]=unary_union([occupied[category],p])
    return result


def plan_regions(drawing):
    frames=[]
    texts=[e for e in drawing['entities'] if e.get('text') and e.get('points_mm')]
    plan_titles=[e for e in texts if re.search(r'平面图|floor\s*plan|roof\s*plan',e['text'],re.I)]
    for e in drawing['entities']:
        named_frame=bool(re.search(r'TTLB|SHEET|BORDER|TITLE|图框',e['layer'],re.I))
        if not named_frame and not (e['type'] in ('LWPOLYLINE','POLYLINE') and e.get('closed')):continue
        geometry=rectangle(e.get('points_mm',[]))
        if geometry and min(geometry['length_mm'],geometry['width_mm'])>20000:
            polygon=Polygon(geometry['footprint_mm'])
            if not named_frame and not any(polygon.covers(Point(t['points_mm'][0][:2])) for t in plan_titles):continue
            if not named_frame and re.search(r'面积|AREA|DEFPOINT',e['layer'],re.I):continue
            if any(f['polygon'].buffer(.5).covers(polygon) for f in frames):continue
            frames=[f for f in frames if not polygon.buffer(.5).covers(f['polygon'])]
            frames.append({'polygon':polygon,'source_entity_ids':[e['entity_id']]})
    frames.sort(key=lambda f:(-f['polygon'].centroid.y,f['polygon'].centroid.x))
    result=[]
    for i,frame in enumerate(frames):
        titles=[e for e in texts if re.search(r'平面图|立面图|剖面图|floor\s*plan|roof\s*plan',e['text'],re.I)
            and frame['polygon'].covers(Point(e['points_mm'][0][:2]))]
        floor_titles=[t for t in titles if re.search(r'平面图|floor\s*plan',t['text'],re.I)
                      and not re.search(r'屋顶|roof',t['text'],re.I)]
        if len(floor_titles)>1:
            # Several floor plans can share one large sheet border. Partition
            # its contents rather than treating the outer border as a building.
            scoped=[e for e in drawing['entities'] if e.get('points_mm') and
                    all(frame['polygon'].buffer(.5).covers(Point(p[:2])) for p in e['points_mm'])]
            children=title_plan_regions({**drawing,'entities':scoped},floor_titles)
            if children:
                for child in children:
                    boundary=Polygon(child['boundary_mm']).intersection(frame['polygon'])
                    if boundary.geom_type!='Polygon' or boundary.is_empty:continue
                    child.update(region_id=f'plan_{i+1}_{child["region_id"]}',bounds=list(boundary.bounds),
                                 boundary_mm=[list(p) for p in boundary.exterior.coords],
                                 frame_entity_ids=frame['source_entity_ids'],partition_basis='positioned_titles_in_shared_frame')
                    result.append(child)
                continue
        # A sheet can contain a detail title or a lower annex roof in addition
        # to its main floor plan. Keep the main floor rather than dropping it.
        primary=sorted(titles,key=lambda t:(bool(re.search('屋顶|roof',t['text'],re.I)),-len(t['text']),t['entity_id']))
        title=primary[0]['text'].strip() if primary else f'图幅 {i+1}'
        result.append(dict(region_id=f'plan_{i+1}',label=title,bounds=list(frame['polygon'].bounds),
            boundary_mm=[list(p) for p in frame['polygon'].exterior.coords],
            title_entity_id=primary[0]['entity_id'] if primary else None,
            frame_entity_ids=frame['source_entity_ids']))
    if not result:
        result=title_plan_regions(drawing,plan_titles)
    from .plan_semantics import decorate
    return decorate(result or [dict(region_id='modelspace',label='模型空间',bounds=None,title_entity_id=None,frame_entity_ids=[])],drawing)


def title_plan_regions(drawing,titles):
    """Partition an unframed multi-plan sheet by positioned drawing titles.

    Native or short literal plan titles and substantial architectural geometry
    enable this fallback. Cells follow the title grid, not guessed building
    footprints; every admitted object must remain wholly inside its cell.
    """
    titles=[t for t in titles if t.get('custom_class')=='TCH_DRAWINGNAME' or
            (len(t['text'].strip())<=70 and not re.search(r'参见|详见|说明|索引|图例|see\s|refer',t['text'],re.I))]
    geometry=[e for e in drawing['entities'] if entity_architectural_category(e) in ('wall','column')
              and e.get('points_mm') and len(e['points_mm'])>=2 and e.get('status')!='parse_error']
    if len(titles)<2 or len(geometry)<4:return []
    # A title grid cannot join unrelated input sheets sharing CAD coordinates.
    files={t.get('source_file',drawing['source_file']) for t in titles}
    if len(files)!=1:return []
    geometry=[e for e in geometry if e.get('source_file',drawing['source_file']) in files]
    if len(geometry)<4:return []
    points=[p[:2] for e in geometry for p in e['points_mm']]
    points.extend(t['points_mm'][0][:2] for t in titles)
    xmin,ymin=min(p[0] for p in points)-1000,min(p[1] for p in points)-1000
    xmax,ymax=max(p[0] for p in points)+1000,max(p[1] for p in points)+1000
    rows=[]
    for title in sorted(titles,key=lambda t:-t['points_mm'][0][1]):
        if not rows or abs(title['points_mm'][0][1]-rows[-1][0]['points_mm'][0][1])>5000:rows.append([])
        rows[-1].append(title)
    row_y=[sum(t['points_mm'][0][1] for t in row)/len(row) for row in rows]
    result=[];counts=Counter(t['text'].strip() for t in titles)
    for i,row in enumerate(rows):
        top=ymax if i==0 else (row_y[i-1]+row_y[i])/2
        bottom=ymin if i==len(rows)-1 else (row_y[i]+row_y[i+1])/2
        row=sorted(row,key=lambda t:t['points_mm'][0][0])
        for j,title in enumerate(row):
            x=title['points_mm'][0][0]
            left=xmin if j==0 else (row[j-1]['points_mm'][0][0]+x)/2
            right=xmax if j==len(row)-1 else (x+row[j+1]['points_mm'][0][0])/2
            if right<=left or top<=bottom:continue
            polygon=__import__('shapely').geometry.box(left,bottom,right,top)
            contained=[e for e in geometry if all(polygon.covers(Point(p[:2])) for p in e['points_mm'])]
            if not contained:continue
            number=len(result)+1;label=title['text'].strip()
            result.append(dict(region_id=f'title_plan_{number}',label=f'{label}（图幅 {number}）' if counts[label]>1 else label,
                original_title=label,bounds=list(polygon.bounds),boundary_mm=[list(p) for p in polygon.exterior.coords],
                title_entity_id=title['entity_id'],frame_entity_ids=[],partition_basis='positioned_titles_without_frames'))
    # Reject an unsupported grid instead of slicing many walls through their
    # middles. A few crossing source lines remain explicitly unassigned.
    if len(result)<2:return []
    assigned=sum(any(all(Polygon(r['boundary_mm']).covers(Point(p[:2])) for p in e['points_mm']) for r in result) for e in geometry)
    return result if assigned>=.9*len(geometry) else []


def outline_polygon(entity):
    points=entity.get('points_mm',[])
    if entity['type'] not in ('LWPOLYLINE','POLYLINE') or len(points)<3 or entity.get('curved'):return None,'unsupported_outline'
    if max(p[2] for p in points)-min(p[2] for p in points)>.5:return None,'non_planar'
    points=[[p[0],p[1]] if entity.get('source_entities') else [round(p[0],2),round(p[1],2)] for p in points]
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
    else:polygon=Polygon(points,entity.get('footprint_holes_mm',[]))
    if not polygon.is_valid or polygon.area<2500:return None,'invalid_or_tiny_outline'
    if implicit and 2*polygon.area/polygon.length>1000:return None,'open_outline_too_wide'
    return polygon,basis


def build_architectural_demo(drawing,case_id,options=None):
    options=dict(options or {})
    if options.get('region_id')=='independent_plans':options.pop('region_id')
    first=_build_architectural_demo(drawing,case_id,options)
    if first is None:return None
    components,metadata=first
    plans=[p for p in metadata['available_regions'] if p.get('boundary_mm')]
    independent=metadata.get('independent_plans') or metadata['profile']=='architectural_demo'
    if not options.get('split_independent_plans') or options.get('region_id') or not independent or len(plans)<2:return first
    results=[first if p['region_id']==metadata['selected_region']['region_id'] else
             _build_architectural_demo(drawing,case_id,{**options,'region_id':p['region_id']}) for p in plans]
    combined=[];levels=[];rejected=[]
    counts=Counter(p['label'] for p in plans)
    for index,(plan,result) in enumerate(zip(plans,results),1):
        if result is None:continue
        items,meta=result
        label=plan['label'] if counts[plan['label']]==1 else f'{plan["label"]}（图幅 {index}）'
        plan['model_storey_id']=label
        for c in items:c['storey_id']=label
        combined.extend(items);rejected.extend(meta.get('rejected_source_entities',[]))
        levels.append(dict(label=label,region_id=plan['region_id'],elevation_mm=0.,
                           alignment={'translation_mm':[0.,0.]},independent_plan=True))
    selected=dict(region_id='independent_plans',label='全部独立图幅（分别建模）',bounds=None,
                  frame_entity_ids=[],title_entity_id=None,architectural_entity_count=len(combined))
    metadata={**metadata,'selected_region':selected,'available_regions':[selected,*plans],
        'storeys':levels,'independent_plans':True,'all_independent_plans':True,
        'component_counts':dict(Counter(c['category'] for c in combined)),
        'rejected_source_entities':rejected,
        'note':'Independent drawing plans modeled separately in original CAD coordinates. They are not aligned or stacked as a single building. Missing heights remain explicit demonstration assumptions.'}
    from .building_groups import group_buildings
    group_buildings(combined,metadata,drawing,options)
    return combined,metadata


def _build_architectural_demo(drawing,case_id,options=None):
    options=options or {}
    parameters={key:float(options.get(key,value)) for key,value in DEFAULTS.items()}
    if any(not math.isfinite(v) or not 50<=v<=20000 for v in parameters.values()):
        raise ValueError('Demonstration dimensions must be finite and between 50 and 20000 mm.')
    if 'storey_height_mm' in options:
        height=float(options['storey_height_mm'])
        if not math.isfinite(height) or not 500<=height<=20000:raise ValueError('Invalid storey height')
        parameters['storey_height_mm']=height
    if any(e.get('native_component') for e in drawing['entities']):
        return build_native_architecture(drawing,case_id,options,parameters)
    from .plan_outlines import source_plan_outlines,ai_source_outlines
    inserts={tuple([*e.get('block_path',[]),e['entity_id']]):e for e in drawing['entities'] if e['type']=='INSERT'}
    def eligible_source(e):
        parents=[inserts.get(tuple(e.get('block_path',[])[:i])) for i in range(1,len(e.get('block_path',[]))+1)]
        return bool(entity_architectural_category(e) and e.get('points_mm') and not any(p and re.search(r'ANNO|TTLB|DIM|图框|标注|家具|FURN|LEGEND|图例',p['layer']+' '+p.get('block_name',''),re.I) for p in parents))
    eligible=[e for e in drawing['entities'] if eligible_source(e)]
    regions=plan_regions(drawing)
    for region in regions:
        scope=Polygon(region['boundary_mm']) if region['bounds'] else None
        region['architectural_entity_count']=sum(scope is None or all(scope.buffer(.5).covers(Point(p[:2])) for p in e['points_mm']) for e in eligible)
    available=[r for r in regions if r['architectural_entity_count'] and eligible_floor(r)]
    if not any(r.get('ai_plan_decision') for r in available) and any(re.search(r'平面图|floor\s*plan',r['label'],re.I) for r in available):
        available=[r for r in available if re.search(r'平面图|floor\s*plan',r['label'],re.I)]
    if not available:return None
    region_id=options.get('region_id') or available[0]['region_id']
    region=next((r for r in available if r['region_id']==region_id),None)
    if region is None:raise ValueError('Selected drawing plan is unavailable.')
    scope=Polygon(region['boundary_mm']) if region['bounds'] else None
    # Generate bounded line-loop/pair candidates inside the chosen plan. A
    # dense multi-plan layer must not exhaust a single plan's pairing budget.
    scoped=[e for e in drawing['entities'] if e['type']=='INSERT' or scope is None or
            (e.get('points_mm') and all(scope.buffer(.5).covers(Point(p[:2])) for p in e['points_mm']))]
    eligible=[e for e in [*scoped,*source_plan_outlines({**drawing,'entities':scoped}),*ai_source_outlines(drawing)] if eligible_source(e)]
    grouped={};rejected=[]
    for e in eligible:
        if scope is not None and not all(scope.buffer(.5).covers(Point(p[:2])) for p in e['points_mm']):continue
        polygon,basis=outline_polygon(e)
        if polygon is None:
            rejected.append(dict(source_entity_path=e['uid'],reason=basis));continue
        category=entity_architectural_category(e)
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
            derivations=sorted({e['outline_basis'] for e,_ in contributors if e.get('outline_basis')})
            contributors=[(row,basis) for e,basis in contributors for row in e.get('source_entities',[e])]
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
            if derivations:
                c['geometry_derivation']+=' Source reconstruction: '+', '.join(derivations)+'.'
                if any('derived_end_caps' in basis for basis in derivations):
                    c['modeling_assumptions'].append(dict(parameter='wall_end_caps',value='measured aligned LINE endpoints; caps derived',verified=False))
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
        ignored_nonarchitectural_entities=sum(not entity_architectural_category(e) for e in drawing['entities']),
        component_counts=dict(Counter(c['category'] for c in components)),
        verified=False,note='Simplified source-outline model with explicit vertical parameters. Plans are independent, not aligned storeys; review against CAD.')
    return components,metadata


def _build_native_plan(drawing,case_id,options,parameters):
    """Recover each source component, preserving its own height and identity."""
    native=[e for e in drawing['entities'] if e.get('native_component')]
    # Furniture/legend glyphs may themselves have been authored with TCH_WALL.
    # Keep this exclusion deterministic across local and cloud runs.
    negative=re.compile(r'家具|FURN|TTLB|图框|LEGEND|图例',re.I)
    excluded=[e for e in native if negative.search(e['layer'])]
    entities=[e for e in native if not negative.search(e['layer'])]
    regions=plan_regions(drawing)
    for region in regions:
        boundary=Polygon(region['boundary_mm']) if region['bounds'] else None
        region['architectural_entity_count']=sum(boundary is None or
            boundary.buffer(.5).covers(Polygon(e['native_component']['footprint_mm'])) for e in entities)
    available=[r for r in regions if r['architectural_entity_count'] and eligible_floor(r)]
    if not any(r.get('ai_plan_decision') for r in available) and any(re.search(r'平面图|floor\s*plan',r['label'],re.I) for r in available):
        available=[r for r in available if re.search(r'平面图|floor\s*plan',r['label'],re.I)]
    if not available:return None
    selected=options.get('region_id') or available[0]['region_id']
    region=next((r for r in available if r['region_id']==selected),None)
    if region is None:raise ValueError('Selected drawing plan is unavailable.')
    boundary=Polygon(region['boundary_mm']) if region['bounds'] else None
    components=[]
    for entity in entities:
        native=entity['native_component']
        if boundary is not None and not boundary.buffer(.5).covers(Polygon(native['footprint_mm'])):continue
        category=native['category'];ids=[*entity.get('block_path',[]),entity['entity_id']]
        suffix='-'+hashlib.sha256(entity['uid'].encode()).hexdigest()[:10] if entity.get('block_path') else ''
        component=dict(**native,component_id=f'{case_id}:tch-{entity["entity_id"]}{suffix}',candidate_uid=entity['uid'],
            case_id=case_id,storey_id=region['label'],label=f'{entity.get("source_family") or entity["custom_class"]} {entity["entity_id"]}',
            source_file=entity['source_file'],source_entity_ids=ids,source_entity_paths=[entity['uid']],
            layer=entity['layer'],geometry_status='resolved',is_untyped_opening=category=='unknown' and entity['custom_class']=='TCH_OPENING',
            semantic_confidence=None,confidence_basis='source_custom_class_experimental_requires_review',
            modeling_basis='source_custom_object',geometry_derivation=entity['custom_layout'],
            host_id=None,warnings=['CUSTOM_OBJECT_ADAPTER_REQUIRES_REVIEW'],modeling_assumptions=[],dimension_evidence=[],
            source_schedule_category=category if category!='unknown' else None,source_schedule_category_evidence=ids)
        if category=='unknown':
            component['warnings'].append('CUSTOM_OPENING_FAMILY_UNKNOWN')
            component['label']=f'未定类型洞口 {entity["entity_id"]}'
        for field in ('x_mm','y_mm','length_mm','width_mm','height_mm','z_mm','rotation_deg'):
            component['dimension_evidence'].append(dict(field=field,value=component[field],source_type='CUSTOM_OBJECT',
                source_file=entity['source_file'],entity_ids=ids,
                calculation=f'Experimental {entity["custom_class"]} decoder {entity["adapter_version"]}; '
                    f'layout={entity["custom_layout"]}; field offsets={entity["field_offsets"]}; source units scale={drawing["unit_scale_to_mm"]}; '
                    'original payload and hashes in input/converted/source-objects.json.'))
        components.append(component)
    metadata=dict(profile='source_architectural',parameters=parameters,selected_region=region,available_regions=available,
        ignored_regions=[r for r in regions if r not in available],rejected_source_entities=[
            dict(source_entity_path=e['uid'],reason='SOURCE_NON_BUILDING_LAYER',layer=e['layer']) for e in excluded
            if boundary is None or boundary.buffer(.5).covers(Polygon(e['native_component']['footprint_mm']))],
        component_counts=dict(Counter(c['category'] for c in components)),verified=False,
        custom_object_recovery={k:v for k,v in drawing.get('custom_object_recovery',{}).items() if k!='objects'},
        note='Source custom-object model. Each wall/column/opening retains CAD geometry and vertical fields; '
            'experimental adapter requires enabled-CAD verification. No beams, slabs or floor alignment invented.')
    return (components,metadata) if components else None


def column_translation(reference,target,tolerance=2.):
    """Only accept a unique, well-supported translation of column constellations."""
    import numpy as np
    from scipy.spatial import cKDTree
    def centers(components):
        return np.array([[sum(p[i] for p in c['footprint_mm'])/len(c['footprint_mm']) for i in (0,1)]
            for c in components if c['category']=='column'])
    a,b=centers(reference),centers(target)
    if min(len(a),len(b))<3:return None
    votes=Counter(tuple(np.round((x-y)/tolerance).astype(int)) for x in a for y in b)
    tree=cKDTree(a);scored=[]
    for shift,_ in votes.most_common(30):
        delta=np.array(shift,dtype=float)*tolerance
        distances,indices=tree.query(b+delta)
        matched=[i for i,d in enumerate(distances) if d<=tolerance]
        if len({indices[i] for i in matched})!=len(matched):continue
        if len(matched)<3:continue
        delta=np.median([a[indices[i]]-b[i] for i in matched],axis=0)
        distances,indices=tree.query(b+delta)
        matched=[i for i,d in enumerate(distances) if d<=tolerance]
        if any(math.dist(delta,s['translation_mm'])<tolerance for s in scored):continue
        scored.append(dict(translation_mm=delta.tolist(),matched_columns=len(matched),
            max_residual_mm=max(float(distances[i]) for i in matched),
            source_pairs=[[int(indices[i]),int(i)] for i in matched]))
    scored.sort(key=lambda r:-r['matched_columns'])
    if not scored:return None
    best=scored[0]
    if best['matched_columns']<max(3,math.ceil(.8*min(len(a),len(b))),math.ceil(.5*max(len(a),len(b)))):return None
    if len(scored)>1 and scored[1]['matched_columns']>=best['matched_columns']-max(1,math.ceil(best['matched_columns']*.1)):return None
    pts=a[[pair[0] for pair in best['source_pairs']]]
    if Polygon(pts).convex_hull.area<1_000_000:return None
    ac=[c for c in reference if c['category']=='column'];bc=[c for c in target if c['category']=='column']
    best['source_entity_pairs']=[[ac[i]['source_entity_ids'],bc[j]['source_entity_ids']] for i,j in best.pop('source_pairs')]
    best.update(method='unique non-collinear repeated column constellation; translation only',verified=False)
    return best


def build_native_architecture(drawing,case_id,options,parameters):
    first=_build_native_plan(drawing,case_id,{**options,'region_id':None},parameters)
    if first is None:return None
    plans=first[1]['available_regions']
    from .vertical_annotations import floor_key
    keys=[floor_key(p['label']) for p in plans]
    if all(isinstance(k,int) for k in keys) and len(set(keys))==len(keys):
        plans=sorted(plans,key=lambda p:floor_key(p['label']))
    if len(plans)==1:return _build_native_plan(drawing,case_id,options,parameters)
    ai_groups={p.get('ai_plan_decision',{}).get('building_ref') for p in plans if p.get('ai_plan_decision')}
    # A region reference is a grouping anchor, not evidence of distinct projects.
    heading_uids={e['uid'] for e in drawing['entities'] if e.get('text') and re.fullmatch(r'.{0,40}(?:别墅|住宅楼|办公楼|教学楼|宿舍楼|公寓楼|号楼|栋|building|villa)',e['text'].strip(),re.I)}
    if len(ai_groups)>1 and ai_groups<=heading_uids:
        result=_build_native_plan(drawing,case_id,options,parameters)
        result[1]['independent_plans']=True
        return result
    # Duplicate floor titles indicate alternatives / multiple buildings. Keep
    # them individually selectable, never silently turn them into six storeys.
    if len(set(keys))!=len(keys):
        result=_build_native_plan(drawing,case_id,options,parameters)
        result[1]['independent_plans']=True
        result[1]['note']+=' Multiple plans have repeated floor titles; select a plan independently. They are not automatically stacked.'
        return result
    # Elevations between independent plans are explicit adjustable assumptions;
    # horizontal transforms are independently supported by repeated source columns.
    plan_results=[_build_native_plan(drawing,case_id,{**options,'region_id':p['region_id']},parameters) for p in plans]
    reference=plan_results[0][0];alignments=[dict(translation_mm=[0.,0.],matched_columns=0,reference_plan=True)]
    for index,result in enumerate(plan_results[1:],1):
        alignment=column_translation(reference,result[0])
        if alignment is None:
            alternatives=[]
            for j in range(1,index):
                if alignments[j] is None:continue
                relative=column_translation(plan_results[j][0],result[0])
                if relative is None:continue
                relative['translation_mm']=[a+b for a,b in zip(alignments[j]['translation_mm'],relative['translation_mm'])]
                relative.update(reference_plan_region_id=plans[j]['region_id'],chained_alignment=True)
                alternatives.append(relative)
            if alternatives and all(math.dist(a['translation_mm'],alternatives[0]['translation_mm'])<=2 for a in alternatives):
                alignment=max(alternatives,key=lambda a:a['matched_columns'])
        alignments.append(alignment)
    aligned=all(a is not None for a in alignments)
    building=dict(region_id='building',label='整栋建筑（按柱网对齐）',bounds=None,
        frame_entity_ids=[h for p in plans for h in p['frame_entity_ids']],title_entity_id=None,
        architectural_entity_count=sum(p['architectural_entity_count'] for p in plans))
    chosen=options.get('region_id') or ('building' if aligned else plans[0]['region_id'])
    if chosen!='building':
        result=_build_native_plan(drawing,case_id,{**options,'region_id':chosen},parameters)
        if aligned:result[1]['available_regions']=[building,*plans]
        else:result[1]['independent_plans']=True
        return result
    if not aligned:raise ValueError('Floor column patterns do not support a unique translation; select one independent plan.')
    storey_height=float(options.get('storey_height_mm',3000.))
    if not math.isfinite(storey_height) or not 500<=storey_height<=20000:raise ValueError('Invalid storey height')
    components=[];levels=[]
    for index,((items,meta),alignment) in enumerate(zip(plan_results,alignments)):
        tx,ty=alignment['translation_mm'];base=index*storey_height
        levels.append(dict(region_id=meta['selected_region']['region_id'],label=meta['selected_region']['label'],
            elevation_mm=base,elevation_verified=False,alignment=alignment))
        for c in items:
            c['source_footprint_mm']=[list(p) for p in c['footprint_mm']]
            c['source_z_mm']=c['z_mm'];c['storey_elevation_mm']=base
            c['footprint_mm']=[[x+tx,y+ty] for x,y in c['footprint_mm']]
            c['x_mm']+=tx;c['y_mm']+=ty;c['z_mm']+=base
            c['modeling_assumptions'].append(dict(parameter='storey_elevation_mm',value=base,verified=False,
                calculation=f'plan order × adjustable storey height {storey_height:g} mm; not an annotated floor elevation'))
            c['warnings'].append('STOREY_ELEVATION_ASSUMED')
            for e in c['dimension_evidence']:
                if e['field'] in ('x_mm','y_mm'):
                    e['value']=c[e['field']];e['source_type']='DERIVED'
                    e['calculation']+=f'; source column translation {[tx,ty]}, matches={alignment.get("matched_columns",0)}; source pairs in modeling metadata'
                if e['field']=='z_mm' and base:
                    e.update(value=c['z_mm'],source_type='DEMO_PARAMETER',entity_ids=[],
                        calculation=f'Source local z {c["source_z_mm"]:g} + unverified floor elevation {base:g} mm')
            components.append(c)
    metadata={**first[1],'profile':'source_architectural','selected_region':building,'available_regions':[building,*plans],
        'parameters':{**parameters,'storey_height_mm':storey_height},'storeys':levels,
        'component_counts':dict(Counter(c['category'] for c in components)),
        'rejected_source_entities':[r for _,meta in plan_results for r in meta['rejected_source_entities']],
        'note':'Plans aligned by a unique repeated column constellation. Storey elevations are adjustable demonstration assumptions, '
            'not recovered annotated elevations. Individual object heights/depths remain source values. No structural beams/slabs invented.'}
    return components,metadata

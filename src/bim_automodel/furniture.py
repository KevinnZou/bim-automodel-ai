"""Source-positioned furniture symbols with explicitly assumed 3D templates.

Furniture is a separate optional result, never a seventh building accuracy class.
Names/types may be reviewed by an LLM; its output cannot change any coordinates.
"""
from .llm_config import model_config
from collections import Counter,defaultdict
import hashlib
import math
from pathlib import Path
import re
import time

from shapely import set_precision
from shapely.affinity import translate
from shapely.geometry import LineString,MultiPoint,Point,Polygon
from shapely.ops import polygonize,unary_union

from .common import dump_json
from .interior import polygon_of,polygons
from .recognition import rectangle

NAMES={'table':'桌','chair':'椅','cabinet':'柜','sofa':'沙发','bed':'床','equipment':'健身器材','unknown':'待确认家具','toilet':'坐便器','squat_toilet':'蹲便器','urinal':'小便器','washbasin':'洗手盆','sanitary':'洁具'}
HEIGHTS={'table':750.,'chair':850.,'cabinet':1800.,'sofa':850.,'bed':650.,'equipment':1100.,'unknown':750.,'toilet':420.,'squat_toilet':80.,'urinal':1050.,'washbasin':800.,'sanitary':600.}
POSITIVE=re.compile(r'家具|FURN|(?:^|[^A-Z])FUR(?:$|[^A-Z])|座椅|CHAIR|SEAT|DESK|TABLE|CABINET|SOFA|BED|EXERCISE|TREADMILL|桌|椅|柜|沙发|床|健身器|SANITARY|LVTRY|BASIN|TOILET|TOLIET|URINAL|洁具|便器|洗手盆',re.I)
NEGATIVE=re.compile(r'TTLB|图框|标注|DIM|ANNO|STAIR|楼梯|图例|LEGEND',re.I)
TERMS={'chair':r'椅|CHAIR|SEAT','table':r'桌|DESK|TABLE','cabinet':r'柜|CABINET|SHELF','sofa':r'沙发|SOFA',
    'toilet':r'坐便|马桶|便器|TOILET|WATER.?CLOSET','washbasin':r'洗手盆|洗脸盆|BASIN|LAVATORY'}
POLICY=dict(version='furniture-v1',min_short_mm=200.,max_long_mm=6500.,max_area_m2=20.,
            line_snap_mm=.5,max_candidates=1000,source_overlap_rejection=.2,inferred_type_min_confidence=.7,
            heights_mm=HEIGHTS,geometry='source footprint; simplified 3D template, all vertical dimensions unverified')


def inferred_kind_size_ok(kind,length_mm,width_mm):
    """Broad physical lower bounds, using measured source extents, never AI numbers.

    These reject tiny glyph fragments masquerading as full furniture. They are
    plausibility checks rather than product dimensions or engineering standards.
    """
    short,long=sorted((length_mm,width_mm))
    if not all(math.isfinite(v) and v>0 for v in (short,long)):return False
    minimum={'bed':(400,900),'sofa':(300,600),'chair':(200,250),'table':(200,350),
             'cabinet':(150,350),'equipment':(250,400),'toilet':(180,300),
             'squat_toilet':(200,250),'urinal':(150,200),'washbasin':(180,250)}.get(kind,(0,0))
    return short>=minimum[0] and long>=minimum[1]


def kind_from_name(name):
    if re.search(r'床|\bBED\b|EXAM.?BED',name,re.I):return 'bed'
    if re.search(r'健身器|跑步机|EXERCISE|TREADMILL',name,re.I):return 'equipment'
    if re.search(r'蹲便|SQUAT',name,re.I):return 'squat_toilet'
    if re.search(r'小便器|URINAL',name,re.I):return 'urinal'
    matches=[kind for kind,pattern in TERMS.items() if re.search(pattern,name,re.I)]
    if len(matches)>1 and 'sanitary' in matches:matches.remove('sanitary')
    if not matches and re.search(r'洁具|LVTRY|SANITARY|TOLIET',name,re.I):return 'sanitary'
    return matches[0] if len(matches)==1 else 'unknown'


def source_points(entity):
    if entity.get('status')=='parse_error':return []
    if entity['type'] not in ('LINE','LWPOLYLINE','POLYLINE','ARC','CIRCLE','ELLIPSE','SPLINE'):return []
    if entity.get('curved') and not entity.get('curve_points_mm'):return []
    return entity.get('curve_points_mm') or entity.get('points_mm',[])


def _acceptable(p):
    if p.geom_type!='Polygon' or not p.is_valid or p.is_empty or p.area<40000 or p.area>20e6:return False
    r=list(p.minimum_rotated_rectangle.exterior.coords)
    edges=[math.dist(a,b) for a,b in zip(r,r[1:])]
    return min(edges)>=200 and max(edges)<=6500 and max(edges)/min(edges)<=16


def detect_furniture(drawing,components,interior,metadata=None):
    metadata=metadata or {}
    entities=drawing['entities'];inserts={tuple([*e.get('block_path',[]),e['entity_id']]):e for e in entities if e['type']=='INSERT'}
    geometry=[e for e in entities if source_points(e)]
    by_insert=defaultdict(list)
    for e in geometry:
        for depth in range(1,len(e.get('block_path',[]))+1):by_insert[tuple(e['block_path'][:depth])].append(e)
    regions={r['region_id']:r for r in metadata.get('available_regions',[]) if r.get('boundary_mm')}
    levels=metadata.get('storeys') or [dict(label=sid,elevation_mm=next((c.get('storey_elevation_mm',0.) for c in components if c['storey_id']==sid),0.),
        region_id=metadata.get('selected_region',{}).get('region_id'),alignment={'translation_mm':[0,0]}) for sid in dict.fromkeys(c['storey_id'] for c in components)]
    if not levels:levels=[dict(label='UNASSIGNED',elevation_mm=0.,alignment={'translation_mm':[0,0]})]
    result=dict(policy=POLICY,items=[],rejected=[],unsupported=[],summary={})
    def eligible(e):
        ancestry=[inserts.get(tuple(e.get('block_path',[])[:i])) for i in range(1,len(e.get('block_path',[]))+1)]
        if any(parent and NEGATIVE.search(parent['layer']+' '+parent.get('block_name','')) for parent in ancestry):return False
        name=e.get('block_name','')
        hint=e.get('intake_hint',{})
        ai_eligible=hint.get('basis')=='llm_source_group_inference_requires_review' and hint.get('role') in ('furniture','sanitary')
        return not NEGATIVE.search(e['layer']+' '+name) and bool(POSITIVE.search(e['layer']+' '+name) or ai_eligible)
    for level in levels:
        sid=level['label'];tx,ty=level['alignment']['translation_mm'];base=level['elevation_mm']
        region=regions.get(level.get('region_id'));scope=Polygon(region['boundary_mm']) if region else None
        walls=[polygon_of(c) for c in components if c['storey_id']==sid and c['category'] in ('wall','column') and c['geometry_status']=='resolved']
        floor_spaces=[(s,polygon_of(s).buffer(2)) for s in interior['spaces'] if s['storey_id']==sid]
        domain=unary_union(walls).convex_hull.buffer(1000) if walls else None
        solids=unary_union(walls)
        accepted=[];claimed=set()
        def in_scope(poly,sources):
            if any(e.get('storey_id') and e['storey_id']!=sid for e in sources):return False
            if not scope and len(levels)>1:
                files={c['source_file'] for c in components if c['storey_id']==sid}
                if not any(e.get('storey_id')==sid for e in sources) and not all(e.get('source_file') in files for e in sources):return False
            translated=translate(poly,tx,ty)
            return (scope is None or scope.buffer(1).covers(poly)) and (domain is None or domain.covers(translated))
        def add(poly,sources,basis,kind='unknown',source_name='',claim=True):
            if poly.is_valid and poly.minimum_clearance<.01:
                repaired=set_precision(poly.simplify(.01,preserve_topology=True),.01)
                if repaired.geom_type=='Polygon' and not repaired.is_empty:poly=repaired
            if not _acceptable(poly) or not in_scope(poly,sources):return False
            # A lone large circle on a sanitary layer is commonly the wheelchair
            # clearance graphic, not a physical plumbing fixture.
            geometry_sources=[e for e in sources if source_points(e)]
            if kind=='sanitary' and len(geometry_sources)==1 and geometry_sources[0]['type']=='CIRCLE' and 1200<=math.sqrt(poly.area/math.pi)*2<=2000:
                result['rejected'].append(dict(storey_id=sid,source_entity_ids=[e['entity_id'] for e in sources],reason='SANITARY_CLEARANCE_CIRCLE_NOT_A_FIXTURE'));return False
            shifted=translate(poly,tx,ty)
            if not solids.is_empty and shifted.intersection(solids).area/poly.area>POLICY['source_overlap_rejection']:
                result['rejected'].append(dict(storey_id=sid,source_entity_ids=[e['entity_id'] for e in sources],reason='FURNITURE_SYMBOL_OVERLAPS_BUILDING_GEOMETRY'));return False
            for old in accepted:
                other=polygon_of(old)
                if shifted.intersection(other).area/min(shifted.area,other.area)>.92:
                    if other.buffer(.5).covers(shifted):
                        new=[e for e in sources if e['uid'] not in old['source_entity_paths']]
                        old['source_entity_ids']=sorted(set(old['source_entity_ids'])|{e['entity_id'] for e in new})
                        old['source_entity_paths']=sorted(set(old['source_entity_paths'])|{e['uid'] for e in new})
                        old.setdefault('symbol_lines_mm',[]).extend([[[p[0]+tx,p[1]+ty] for p in source_points(e)] for e in new if len(source_points(e))>1])
                        claimed.update(e['uid'] for e in new)
                    return False
            if len(result['items'])+len(accepted)>=POLICY['max_candidates']:
                budget=result.setdefault('candidate_budget',dict(limit=POLICY['max_candidates'],rejected_attempts=0,retained_partial_result=True))
                budget['rejected_attempts']+=1
                return False
            rect=rectangle([[x,y,0.] for x,y in shifted.minimum_rotated_rectangle.exterior.coords][:-1])
            paths=sorted({e['uid'] for e in sources});key=hashlib.sha256((sid+'|'+basis+'|'+','.join(paths)).encode()).hexdigest()[:14]
            accepted.append(dict(component_id=f'furniture:{key}',candidate_uid=key,category='furniture',furniture_kind=kind,
                label=NAMES[kind],source_name=source_name,source_file=sources[0].get('source_file',drawing['source_file']),
                source_entity_ids=sorted({e['entity_id'] for e in sources}),source_entity_paths=paths,
                source_footprint_mm=list(map(list,poly.exterior.coords))[:-1],footprint_kind='polygon',
                footprint_mm=list(map(list,shifted.exterior.coords))[:-1],footprint_holes_mm=[],
                x_mm=shifted.bounds[0],y_mm=shifted.bounds[1],rotation_deg=0.,length_mm=rect['length_mm'],width_mm=rect['width_mm'],
                template_frame=rect,storey_id=sid,storey_elevation_mm=base,z_mm=base,height_mm=HEIGHTS[kind],
                geometry_status='resolved',footprint_basis=basis,type_basis='source_name' if kind!='unknown' else 'unclassified_source_symbol',
                semantic_confidence=None,geometry_verified=False,height_verified=False,
                modeling_basis='source_furniture_symbol_with_assumed_template',warnings=['FURNITURE_TEMPLATE_DIMENSIONS_ASSUMED']+(['FURNITURE_TYPE_UNCERTAIN'] if kind=='unknown' else []),
                layer=';'.join(sorted({e['layer'] for e in sources})),space_id=None,space_name=None))
            accepted[-1]['symbol_lines_mm']=[]
            for e in sources:
                pts=[[p[0]+tx,p[1]+ty] for p in source_points(e)]
                if len(pts)<2:continue
                if e.get('closed') and pts[0]!=pts[-1]:pts.append(pts[0])
                accepted[-1]['symbol_lines_mm'].append(pts)
            if claim:claimed.update(paths)
            return True
        # AI supplies membership/kind only; source topology and local size/overlap checks build the object.
        uid_lookup={e['uid']:e for e in entities}
        for obj in drawing.get('intake_objects',[]):
            if obj['role'] not in ('furniture','sanitary') or obj['confidence']<.85:continue
            rows=[]
            for uid in obj['source_uids']:
                entity=uid_lookup[uid]
                if entity['type']=='INSERT':rows.extend(by_insert.get(tuple([*entity.get('block_path',[]),entity['entity_id']]),[]))
                elif source_points(entity):rows.append(entity)
            rows=list({e['uid']:e for e in rows}.values())
            if not rows or any(e['uid'] in claimed for e in rows):continue
            lines=[];outlines=[]
            for entity in rows:
                pts=[p[:2] for p in source_points(entity)]
                if len(pts)<2:continue
                if entity.get('closed') and len(pts)>=3:
                    poly=Polygon(pts)
                    if poly.is_valid:outlines.append(poly)
                    pts=[*pts,pts[0]] if pts[-1]!=pts[0] else pts
                lines.append(LineString(pts))
            if lines:outlines.extend(polygonize(unary_union(lines)))
            outer=[p for p in outlines if p.is_valid and _acceptable(p) and all(p.buffer(.5).covers(line) for line in lines)]
            if not outer:
                result['rejected'].append(dict(storey_id=sid,source_entity_ids=[e['entity_id'] for e in rows],reason='AI_SOURCE_ASSEMBLY_HAS_NO_CLOSED_OUTLINE'));continue
            poly=min(outer,key=lambda p:p.area)
            kind=obj['kind']
            if kind!='unknown':
                from .symbol_library import detailed
                # Ink has to contain actual internal detail, not only an outer rectangle.
                detail=unary_union(lines).difference(poly.boundary.buffer(max(poly.bounds[2]-poly.bounds[0],poly.bounds[3]-poly.bounds[1])*.02)).length
                if len(lines)<2 or detail<max(poly.bounds[2]-poly.bounds[0],poly.bounds[3]-poly.bounds[1])*.08:kind='unknown'
            if add(poly,rows,'ai_selected_source_closed_assembly',kind,obj['object_id']):
                accepted[-1].update(type_basis='llm_source_assembly_inference_requires_review',semantic_confidence=obj['confidence'],ai_source_object=obj)
                accepted[-1]['warnings'].append('AI_SOURCE_ASSEMBLY_REQUIRES_REVIEW')
                c=accepted[-1]
                if kind!='unknown' and not inferred_kind_size_ok(kind,c['length_mm'],c['width_mm']):
                    c.update(furniture_kind='unknown',ai_source_type_rejection=dict(reason='SOURCE_SIZE_INCOMPATIBLE_WITH_TYPE',proposed_kind=kind,measured_size_mm=[c['length_mm'],c['width_mm']]))
                    c['warnings'].append('AI_TYPE_REJECTED_SOURCE_SIZE')
                # Membership/role may be accepted while the proposed type is
                # unknown or rejected. Keep its score in ai_source_object only.
                c['semantic_confidence']=obj['confidence'] if c['furniture_kind']!='unknown' else None
                c['confidence_basis']='llm_self_report_not_calibrated' if c['furniture_kind']!='unknown' else 'unclassified_source_geometry'
        # Named nested symbols take priority over compound parent assemblies.
        ordered=sorted(inserts.items(),key=lambda pair:(kind_from_name(pair[1]['block_name'])=='unknown',-len(pair[0]),pair[0]))
        for path,e in ordered:
            children=by_insert.get(path,[])
            if not children or (not eligible(e) and not any(eligible(c) for c in children)):continue
            if any(c['uid'] in claimed for c in children):continue
            kind=kind_from_name(e['block_name']+' '+e['layer'])
            points=[p[:2] for c in children for p in source_points(c)]
            if len(points)<3:continue
            if kind in ('unknown','table','chair'):
                from .furniture_refinement import desk_chair_parts
                from .furniture_assemblies import seating_assembly_parts
                pieces=(seating_assembly_parts(children) or (desk_chair_parts(children) if kind=='unknown' else [])) if len(children)<=200 else []
                if pieces and all(_acceptable(p) and in_scope(p,rows) and (solids.is_empty or translate(p,tx,ty).intersection(solids).area/p.area<=POLICY['source_overlap_rejection']) for p,rows,_,_ in pieces):
                    for outline,rows,piece_kind,evidence in pieces:
                        if add(outline,[e,*rows],'source_compound_closed_outline','unknown',e['block_name']):
                            accepted[-1].update(furniture_kind=piece_kind,type_basis='compound_layout_inference_requires_review',compound_evidence=evidence)
                            accepted[-1]['warnings']=[w for w in accepted[-1]['warnings'] if w!='FURNITURE_TYPE_UNCERTAIN']+['FURNITURE_TYPE_INFERRED_REQUIRES_REVIEW']
                    continue
            poly=MultiPoint(points).minimum_rotated_rectangle
            outer=[]
            for child in children:
                if len(source_points(child))>=3 and (child['type']=='CIRCLE' or (child['type'] in ('LWPOLYLINE','POLYLINE','ELLIPSE','SPLINE') and child.get('closed'))):
                    outline=Polygon([p[:2] for p in source_points(child)])
                    if outline.is_valid and outline.buffer(1).covers(MultiPoint(points)):outer.append(outline)
            if kind in ('sanitary','toilet','squat_toilet','urinal','washbasin') and len(children)<=200:
                from .furniture_assemblies import closed_outlines
                outer.extend(p for p,_ in closed_outlines(children) if p.buffer(1).covers(MultiPoint(points)))
            if outer:poly=min(outer,key=lambda p:p.area)
            # Unknown large/compound blocks are split using their closed source
            # outlines below, instead of becoming one furniture-sized solid.
            if kind=='unknown' and (poly.area>3e6 or max(poly.bounds[2]-poly.bounds[0],poly.bounds[3]-poly.bounds[1])>3200):continue
            add(poly,[e,*children],'source_block_outer_outline' if outer else 'source_block_oriented_bounds',kind,e['block_name'])
        # Closed source outlines and circles on explicit furniture layers.
        loose=[]
        for e in geometry:
            if e['uid'] in claimed or not eligible(e):continue
            points=source_points(e)
            if e['type']=='CIRCLE' or (e['type'] in ('LWPOLYLINE','POLYLINE','ELLIPSE','SPLINE') and (e.get('closed') or math.dist(points[0][:2],points[-1][:2])<=.5)):
                if len(points)>=3:loose.append((Polygon([p[:2] for p in points]),e))
        # Larger outer outlines absorb nested detail outlines, not other nearby
        # furniture. Open curves are never closed merely by a bounding rectangle.
        for poly,e in sorted(loose,key=lambda pair:-pair[0].area):
            add(poly,[e],'source_closed_outline',kind_from_name(e['layer']),e['layer'])
        # Exploded LINE/ARC outlines: only exact bounded loops after 0.5mm snap.
        grouped=defaultdict(list)
        for e in geometry:
            if e['uid'] not in claimed and eligible(e) and e['type'] in ('LINE','ARC','ELLIPSE','SPLINE','LWPOLYLINE','POLYLINE'):
                grouped[(tuple(e.get('block_path',[])),e['layer'],e.get('source_file'))].append(e)
        for _,sources in grouped.items():
            lines=[set_precision(LineString([p[:2] for p in source_points(e)]),POLICY['line_snap_mm']) for e in sources if len(source_points(e))>1]
            for poly in sorted(polygonize(unary_union(lines)),key=lambda p:-p.area):
                if not _acceptable(poly):continue
                contributors=[e for e in sources if LineString([p[:2] for p in source_points(e)]).distance(poly.boundary)<=1.]
                if contributors:add(poly,contributors,'source_connected_closed_lines',kind_from_name(contributors[0]['layer']),contributors[0]['layer'],False)
        # Open, detailed symbols (e.g. exploded seat/back curves) need not form
        # a closed loop. Group only physically connected source strokes within
        # the same block/layer; retain the measured hull and literal ink as an
        # unclassified symbol, never manufacture a semantic furniture type.
        for _,sources in grouped.items():
            remaining=[e for e in sources if e['uid'] not in claimed]
            if len(remaining)<2 or len(remaining)>3000:continue
            strokes=[(e,LineString([p[:2] for p in source_points(e)])) for e in remaining]
            from shapely import STRtree
            stroke_tree=STRtree([line for _,line in strokes])
            connected=unary_union([line.buffer(15.,quad_segs=2) for _,line in strokes])
            for cluster in polygons(connected):
                near=cluster.buffer(.1)
                rows=[strokes[n][0] for n in stroke_tree.query(near) if near.covers(strokes[n][1])]
                if len(rows)<6:continue
                hull=MultiPoint([p[:2] for e in rows for p in source_points(e)]).convex_hull
                if _acceptable(hull):add(hull,rows,'source_open_symbol_strokes','unknown',rows[0]['layer'])
        # Keep backrests, taps and other interior strokes even when a closed
        # outline claimed the symbol first. An exploded seat's one back line
        # previously disappeared from its evidence and could not be classified.
        from shapely import STRtree
        remaining=[e for e in geometry if e['uid'] not in claimed and eligible(e)]
        strokes=[LineString([p[:2] for p in source_points(e)]) for e in remaining]
        tree=STRtree(strokes)
        for item in accepted:
            source_poly=Polygon(item['source_footprint_mm']).buffer(2)
            for index in tree.query(source_poly):
                e=remaining[index]
                if e['uid'] in claimed or not source_poly.covers(strokes[index]):continue
                claimed.add(e['uid']);item['source_entity_ids']=sorted(set(item['source_entity_ids'])|{e['entity_id']})
                item['source_entity_paths']=sorted(set(item['source_entity_paths'])|{e['uid']})
                item['symbol_lines_mm'].append([[p[0]+tx,p[1]+ty] for p in source_points(e)])
        for item in accepted:
            p=polygon_of(item)
            spaces=[s for s,outline in floor_spaces if outline.intersection(p).area/p.area>.9]
            if len(spaces)==1:item.update(space_id=spaces[0]['space_id'],space_name=spaces[0]['name'])
            else:item['warnings'].append('FURNITURE_SPACE_UNASSOCIATED')
        result['items'].extend(accepted)
    for e in entities:
        if eligible(e) and e['type'] in ('ELLIPSE','SPLINE') and not any(e['entity_id'] in item['source_entity_ids'] for item in result['items']):
            result['unsupported'].append(dict(source_entity_id=e['entity_id'],reason='Source curve is open or outside modeled scope; no complete furniture footprint established.'))
    from .symbol_library import apply_library
    apply_library(result)
    from .furniture_refinement import apply_reading_layout,apply_shelf_arrays
    apply_reading_layout(result)
    apply_shelf_arrays(result)
    from .furniture_assemblies import apply_seating_layout
    from .plan_symbols import apply_plan_symbols
    from .sanitary import refine_sanitary
    apply_seating_layout(result)
    apply_plan_symbols(result)
    refine_sanitary(result)
    from .furniture_details import complete_seat_details
    complete_seat_details(result,[e for e in geometry if eligible(e)])
    refresh_furniture(result)
    return result


def reconcile_building_candidates(components,furniture):
    """A source symbol already modeled as furniture is not a missing building.

    Match full insert paths, source file, floor and measured footprint. Never
    discard classified building members or an unresolved native opening.
    """
    by_path=defaultdict(list)
    for item in furniture.get('items',[]):
        if item.get('geometry_status')!='resolved':continue
        for path in item.get('source_entity_paths',[]):
            by_path[(item['source_file'],item['storey_id'],path)].append(item)
    retained=[];superseded=[]
    for c in components:
        paths=c.get('source_entity_paths') or [c.get('candidate_uid')]
        matches={}
        if c['category']=='unknown' and not c.get('is_untyped_opening') and c.get('modeling_basis')!='source_custom_object' and paths and all(paths):
            rows=[by_path.get((c['source_file'],c['storey_id'],path),[]) for path in paths]
            if all(rows):
                p=polygon_of(c)
                if p.is_valid and p.area>0:
                    for group in rows:
                        for item in group:
                            if polygon_of(item).buffer(.5).covers(p):matches[item['component_id']]=item
        if matches:
            superseded.append(dict(component=c,furniture_component_ids=sorted(matches),reason='same_source_path_and_footprint_already_modeled_as_furniture'))
        else:retained.append(c)
    return retained,superseded


def refresh_furniture(result):
    counts=Counter()
    for item in result['items']:
        kind=item['furniture_kind'];counts[kind]+=1
        item['height_mm']=HEIGHTS[kind]
        item['label']=f'{NAMES[kind]} {counts[kind]:03}'
        item['geometry_parts']=template_parts(item)
        actual_height=max((p['z_mm']+p['height_mm']-item['z_mm'] for p in item['geometry_parts']),default=item['height_mm'])
        if abs(actual_height-item['height_mm'])>.01:
            item['height_mm']=actual_height
            item['modeling_assumptions'].append(dict(parameter='overall_template_height',height_mm=actual_height,verified=False,
                note='Overall height includes source-supported tank/back parts; vertical sizes are assumed.'))
    result['summary']=dict(count=len(result['items']),types=dict(counts),unclassified_count=counts['unknown'],
        associated_space_count=sum(bool(i['space_id']) for i in result['items']),unsupported_count=len(result['unsupported']),
        rejected_count=len(result['rejected']),vertical_dimensions_verified=False,
        candidate_budget_reached=bool(result.get('candidate_budget')),
        candidate_budget_rejected_attempts=result.get('candidate_budget',{}).get('rejected_attempts',0),
        type_basis_counts=dict(Counter(i['type_basis'] for i in result['items'])))


def template_parts(item):
    """Display solids use the measured symbol envelope, assumed vertical sizes."""
    kind=item['furniture_kind'];frame=item.get('seat_template_frame') or item['template_frame'];L,W=frame['length_mm'],frame['width_mm'];angle=math.radians(frame['rotation_deg'])
    ux,uy=math.cos(angle),math.sin(angle);nx,ny=-uy,ux;base=item['z_mm'];H=item['height_mm'];parts=[]
    def rect(x,y,l,w,z,h):
        if min(l,w,h)<=0:return
        pts=[[frame['x_mm']+ux*a+nx*b,frame['y_mm']+uy*a+ny*b] for a,b in [(x,y),(x+l,y),(x+l,y+w),(x,y+w)]]
        parts.append(dict(footprint_mm=pts,z_mm=base+z,height_mm=h))
    if kind in ('table','chair','sofa'):
        seat=H if kind=='table' else min(450.,H*.55)
        thickness=min(60.,seat*.15)
        parts.append(dict(footprint_mm=item.get('seat_surface_footprint_mm') or item['footprint_mm'],z_mm=base+seat-thickness,height_mm=thickness))
        leg=min(60.,L*.12,W*.12)
        for x in (leg,L-2*leg):
            for y in (leg,W-2*leg):
                # A curved tabletop's corner may be outside its source outline.
                cx=frame['x_mm']+ux*(x+leg/2)+nx*(y+leg/2);cy=frame['y_mm']+uy*(x+leg/2)+ny*(y+leg/2)
                if polygon_of(item).covers(Point(cx,cy)):rect(x,y,leg,leg,0,seat-thickness)
        if len(parts)==1:rect(L/2-leg,W/2-leg,2*leg,2*leg,0,seat-thickness)
        if kind in ('chair','sofa'):rect(0,W-min(W*.15,80),L,min(W*.15,80),seat,H-seat)
    else:parts.append(dict(footprint_mm=item['footprint_mm'],z_mm=base,height_mm=H))
    from .furniture_shapes import refine_parts
    parts=refine_parts(item,parts)
    item['modeling_assumptions']=[dict(parameter='furniture_3d_template',type=kind,height_mm=H,
        verified=False,note='Height, tabletop/seat thickness, legs and back are demonstration parameters; orientation/detail are approximate, not recovered 3D CAD.')]
    return parts


PROMPT=(Path(__file__).resolve().parents[2]/'prompts/furniture-v3.txt').read_text(encoding='utf-8')


def furniture_groups(result,review_weak=False):
    from .symbol_library import fingerprint
    grouped=defaultdict(list)
    for c in result['items']:
        dims=sorted([c['length_mm'],c['width_mm']]);context=(c.get('space_name'),fingerprint(c)) if c['furniture_kind']=='unknown' or (review_weak and c.get('type_basis')!='source_name') else None
        key=(c['source_name'],c['footprint_basis'],c['furniture_kind'],tuple(round(v/10)*10 for v in dims),context)
        grouped[key].append(c)
    return grouped


def review_furniture(result,out,allow_cloud=False,settings=None):
    from jsonschema import validate
    from .llm import request_json
    settings=dict(settings or {});deep=bool(settings.get('deep_recognition'))
    prompt=(Path(__file__).resolve().parents[2]/'prompts/furniture-v4.txt').read_text(encoding='utf-8') if deep else PROMPT
    out=Path(out);grouped=furniture_groups(result,review_weak=deep);groups=[];bindings={}
    for index,(key,items) in enumerate(grouped.items()):
        gid=f'F{index+1:03}';bindings[gid]=items
        groups.append(dict(group_id=gid,source_name=key[0],footprint_basis=key[1],source_type=key[2],size_mm=key[3],
            source_type_locked=all(c.get('type_basis')=='source_name' for c in items),
            type_basis=list(dict.fromkeys(c.get('type_basis') for c in items)),count=len(items),evidence_entity_ids=sorted({h for c in items for h in c['source_entity_ids']}),
            example_outlines_local_mm=[[[round(p[0]-c['x_mm'],1),round(p[1]-c['y_mm'],1)] for p in c['footprint_mm']] for c in items[:1]]))
        if key[2]=='unknown' or deep:
            c=items[0]
            groups[-1]['source_internal_strokes_local_mm']=[[[round(p[0]-c['x_mm'],1),round(p[1]-c['y_mm'],1)] for p in line[::max(1,math.ceil(len(line)/80))]] for line in c['symbol_lines_mm'][:30]]
    group_by_item={c['component_id']:gid for gid,items in bindings.items() for c in items}
    centers={c['component_id']:polygon_of(c).centroid.coords[0] for c in result['items']}
    for group in groups:
        items=bindings[group['group_id']]
        group['source_room_names']=list(dict.fromkeys(c['space_name'] for c in items if c['space_name']))
        group['nearby_arrangement_examples']=[]
        for item in items[:2]:
            cx,cy=centers[item['component_id']];radius=max(item['length_mm'],item['width_mm'])/2+1300
            neighbors=[c for c in result['items'] if c['storey_id']==item['storey_id'] and c['component_id']!=item['component_id']
                and math.dist((cx,cy),centers[c['component_id']])<=radius]
            group['nearby_arrangement_examples'].append(dict(radius_mm=round(radius),nearby_group_counts=dict(Counter(group_by_item[c['component_id']] for c in neighbors)),known_type_counts=dict(Counter(c['furniture_kind'] for c in neighbors if c['furniture_kind']!='unknown'))))
    log=dict(stage='furniture_semantics',status='not_run',model=model_config().model,calls=[],geometry_from_llm=False,
             prompt_version='furniture-v4' if deep else 'furniture-v3',prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),group_count=len(groups),
             inferred_type_min_confidence=POLICY['inferred_type_min_confidence'],confidence_is_calibrated=False)
    (out/'furniture-prompt.txt').write_text(prompt,encoding='utf-8')
    render_groups(result,bindings,out/'furniture-symbols.png')
    dump_json(out/'furniture-context.json',dict(groups=groups))
    if settings.get('furniture_unknown_only') and not deep:
        groups=[g for g in groups if g['source_type']=='unknown']
    if deep:groups=[g for g in groups if not g['source_type_locked']]
    if deep:groups.sort(key=lambda g:g['source_type']!='unknown')
    log['review_group_count']=len(groups);log['retained_known_group_count']=log['group_count']-len(groups)
    if not allow_cloud:log['reason']='Cloud transmission not enabled.'
    elif not groups:log['reason']='No source furniture candidates.'
    elif not model_config().api_key or not model_config().model:log['reason']='Model credentials missing.'
    else:
        schema={'type':'object','additionalProperties':False,'required':['groups'],'properties':{'groups':{'type':'array','items':{
            'type':'object','additionalProperties':False,'required':['group_id','kind','confidence','evidence_entity_ids','reason'],'properties':{
            'group_id':{'type':'string'},'kind':{'enum':list(NAMES)},'confidence':{'type':'number','minimum':0,'maximum':1},
            'evidence_entity_ids':{'type':'array','items':{'type':'string'},'minItems':1},'reason':{'type':'string'}}}}}}
        def accept(payload):
            validate(payload,schema)
            if len(payload['groups'])!=len(batch) or {r['group_id'] for r in payload['groups']}!={g['group_id'] for g in batch}:raise ValueError('Omitted, duplicate or invented furniture group')
            for row in payload['groups']:
                items=bindings[row['group_id']];known={h for c in items for h in c['source_entity_ids']}
                if not math.isfinite(row['confidence']):raise ValueError('Furniture confidence must be finite')
                if not set(row['evidence_entity_ids'])<=known:raise ValueError('Furniture evidence must belong to its source group')
                if items[0]['furniture_kind']!='unknown' and (not deep or all(c.get('type_basis')=='source_name' for c in items)) and row['kind'] not in ('unknown',items[0]['furniture_kind']):raise ValueError('Source or library furniture type cannot be contradicted')
        size=max(1,min(60,int(settings.get('furniture_groups_per_request',60))))
        completed=0;log['adoption_rejections']=[];log['adopted_type_changes']=[]
        for start in range(0,len(groups),size):
            if time.monotonic()>=settings.get('_deadline',float('inf')):break
            batch=groups[start:start+size]
            image=None if settings.get('furniture_text_only') and not deep else out/'furniture-symbols.png'
            if deep:
                image=out/f'furniture-batch-{start//size+1:03}.png'
                render_groups(result,{g['group_id']:bindings[g['group_id']] for g in batch},image,readable=True)
            images=[image] if image else None
            drawing=settings.get('_drawing')
            if deep and drawing:
                from .visual_evidence import source_gallery
                examples=[]
                for g in batch[:2]:
                    c=bindings[g['group_id']][0]
                    examples.append((g['group_id'],dict(uid=c['source_entity_paths'][0],points_mm=c.get('source_footprint_mm',c['footprint_mm']))))
                context_image=source_gallery(drawing,examples,out/f'furniture-context-{start//size+1:03}.png')
                if context_image:images.append(context_image)
            calls=request_json(prompt,dict(output_schema=schema,groups=batch),images if deep else image,settings,accept,'furniture_semantics')
            for call in calls:call['furniture_batch']=start//size
            log['calls'].extend(calls)
            if not calls or calls[-1]['status']!='success':continue
            # Verify again before mutation, even when a custom adapter supplies
            # the result. Each batch is atomic; earlier successes survive outages.
            accept(calls[-1]['response']);completed+=len(batch)
            from .symbol_library import detailed
            for row in calls[-1]['response']['groups']:
                for c in bindings[row['group_id']]:
                    # The proposal score belongs to its proposed kind. It must
                    # not overwrite the score of a different retained type.
                    c['semantic_review']=row
                    locked=c.get('type_basis')=='source_name'
                    changing=c['furniture_kind']!='unknown' and c['furniture_kind']!=row['kind']
                    threshold=(.9 if changing else .8) if deep else POLICY['inferred_type_min_confidence']
                    if (c['furniture_kind']!='unknown' and (not deep or locked)) or row['kind']=='unknown' or row['confidence']<threshold:continue
                    if deep and row['kind']==c['furniture_kind']:continue
                    if settings.get('furniture_require_detail') and not detailed(c):
                        log['adoption_rejections'].append(dict(component_id=c['component_id'],reason='PLAIN_OUTLINE_WITHOUT_DISTINCTIVE_SOURCE_DETAIL',proposed_kind=row['kind']));continue
                    if deep and not inferred_kind_size_ok(row['kind'],c['length_mm'],c['width_mm']):
                        log['adoption_rejections'].append(dict(component_id=c['component_id'],reason='SOURCE_SIZE_INCOMPATIBLE_WITH_TYPE',proposed_kind=row['kind'],measured_size_mm=[c['length_mm'],c['width_mm']]));continue
                    log['adopted_type_changes'].append(dict(component_id=c['component_id'],before=c['furniture_kind'],after=row['kind'],evidence_entity_ids=row['evidence_entity_ids'],reason=row['reason']))
                    c.update(furniture_kind=row['kind'],type_basis='llm_source_symbol_inference_not_calibrated',
                             semantic_confidence=row['confidence'],confidence_basis='llm_self_report_not_calibrated')
                    c['warnings']=[w for w in c['warnings'] if w!='FURNITURE_TYPE_UNCERTAIN']+['FURNITURE_TYPE_INFERRED_REQUIRES_REVIEW']
        log['completed_group_count']=completed
        log['status']='success' if completed==len(groups) else 'failed_or_partial'
    refresh_furniture(result)
    dump_json(out/'furniture_log.json',log)
    return log


def render_groups(result,bindings,path,readable=False):
    from PIL import Image,ImageDraw
    from .preview import font
    groups=list(bindings.items());columns=5;rows=max(1,math.ceil(len(groups)/columns));image=Image.new('RGB',(1100,rows*190),'white');pen=ImageDraw.Draw(image)
    for idx,(gid,items) in enumerate(groups):
        c=items[0];poly=polygon_of(c);xmin,ymin,xmax,ymax=poly.bounds;scale=min(180/max(xmax-xmin,1),120/max(ymax-ymin,1));ox=idx%columns*220;oy=idx//columns*190
        points=[(ox+15+(x-xmin)*scale,oy+35+(ymax-y)*scale) for x,y in c['footprint_mm']]
        pen.polygon(points,fill='#eef3f3',outline='#275b56',width=2)
        for line in c['symbol_lines_mm']:
            pen.line([(ox+15+(x-xmin)*scale,oy+35+(ymax-y)*scale) for x,y in line],fill='#324c5d',width=1)
        pen.text((ox+10,oy+5),f'{gid} / {len(items)} symbols',font=font(13),fill='#233c40')
        pen.text((ox+10,oy+158),c['source_name'][:24],font=font(12),fill='#233c40')
        pen.text((ox+10,oy+174),f'{c["length_mm"]:.0f} x {c["width_mm"]:.0f} mm',font=font(11),fill='#667777')
    if readable:image=image.resize((image.width*2,image.height*2))
    image.save(path)

"""Source outlines plus explicitly labelled completion of basic building elements.

Classroom-only inference never counts as measured structure or an accuracy truth.
Source stair/roof/railing geometry is kept separately from assumed vertical sizes.
"""
from collections import Counter
from copy import deepcopy
import hashlib,math,re
import numpy as np
from shapely.affinity import translate
from shapely import set_precision
from shapely.geometry import LineString,Point,Polygon
from shapely.ops import unary_union,polygonize
from .interior import polygons,polygon_of
from .recognition import rectangle

ROOF=re.compile(r'ROOF|屋面|屋顶',re.I)
RAIL=re.compile(r'RAIL|HANDRAIL|栏杆|扶手',re.I)
STAIR=re.compile(r'STAIR|楼梯',re.I)
SLAB=re.compile(r'SLAB|楼板|楼面板',re.I)
BEAM=re.compile(r'BEAM|梁',re.I)
CURTAIN=re.compile(r'CURTAIN|幕墙',re.I)
NEGATIVE=re.compile(r'ANNO|TTLB|DIM|图框|标注|图例|文字',re.I)
NAMES={'roof':'屋顶','slab':'楼板','beam':'梁','stair':'楼梯','railing':'栏杆','curtain_wall':'幕墙','wall':'屋面墙'}
POLICY=dict(version='building-completion-v1',verified=False,plate_thickness_mm=150.,beam_width_mm=250.,beam_depth_mm=500.,
    railing_height_mm=1100.,railing_post_spacing_mm=1200.,stair_riser_target_mm=150.,stair_tread_mm=300.,
    inferred_structure='approximate classroom completion, never a recovered structural design')


def points(e):
    if e.get('status')=='parse_error':return []
    return e.get('curve_points_mm') or e.get('points_mm',[])


def source_polygon(e):
    pts=points(e)
    if len(pts)<3 or not (e.get('closed') or e['type'] in ('3DFACE','SOLID','TRACE') or math.dist(pts[0][:2],pts[-1][:2])<1):return None
    poly=Polygon([p[:2] for p in pts],e.get('footprint_holes_mm',[]))
    return poly if poly.is_valid and poly.area>2500 else None


def make_component(poly,category,level,sources,case_id,basis,z,height,assumptions=()):
    cleaned=set_precision(poly.simplify(.1,preserve_topology=True),.01)
    if cleaned.geom_type=='Polygon' and not cleaned.is_empty:poly=cleaned
    x,y,ex,ey=poly.bounds
    paths=sorted({e['uid'] for e in sources});ids=sorted({e['entity_id'] for e in sources})
    ident=hashlib.sha256((category+'|'+level['label']+'|'+basis+'|'+','.join(paths)+'|'+poly.wkt).encode()).hexdigest()[:14]
    c=dict(component_id=f'{case_id}:extended-{ident}',candidate_uid=f'extended-{ident}',case_id=case_id,
        label=f'{NAMES.get(category,category)} {ident[:5]}',category=category,storey_id=level['label'],storey_elevation_mm=level['elevation_mm'],
        source_file=sources[0]['source_file'],source_entity_ids=ids,source_entity_paths=paths,
        layer=';'.join(sorted({e['layer'] for e in sources})),geometry_status='resolved',host_id=None,
        footprint_kind='polygon',footprint_mm=[list(p) for p in poly.exterior.coords[:-1]],
        footprint_holes_mm=[[list(p) for p in ring.coords[:-1]] for ring in poly.interiors],
        x_mm=x,y_mm=y,z_mm=float(z),length_mm=ex-x,width_mm=ey-y,height_mm=float(height),rotation_deg=0.,
        semantic_confidence=None,confidence_basis='source_or_explicit_completion_requires_review',modeling_basis=basis,
        modeling_assumptions=list(assumptions),warnings=['EXTENDED_GEOMETRY_REQUIRES_REVIEW'],dimension_evidence=[],
        extended_metadata=dict(policy_version=POLICY['version'],verified=False,basis=basis,profile_simplification_tolerance_mm=.1,coordinate_precision_mm=.01))
    for field in ('x_mm','y_mm','length_mm','width_mm','rotation_deg'):
        c['dimension_evidence'].append(dict(field=field,value=c[field],source_type='DERIVED',source_file=c['source_file'],entity_ids=ids,calculation=basis+'; plan footprint from archived source entities and stated alignment.'))
    for field in ('z_mm','height_mm'):
        c['dimension_evidence'].append(dict(field=field,value=c[field],source_type='DEMO_PARAMETER',source_file=c['source_file'],entity_ids=[],calculation='Explicit classroom vertical assumption unless separately evidenced in extended metadata.'))
    return c


def _box(poly,z,height):return dict(footprint_mm=[list(p) for p in poly.exterior.coords[:-1]],z_mm=float(z),height_mm=float(height))


def _bar(a,b,width=40.):
    a,b=np.array(a,dtype=float),np.array(b,dtype=float);u=b-a
    if np.linalg.norm(u)<1e-5:return None
    u/=np.linalg.norm(u);n=np.array([-u[1],u[0],0.])
    if np.linalg.norm(n)<1e-5:n=np.array([1.,0.,0.])
    n/=np.linalg.norm(n);v=np.cross(u,n)
    vertices=[(end+n*i*width/2+v*j*width/2).tolist() for end in (a,b) for i,j in [(-1,-1),(1,-1),(1,1),(-1,1)]]
    return dict(vertices_mm=vertices,faces=[[0,3,2,1],[4,5,6,7],[0,1,5,4],[1,2,6,5],[2,3,7,6],[3,0,4,7]])


def make_railing(path,level,sources,case_id,basis,height=1100.):
    cleaned=[list(path[0])]
    for p in path[1:]:
        if math.dist(cleaned[-1],p)>.1:cleaned.append(list(p))
    if len(cleaned)<2:return None
    line=LineString([p[:2] for p in cleaned]);poly=line.buffer(30,cap_style='flat',join_style='mitre')
    if poly.geom_type!='Polygon' or poly.area<=0:return None
    base=min(p[2] for p in cleaned)
    c=make_component(poly,'railing',level,sources,case_id,basis,base,max(p[2] for p in cleaned)-base+height,
        [dict(parameter='railing_height_mm',value=height,verified=False),dict(parameter='post_and_bar_width_mm',value=40.,verified=False)])
    meshes=[]
    for a,b in zip(cleaned,cleaned[1:]):
        for offset in (height,height*.5):
            bar=_bar([*a[:2],a[2]+offset],[*b[:2],b[2]+offset])
            if bar:meshes.append(bar)
        length=math.dist(a,b);n=max(1,math.ceil(length/POLICY['railing_post_spacing_mm']))
        for i in range(n):
            p=[a[j]+(b[j]-a[j])*i/n for j in range(3)];bar=_bar(p,[*p[:2],p[2]+height])
            if bar:meshes.append(bar)
    p=cleaned[-1];meshes.append(_bar(p,[*p[:2],p[2]+height]))
    c['geometry_mesh_parts']=meshes;c['extended_metadata']['source_path_mm']=cleaned
    return c


def _levels(drawing,components,metadata):
    regions={r['region_id']:r for r in [*metadata.get('available_regions',[]),*metadata.get('ignored_regions',[])] if r.get('boundary_mm')}
    levels=[dict(l) for l in metadata.get('storeys',[])]
    if not levels:
        names=list(dict.fromkeys(c['storey_id'] for c in components)) or list(dict.fromkeys(e.get('storey_id','UNASSIGNED') for e in drawing['entities']))
        levels=[dict(label=sid,elevation_mm=next((c.get('storey_elevation_mm',0.) for c in components if c['storey_id']==sid),0.),alignment={'translation_mm':[0.,0.]},region_id=metadata.get('selected_region',{}).get('region_id')) for sid in names]
    for level in levels:
        region=regions.get(level.get('region_id'));level['scope']=Polygon(region['boundary_mm']) if region else None
    return levels,regions


def _in_level(e,level):
    pts=points(e)
    if not pts:return False
    if e.get('storey_id') and e['storey_id']!=level['label']:return False
    return level.get('scope') is None or level['scope'].buffer(1).covers(Point(pts[0][:2]))


def cut_slab_stair_voids(components):
    """Cut floors crossed by a stair; leave its ground bearing surface intact.

    Source slab outlines remain archived, and the opening is an explicit layout
    assumption. Splits retain every nonempty floor fragment as an IFC solid.
    """
    stairs=[c for c in components if c['category']=='stair' and c['geometry_status']=='resolved']
    result=[];changes=[]
    for c in components:
        if c['category']!='slab' or c['geometry_status']!='resolved':result.append(c);continue
        top=c['z_mm']+c['height_mm'];p=polygon_of(c)
        crossing=[s for s in stairs if s['z_mm']+1<top<=s['z_mm']+s['height_mm']+1 and p.intersection(polygon_of(s)).area>1]
        if not crossing:result.append(c);continue
        parts=[part for part in polygons(p.difference(unary_union([polygon_of(s) for s in crossing]))) if part.area>=2500]
        if not parts:
            result.append(c);changes.append(dict(component_id=c['component_id'],status='requires_review',reason='STAIR_VOID_COVERS_ENTIRE_SOURCE_SLAB'));continue
        ids=[]
        for i,part in enumerate(parts):
            part=set_precision(part.simplify(.1,preserve_topology=True),.01)
            child=deepcopy(c);x,y,ex,ey=part.bounds
            child.update(component_id=c['component_id']+(f'-stairvoid{i}' if i else ''),footprint_kind='polygon',rotation_deg=0.,
                x_mm=x,y_mm=y,length_mm=ex-x,width_mm=ey-y,
                footprint_mm=[list(p) for p in part.exterior.coords[:-1]],footprint_holes_mm=[[list(p) for p in ring.coords[:-1]] for ring in part.interiors])
            child.pop('ifc_guid',None)
            child['modeling_basis']=c.get('modeling_basis','source_slab_with_assumed_stair_opening')
            child['modeling_assumptions']=[*c.get('modeling_assumptions',[]),dict(parameter='slab_stair_void',value=[s['component_id'] for s in crossing],verified=False)]
            child['extended_metadata']={**c.get('extended_metadata',{}),'verified':False,'source_slab_footprint_mm':c['footprint_mm'],'stair_void_component_ids':[s['component_id'] for s in crossing]}
            child['dimension_evidence']=[{**e,'value':child[e['field']]} for e in c.get('dimension_evidence',[])]
            result.append(child);ids.append(child['component_id'])
        changes.append(dict(component_id=c['component_id'],status='cut',output_component_ids=ids,stair_ids=[s['component_id'] for s in crossing]))
    return result,changes


def detect_extended_components(components,drawing,interior,metadata,case_id,options=None):
    metadata=metadata or {};options=options or {};parameters={**POLICY,**options.get('building_completion',{})}
    levels,regions=_levels(drawing,components,metadata);result=[];rejected=[];alignments=[]
    entities=[e for e in drawing['entities'] if not NEGATIVE.search(e.get('layer','')) or
        (e.get('native_stair') and not re.search(r'ANNO|TTLB|图框|标注|图例|文字',e.get('layer',''),re.I))]
    default_floor_height=float(metadata.get('parameters',{}).get('storey_height_mm',3000.))
    annotation_parameters=metadata.get('annotation_parameters',{})
    completion_spans={}
    def height_of(level):
        height=float(level.get('height_mm',default_floor_height))
        # An independent plan has no inter-storey spacing to honour. When its
        # dominant native wall span is available, do not cap a 4.2m source wall
        # with a roof/beam placed at the unrelated 3m display default. Explicit
        # heights, annotated levels and multi-storey arrangements take priority.
        if native_mode and (len(levels)==1 or metadata.get('all_independent_plans')) and 'storey_height_mm' not in options and not (
                level.get('height_evidence') or level.get('height_verified') or level.get('height_inferred')):
            source=[c for c in components if c['storey_id']==level['label'] and c['category']=='wall'
                and c.get('modeling_basis')=='source_custom_object' and c['geometry_status']=='resolved'
                and abs(c['z_mm']-level['elevation_mm'])<=100 and 2200<=c['height_mm']<=20000]
            counts=Counter(round(c['height_mm'],1) for c in source)
            if counts:
                span,count=counts.most_common(1)[0]
                if count>=max(2,math.ceil(len(source)*.6)):
                    height=span
                    completion_spans[level['label']]=dict(height_mm=height,default_height_mm=level.get('height_mm',default_floor_height),
                        source_component_ids=[c['component_id'] for c in source if abs(c['height_mm']-span)<.1],
                        basis='dominant_source_wall_span_for_independent_plan_completion',verified=False)
        return height
    def parameters_of(level):
        rows=annotation_parameters.get(level['label'],{})
        return {**parameters,**{k:r['value_mm'] for k,r in rows.items() if k in parameters}}
    native_mode=metadata.get('profile')=='source_architectural'
    by_id={e['entity_id']:e for e in entities}
    def source_for(items):
        ids={h for c in items for h in c['source_entity_ids']}
        return [by_id[h] for h in sorted(ids) if h in by_id]
    def append_unique(c):
        if c is None:return False
        p=polygon_of(c)
        if c['category']=='roof' and not c.get('mesh_vertices_mm') and not c.get('geometry_mesh_parts') and not c.get('extended_metadata',{}).get('voids_processed'):
            stairs=[s for s in result if s['category']=='stair' and abs(s['z_mm']+s['height_mm']-c['z_mm']-c['height_mm'])<1 and polygon_of(s).intersection(p).area>1]
            if stairs:
                parts=polygons(p.difference(unary_union([polygon_of(s) for s in stairs])))
                added=False
                for index,part in enumerate(parts):
                    part=set_precision(part.simplify(.1,preserve_topology=True),.01)
                    if part.area<2500:continue
                    if part.geom_type!='Polygon':continue
                    x,y,ex,ey=part.bounds
                    child={**c,'component_id':c['component_id']+f'-void{index}','candidate_uid':c['candidate_uid']+f'-void{index}',
                        'x_mm':x,'y_mm':y,'length_mm':ex-x,'width_mm':ey-y,
                        'footprint_mm':[list(p) for p in part.exterior.coords[:-1]],
                        'footprint_holes_mm':[[list(p) for p in ring.coords[:-1]] for ring in part.interiors],
                        'extended_metadata':{**c['extended_metadata'],'stair_void_component_ids':[s['component_id'] for s in stairs]}}
                    child['extended_metadata']['voids_processed']=True
                    child['dimension_evidence']=[{**e,'value':child[e['field']]} for e in c['dimension_evidence']]
                    child['modeling_assumptions']=[*c['modeling_assumptions'],dict(parameter='roof_stair_void',value='source stair envelope extended through flat roof; requires review',verified=False)]
                    added=append_unique(child) or added
                return added
        for old in [*components,*result]:
            if old['category']!=c['category'] or abs(old.get('z_mm',0)-c['z_mm'])>1:continue
            q=polygon_of(old)
            if p.intersection(q).area/max(p.area,q.area)>.97:return False
        result.append(c);return True
    # Source stair objects, then explicit closed stair outlines. No arbitrary
    # rectangle in a furniture layer can become a stair.
    for level in levels:
        floor_height=height_of(level);local_parameters=parameters_of(level)
        annotation_rows=annotation_parameters.get(level['label'],{})
        tx,ty=level['alignment']['translation_mm'];base=level['elevation_mm']
        local=[e for e in entities if _in_level(e,level)]
        barriers=unary_union([polygon_of(c) for c in components if c['storey_id']==level['label'] and c['category'] in ('wall','column') and c['geometry_status']=='resolved'])
        domain=barriers.convex_hull.buffer(500) if not barriers.is_empty else None
        for e in local:
            native=e.get('native_stair');poly=source_polygon(e)
            if native:
                angle=math.radians(native['rotation_deg']);origin=np.array(native['insert_mm'][:2])+[tx,ty]
                width=native['flight_width_mm'];landing=native['landing_mm'];tread=native['tread_mm'];target=native['riser_mm']
                count=int(annotation_rows['stair_riser_count']['value_mm'])//2 if 'stair_riser_count' in annotation_rows else max(3,min(30,round(floor_height/2/target)))
                length=count*tread+landing;total_width=2*width+100.
                u=np.array([math.cos(angle),math.sin(angle)]);v=np.array([-u[1],u[0]])
                candidates=[]
                previous=[s for s in result if s['category']=='stair' and abs(s['z_mm']+s['height_mm']-base)<1 and polygon_of(s).centroid.distance(Point(origin))<6000]
                for a in (0.,-.5,-1.):
                    for b in (0.,-.5,-1.):
                        start=origin+a*length*u+b*total_width*v
                        p=Polygon([start,start+u*length,start+u*length+v*total_width,start+v*total_width])
                        penalty=p.intersection(barriers).area/p.area if not barriers.is_empty else 0.
                        if domain is not None:penalty+=(p.area-p.intersection(domain).area)/p.area
                        stack_error=min((1-p.intersection(polygon_of(s)).area/p.union(polygon_of(s)).area for s in previous),default=0.)
                        candidates.append((penalty,stack_error,abs(a)+abs(b),start,p))
                candidates.sort(key=lambda x:(round(x[0],5),round(x[1],5),x[2]));penalty,_,_,start,poly=candidates[0]
                if penalty>.25:
                    rejected.append(dict(source_entity_id=e['entity_id'],reason='SOURCE_STAIR_ENVELOPE_CONFLICTS_WITH_BUILDING',overlap_ratio=penalty));continue
                basis='source_stair_parameters_with_assumed_flight_layout'
            elif STAIR.search(e['layer']) and poly is not None and 2e6<=poly.area<=200e6:
                poly=translate(poly,tx,ty);frame=rectangle([[x,y,0.] for x,y in poly.minimum_rotated_rectangle.exterior.coords[:-1]])
                if frame['width_mm']>frame['length_mm']:
                    ring=frame['footprint_mm'][1:]+frame['footprint_mm'][:1];frame=rectangle([[x,y,0.] for x,y in ring])
                length=frame['length_mm'];total_width=frame['width_mm'];width=(total_width-100)/2;landing=min(width,length*.3)
                if width<500 or length<2000:continue
                target=annotation_rows.get('stair_riser_mm',{}).get('value_mm',150.)
                count=int(annotation_rows['stair_riser_count']['value_mm'])//2 if 'stair_riser_count' in annotation_rows else max(3,min(30,round(floor_height/2/target)))
                tread=(length-landing)/count
                if not 150<=tread<=500:continue
                angle=math.radians(frame['rotation_deg']);u=np.array([math.cos(angle),math.sin(angle)]);v=np.array([-u[1],u[0]]);start=np.array([frame['x_mm'],frame['y_mm']]);basis='source_stair_outline_with_assumed_steps'
            else:continue
            c=make_component(poly,'stair',level,[e],case_id,basis,base,floor_height,[dict(parameter='flight_layout_and_anchor',value='two parallel flights fitted to source envelope; not a verified detailed stair design',verified=False),dict(parameter='storey_rise_mm',value=floor_height,verified=False)])
            parts=[];rise=floor_height/(2*count)
            def rect(a,b,l,w):return Polygon([start+u*a+v*b,start+u*(a+l)+v*b,start+u*(a+l)+v*(b+w),start+u*a+v*(b+w)])
            for i in range(count):
                # Separate treads with their source-derived plan widths; bodies
                # approximate a stepped soffit rather than a solid bounding box.
                parts.append(_box(rect(i*tread,0,tread,width),base+i*rise,rise))
                parts.append(_box(rect((count-i-1)*tread,width+100,tread,width),base+(count+i)*rise,rise))
            parts.append(_box(rect(count*tread,0,landing,total_width),base+floor_height/2-150,150))
            c['geometry_parts']=parts;c['extended_metadata'].update(riser_count=2*count,riser_height_mm=rise,tread_length_mm=tread,flight_width_mm=width,source_parameters=native or None)
            c['extended_metadata']['vertical_annotation_evidence']=dict(height=level.get('height_evidence',[]),parameters=annotation_rows)
            if level.get('height_verified'):
                refs=level.get('height_evidence',[])
                c['dimension_evidence']=[e for e in c['dimension_evidence'] if e['field']!='height_mm']+[dict(field='height_mm',value=floor_height,source_type='DERIVED',source_file=c['source_file'],entity_ids=sorted({h for r in refs for h in r['entity_ids']}),calculation='Stair total rise from unambiguous source floor annotations; step layout remains inferred.')]
            if not append_unique(c):continue
            # Rails follow the rising flight edges, with explicit template sizes.
            for n,(a,b,z1,z2) in enumerate([(0,0,base,base+floor_height/2),(count*tread,total_width,base+floor_height/2,base+floor_height)]):
                first=start+u*a+v*b;last=start+u*(count*tread-a)+v*b
                rail=make_railing([[*first,z1],[*last,z2]],level,[e],case_id,'assumed_stair_edge_guardrail',parameters['railing_height_mm'])
                append_unique(rail)
    # A roof sheet can align by an identical source roof footprint on the top
    # floor. Require one unique translation, never align by sheet-frame origin.
    if levels:
        top=max(levels,key=lambda l:l['elevation_mm']);refs=[e for e in entities if ROOF.search(e['layer']) and not RAIL.search(e['layer']) and _in_level(e,top) and source_polygon(e) is not None]
        for region in regions.values():
            if not re.search('屋顶|roof',region['label'],re.I):continue
            scope=Polygon(region['boundary_mm']);roof_sources=[e for e in entities if ROOF.search(e['layer']) and source_polygon(e) is not None and scope.covers(Point(points(e)[0][:2]))]
            shifts=[]
            for a in roof_sources:
                pa=source_polygon(a)
                for b in refs:
                    pb=source_polygon(b)
                    if abs(pa.area-pb.area)>max(10,pa.area*1e-5):continue
                    dx,dy=pb.centroid.x-pa.centroid.x,pb.centroid.y-pa.centroid.y
                    if translate(pa,dx,dy).symmetric_difference(pb).area>max(10,pa.area*1e-5):continue
                    candidate=(dx+top['alignment']['translation_mm'][0],dy+top['alignment']['translation_mm'][1])
                    if not any(math.dist(candidate,x['translation_mm'])<2 for x in shifts):shifts.append(dict(translation_mm=list(candidate),source_entity_pairs=[[a['entity_id'],b['entity_id']]]))
            if len(shifts)==1:
                alignment=shifts[0];alignment.update(method='unique matching source roof outline',verified=False)
                levels.append(dict(label=region['label'],elevation_mm=top['elevation_mm']+height_of(top),height_mm=height_of(top),region_id=region['region_id'],scope=scope,alignment=alignment,is_roof=True))
                alignments.append(dict(region_id=region['region_id'],**alignment))
    from .roof_surfaces import build_roof_surfaces
    roof_network=build_roof_surfaces(drawing,metadata,levels,case_id,parameters['plate_thickness_mm'])
    for c in roof_network['components']:append_unique(c)
    # Explicit source roof/slab/beam outlines, and source railing paths.
    for level in levels:
        floor_height=height_of(level);local_parameters=parameters_of(level)
        tx,ty=level['alignment']['translation_mm'];base=level['elevation_mm']
        for e in entities:
            if not _in_level(e,level):continue
            path=points(e);poly=source_polygon(e);layer=e['layer']
            if RAIL.search(layer) and len(path)>=2:
                shifted=[[p[0]+tx,p[1]+ty,base+(p[2] if len(p)>2 else 0)] for p in path]
                if e.get('closed') and math.dist(shifted[0],shifted[-1])>1:shifted.append(shifted[0])
                append_unique(make_railing(shifted,level,[e],case_id,'source_railing_path_with_assumed_section',parameters['railing_height_mm']));continue
            category='curtain_wall' if CURTAIN.search(layer) else ('roof' if ROOF.search(layer) else ('slab' if SLAB.search(layer) else ('beam' if BEAM.search(layer) else None)))
            if category=='roof' and e['uid'] in roof_network['consumed_paths']:continue
            if e.get('native_component') and category=='roof':
                if level.get('is_roof') and poly is not None and e['native_component']['category']=='wall':
                    append_unique(make_component(translate(poly,tx,ty),'wall',level,[e],case_id,'source_roof_plan_wall',base,e['native_component']['height_mm'],
                        [dict(parameter='roof_storey_elevation_mm',value=base,verified=False)]))
                continue
            if category=='curtain_wall' and poly is None and len(path)>=2:
                poly=LineString([p[:2] for p in path]).buffer(75,cap_style='flat')
            if not category or poly is None:continue
            if any(c['category']==category and c['storey_id']==level['label'] and e['entity_id'] in c['source_entity_ids'] for c in components):continue
            poly=translate(poly,tx,ty);thickness=floor_height if category=='curtain_wall' else local_parameters['beam_depth_mm'] if category=='beam' else local_parameters['plate_thickness_mm']
            support_plane=base if level.get('is_roof') else base+floor_height
            z=base if category=='curtain_wall' else base-thickness if category=='slab' else support_plane-thickness
            c=make_component(poly,category,level,[e],case_id,'source_named_outline_with_assumed_thickness',z,thickness,[dict(parameter='thickness_mm',value=thickness,verified=False),dict(parameter='vertical_position_mm',value=z,verified=False)])
            c['extended_metadata']['vertical_annotation_evidence']=annotation_parameters.get(level['label'],{})
            # A non-horizontal 3DFACE or closed polyline defines the actual top
            # plane; do not flatten its pitch into a horizontal slab.
            xyz=np.array(path,dtype=float)
            if category=='roof' and len(xyz)>=3 and np.ptp(xyz[:,2])>1:
                design=np.c_[xyz[:,0]-xyz[0,0],xyz[:,1]-xyz[0,1],np.ones(len(xyz))]
                coef,*_=np.linalg.lstsq(design,xyz[:,2],rcond=None)
                if np.max(np.abs(design@coef-xyz[:,2]))>1:
                    rejected.append(dict(source_entity_id=e['entity_id'],reason='NON_PLANAR_ROOF_FACE'));continue
                ring=list(poly.exterior.coords[:-1]);topz=[float(coef[0]*(x-tx-xyz[0,0])+coef[1]*(y-ty-xyz[0,1])+coef[2]+base) for x,y in ring]
                n=len(ring);c['z_mm']=min(topz)-thickness;c['height_mm']=max(topz)-c['z_mm']
                c['mesh_vertices_mm']=[[x,y,z-thickness] for (x,y),z in zip(ring,topz)]+[[x,y,z] for (x,y),z in zip(ring,topz)]
                c['mesh_faces']=[list(reversed(range(n))),list(range(n,2*n))]+[[i,(i+1)%n,(i+1)%n+n,i+n] for i in range(n)]
                c['predefined_type']='SHED_ROOF';c['extended_metadata']['source_plane_z_mm']=xyz[:,2].tolist()
            append_unique(c)
    # Complete floor surfaces from actual wall-enclosed cells, with explicit
    # stair/atrium voids. This is an inferred plate, not structural recognition.
    floor_plates=[]
    if native_mode and options.get('infer_floor_plates',True):
        for level in [l for l in levels if not l.get('is_roof')]:
            items=[c for c in components if c['storey_id']==level['label'] and c['category'] in ('wall','column') and c['geometry_status']=='resolved']
            if not items or any(c['category']=='slab' and c['storey_id']==level['label'] for c in [*components,*result]):continue
            material=unary_union([polygon_of(c) for c in items]);shells=[Polygon(p.exterior) for p in polygons(material) if Polygon(p.exterior).area>=4e6]
            if not shells:continue
            outline=unary_union(shells)
            holes=[polygon_of(c) for c in result if c['category']=='stair' and c['z_mm']+1<level['elevation_mm']<=c['z_mm']+c['height_mm']+1]
            for void in interior.get('excluded_regions',[]):
                if void.get('storey_id')==level['label'] and void.get('footprint_mm'):holes.append(polygon_of(void))
            if holes:outline=outline.difference(unary_union(holes))
            # Snapping can separate a numerically touching column island from
            # a floor shell. Split that result before building IFC profiles;
            # falling back to the unsnapped ring creates invalid solids.
            outline=set_precision(outline.simplify(.1,preserve_topology=True),.01)
            for poly in polygons(outline):
                if poly.area<4e6:continue
                sources=source_for(items);thickness=parameters_of(level)['plate_thickness_mm']
                c=make_component(poly,'slab',level,sources,case_id,'inferred_floor_plate_from_source_enclosure',level['elevation_mm']-thickness,thickness,
                    [dict(parameter='floor_plate_extent',value='filled source wall enclosures, minus identified stair/atrium voids',verified=False),dict(parameter='slab_thickness_mm',value=thickness,verified=False)])
                if append_unique(c):floor_plates.append(c)
        # If a roof sheet only shows partial wings, the highest inferred floor
        # provides a separately labelled approximate cap for uncovered areas.
        if floor_plates and options.get('infer_roof_cap',True):
            top_base=max(c['storey_elevation_mm'] for c in floor_plates)
            top_storeys={b['model_storey_ids'][-1] for b in metadata.get('buildings',[])}
            top=[c for c in floor_plates if (c['storey_id'] in top_storeys if top_storeys else
                 metadata.get('all_independent_plans') or c['storey_elevation_mm']==top_base)]
            for plate in top:
                level=next(l for l in levels if l['label']==plate['storey_id'])
                base=level['elevation_mm'];floor_height=height_of(level)
                existing=unary_union([polygon_of(c) for c in result if c['category']=='roof' and
                    (not metadata.get('all_independent_plans') or c['storey_id']==level['label']) and
                    (c.get('geometry_mesh_parts') or abs(c['z_mm']+c['height_mm']-(base+floor_height))<1)])
                rest=polygon_of(plate).difference(existing)
                sources=source_for([plate])
                for poly in polygons(rest):
                    if poly.area<4e6:continue
                    thickness=parameters_of(level)['plate_thickness_mm']
                    append_unique(make_component(poly,'roof',level,sources,case_id,'inferred_roof_cap_from_top_enclosure',base+floor_height-thickness,thickness,
                        [dict(parameter='roof_extent_and_height',value='approximate flat cap from highest modeled enclosure; pitch/construction unverified',verified=False)]))
    # Beam candidates connect neighboring, collinear source columns only. They
    # remain explicitly inferred until a structural drawing supplies sections.
    if native_mode and options.get('infer_column_beams',True):
        for level in [l for l in levels if not l.get('is_roof')]:
            floor_height=height_of(level);local_parameters=parameters_of(level)
            cols=[c for c in components if c['category']=='column' and c['storey_id']==level['label'] and c['geometry_status']=='resolved']
            if len(cols)<3 or any(c['category']=='beam' and c['storey_id']==level['label'] for c in components):continue
            centers=[polygon_of(c).centroid for c in cols]
            for i,a in enumerate(centers):
                for j in range(i+1,len(cols)):
                    b=centers[j];length=a.distance(b)
                    if not 1000<=length<=15000 or min(abs(a.x-b.x),abs(a.y-b.y))>2:continue
                    line=LineString([a,b])
                    if any(k not in (i,j) and line.distance(p)<2 and 1<line.project(p)<length-1 for k,p in enumerate(centers)):continue
                    poly=line.buffer(local_parameters['beam_width_mm']/2,cap_style='flat');sources=source_for([cols[i],cols[j]])
                    crossings=[s for s in result if s['category']=='stair' and s['z_mm']<level['elevation_mm']+floor_height<=s['z_mm']+s['height_mm']+1 and polygon_of(s).buffer(50).intersection(poly).area>2500]
                    if crossings:
                        rejected.append(dict(reason='INFERRED_BEAM_IN_STAIR_OPENING',source_entity_ids=[cols[i]['source_entity_ids'],cols[j]['source_entity_ids']],stair_ids=[s['component_id'] for s in crossings]));continue
                    beam=make_component(poly,'beam',level,sources,case_id,'inferred_beam_between_source_columns',level['elevation_mm']+floor_height-local_parameters['beam_depth_mm'],local_parameters['beam_depth_mm'],
                        [dict(parameter='beam_layout_section_and_elevation',value='neighboring column axes; section from unambiguous notes when available, otherwise explicit template; not recovered structural design',verified=False)])
                    beam['extended_metadata']['vertical_annotation_evidence']=annotation_parameters.get(level['label'],{})
                    append_unique(beam)
    metadata['completion_spans']=completion_spans
    return dict(components=result,policy=parameters,source_roof_alignments=alignments,rejected=rejected,completion_spans=completion_spans,
        roof_network={k:v for k,v in roof_network.items() if k!='components'},
        summary=dict(count=len(result),categories=dict(Counter(c['category'] for c in result)),inferred_count=sum(c['modeling_basis'].startswith('inferred_') or c['modeling_basis'].startswith('assumed_') for c in result),
            source_based_count=sum(c['modeling_basis'].startswith('source_') for c in result)))

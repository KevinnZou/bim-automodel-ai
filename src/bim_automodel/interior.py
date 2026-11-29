"""Basic, local space topology from source walls, columns and positioned labels.

No walls are invented to split open areas. Space heights approximate adjacent
source wall spans, not measured clear ceiling heights. Spaces are kept separate
from the six component recognition classes and their accuracy metrics.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import math
import re
from shapely import set_precision
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

POLICY = dict(version='interior-v1', precision_mm=.1, min_area_m2=.5,
              enclosure_wall_min_height_mm=2200., enclosure_wall_max_base_mm=100.,
              label_boundary_tolerance_mm=2., door_side_clearance_mm=120.)
VOID = re.compile(r'上空|中空|屋面|室外|露台|天井|\b(?:COURTYARD|TERRACE|BALCONY|OUTDOOR|VOID)\b',re.I)
ANNOTATION = re.compile(r'面积|㎡|m[²2]|提升型配建|文化活动站|社区综合服务|养老服务设施|导视|台阶|说明|^\(')
CIRCULATION = re.compile(r'大厅|走廊|走道|门厅|宣传廊|通道|休息厅|\b(?:LOBBY|CORRIDOR|HALLWAY|ENTRANCE)\b',re.I)
UTILITY = re.compile(r'^[水暖弱电强]$|管井|设备|机房|\b(?:UTILITY|EQUIPMENT|PLANT ROOM)\b',re.I)
ENGLISH_ROOM = re.compile(r'\b(?:BEDROOM|LIVING\s*ROOM|DINING\s*ROOM|MEETING(?:\s*ROOM)?|STUDY|KITCHEN|'
    r'BATHROOM|TOILET|WC|OFFICE|LOBBY|CORRIDOR|HALLWAY|ENTRANCE|GARAGE|GYM|STUDIO|YOGA|BAR|'
    r'VIDEO\s*ROOM|STAFF\s*ROOM|LOGISTICS|STORAGE|ACTIVITY|COURTYARD|TERRACE|BALCONY)\b',re.I)


def polygon_of(c):
    return Polygon(c['footprint_mm'], c.get('footprint_holes_mm', []))


def polygons(geometry):
    if geometry.geom_type == 'Polygon':
        return [geometry]
    return [p for g in getattr(geometry, 'geoms', []) for p in polygons(g)]


def _positioned_labels(drawing, metadata, sid):
    level = next((s for s in metadata.get('storeys', []) if s['label'] == sid), None)
    tx, ty = level['alignment']['translation_mm'] if level else (0., 0.)
    # All labels must belong to this source plan, even if floor XYs coincide.
    from .architectural import plan_regions
    regions = plan_regions(drawing)
    region_id = level.get('region_id') if level else metadata.get('selected_region', {}).get('region_id')
    region = next((r for r in regions if r['region_id'] == region_id), None)
    scope = Polygon(region['boundary_mm']) if region and region.get('boundary_mm') else None
    labels = []
    for e in drawing['entities']:
        raw=e.get('text','')
        text = re.sub(r'\s+', ' ' if re.search('[A-Za-z]',raw) else '', raw).strip()
        if not text or len(text) > 32 or not e.get('points_mm'):
            continue
        layer = e.get('layer', '')
        # Accept dedicated room layers; general text needs a source room noun.
        if not re.search(r'房间|ROOM|SPACE', layer, re.I) and not (
            re.search(r'PUB.*TEXT|文字|TEXT', layer, re.I)
            and (re.search(r'室|厅|廊|走道|处置|后台|舞台|开水|上空|屋面|平台|服务|配建|场所|商业|中心|站|物业|办公', text) or ENGLISH_ROOM.search(text))):
            continue
        if e.get('storey_id') and e['storey_id'] != sid:
            continue
        if not scope and not e.get('storey_id') and len({c['label'] for c in metadata.get('storeys',[])}) > 1:
            continue
        if re.search(r'TTLB|DIM|标注|图框', layer, re.I) or ANNOTATION.search(text):
            continue
        source_point = e['points_mm'][0][:2]
        if scope is not None and not scope.covers(Point(source_point)):
            continue
        labels.append(dict(text=text, source_entity_id=e['entity_id'], source_file=e.get('source_file', drawing['source_file']),
                           source_position_mm=source_point, position_mm=[source_point[0]+tx, source_point[1]+ty],
                           layer=layer, kind='void' if VOID.search(text) else 'functional'))
    return labels


def detect_interiors(components, drawing, metadata=None):
    """Find bounded free-space cells, without sealing large CAD gaps or adding walls."""
    metadata = metadata or {}
    result = dict(policy=POLICY.copy(), spaces=[], door_connections=[], storeys=[], excluded_regions=[], unassociated_labels=[],
                  note='Enclosures derived from full-height source walls/columns. Open areas keep all source labels without invented partitions; '
                       'unnamed cells may be stairs/shafts. Heights approximate source wall spans, not verified clear heights. No completeness or accuracy claim.')
    for sid in dict.fromkeys(c['storey_id'] for c in components):
        items = [c for c in components if c['storey_id'] == sid and c['geometry_status'] == 'resolved']
        base = next((c['storey_elevation_mm'] for c in items if 'storey_elevation_mm' in c), 0.)
        barriers = [c for c in items if c['category'] in ('wall', 'column')
                    and c['height_mm'] >= POLICY['enclosure_wall_min_height_mm']
                    and c['z_mm'] - base <= POLICY['enclosure_wall_max_base_mm']
                    and c['z_mm'] + c['height_mm'] > base + POLICY['enclosure_wall_min_height_mm']]
        labels = _positioned_labels(drawing, metadata, sid)
        union = unary_union([set_precision(polygon_of(c), POLICY['precision_mm']) for c in barriers])
        # Remove ALL solid islands from each enclosed ring. In particular, an
        # isolated column within a room remains a hole in its net floor area.
        enclosed=unary_union([Polygon(ring) for shell in polygons(union) for ring in shell.interiors])
        cells = [cell for cell in polygons(enclosed.difference(union)) if cell.area >= POLICY['min_area_m2'] * 1e6]
        cells.sort(key=lambda p: (-p.centroid.y, p.centroid.x))
        associated = set()
        floor_spaces = []
        for cell in cells:
            texts = [t for t in labels if cell.buffer(POLICY['label_boundary_tolerance_mm']).covers(Point(t['position_mm']))]
            associated.update(t['source_entity_id'] for t in texts)
            voids = [t for t in texts if t['kind'] == 'void']
            if voids:
                result['excluded_regions'].append(dict(storey_id=sid, reason='SOURCE_VOID_OR_OUTDOOR_LABEL',
                    labels=voids, area_m2=cell.area/1e6, footprint_mm=list(map(list, cell.exterior.coords))[:-1]))
                continue
            boundary_components = [c for c in barriers if cell.boundary.intersection(polygon_of(c).buffer(.2)).length >= 20]
            wall_heights = [c['z_mm']+c['height_mm']-base for c in boundary_components if c['category'] == 'wall']
            if not wall_heights:
                continue
            names = list(dict.fromkeys(t['text'] for t in texts))
            primary = next((n for n in names if n == '大厅'), None) or next((n for n in names if CIRCULATION.search(n)), None)
            primary = primary or next((t['text'] for t in texts if re.search(r'房间|ROOM|SPACE', t['layer'], re.I)), None) or next(iter(names), None)
            key = hashlib.sha256((sid+'|'+cell.normalize().wkt).encode()).hexdigest()[:12]
            index = len(floor_spaces)+1
            kind = 'circulation' if primary and CIRCULATION.search(primary) else ('utility' if primary and UTILITY.search(primary) else ('room' if names else 'unclassified'))
            xmin, ymin, xmax, ymax = cell.bounds
            height_evidence=[dict(component_id=c['component_id'],height_mm=c['height_mm'],z_mm=c['z_mm'],
                evidence=[e for e in c.get('dimension_evidence',[]) if e['field'] in ('height_mm','z_mm')])
                for c in boundary_components if c['category']=='wall']
            demo_height=any(e['source_type']=='DEMO_PARAMETER' for row in height_evidence for e in row['evidence'])
            space = dict(space_id=f'{sid}:space-{key}', storey_id=sid, name=primary or f'未命名空间 {index:02}',
                name_basis='source_text' if names else 'generated_identifier', source_names=names, source_labels=texts,
                kind=kind, area_m2=round(cell.area/1e6, 6), footprint_kind='polygon',
                footprint_mm=list(map(list, cell.exterior.coords))[:-1],
                footprint_holes_mm=[list(map(list, ring.coords))[:-1] for ring in cell.interiors],
                label_position_mm=list(cell.representative_point().coords[0]), x_mm=xmin, y_mm=ymin,
                length_mm=xmax-xmin, width_mm=ymax-ymin, rotation_deg=0., z_mm=base, height_mm=min(wall_heights),
                height_basis=('adjacent_wall_demo_parameter_not_clear_height' if demo_height else 'adjacent_source_wall_span_approximation_not_clear_height'),
                height_verified=False,boundary_height_evidence=height_evidence,
                boundary_component_ids=[c['component_id'] for c in boundary_components],
                source_entity_ids=sorted({eid for c in boundary_components for eid in c['source_entity_ids']}),
                source_file=drawing['source_file'], door_ids=[], verified=False,
                warnings=(['MULTIPLE_SOURCE_LABELS_SHARED_ENCLOSURE'] if len(names)>1 else []) + ([] if names else ['UNNAMED_ENCLOSURE_REQUIRES_REVIEW']))
            floor_spaces.append(space)
        result['unassociated_labels'].extend(dict(storey_id=sid, **t) for t in labels if t['source_entity_id'] not in associated)
        lookup = {c['component_id']:c for c in items}
        # Sample the two sides of the ACTUAL host wall along its normal. This
        # avoids mistaking windows for passages or connecting different floors.
        for door in (c for c in items if c['category'] == 'door' and c.get('host_id') in lookup):
            host = lookup[door['host_id']]
            center = polygon_of(door).centroid
            ring=list(polygon_of(door).minimum_rotated_rectangle.exterior.coords)
            a,b=max(zip(ring,ring[1:]),key=lambda pair:math.dist(*pair))
            length=math.dist(a,b)
            normal = (-(b[1]-a[1])/length,(b[0]-a[0])/length)
            # Native door depth may differ from wall depth or be off-centre.
            radius=math.hypot(host['length_mm'],host['width_mm'])+1000
            section=polygon_of(host).intersection(LineString([(center.x-radius*normal[0],center.y-radius*normal[1]),
                (center.x+radius*normal[0],center.y+radius*normal[1])]))
            segments=[section] if section.geom_type=='LineString' else list(getattr(section,'geoms',[]))
            segments=[line for line in segments if line.geom_type=='LineString' and line.distance(center)<2]
            if len(segments)!=1:
                result['door_connections'].append(dict(door_id=door['component_id'],door_label=door['label'],storey_id=sid,
                    space_ids=[],side_space_ids=[None,None],status='unresolved',position_mm=list(center.coords[0]),
                    basis='ambiguous_local_host_wall_section',verified=False))
                continue
            host_projection = [p[0]*normal[0]+p[1]*normal[1] for p in segments[0].coords]
            mid = (min(host_projection)+max(host_projection))/2
            offset = mid-center.x*normal[0]-center.y*normal[1]
            cx, cy = center.x+offset*normal[0], center.y+offset*normal[1]
            distance = (max(host_projection)-min(host_projection))/2 + POLICY['door_side_clearance_mm']
            sides=[]
            for sign in (-1,1):
                point=Point(cx+sign*normal[0]*distance,cy+sign*normal[1]*distance)
                hits=[s['space_id'] for s in floor_spaces if polygon_of(s).buffer(2).covers(point)]
                sides.append(hits[0] if len(hits)==1 else None)
            ids=list(dict.fromkeys(s for s in sides if s))
            status='two_spaces' if len(ids)==2 else ('one_side' if len(ids)==1 else 'unresolved')
            edge=dict(door_id=door['component_id'], door_label=door['label'], storey_id=sid,
                      space_ids=ids, side_space_ids=sides, status=status,
                      position_mm=[cx,cy], basis='source_host_wall_normal_two_side_sampling', verified=False)
            result['door_connections'].append(edge)
            for space in floor_spaces:
                if space['space_id'] in ids:space['door_ids'].append(door['component_id'])
        result['spaces'].extend(floor_spaces)
        result['storeys'].append(dict(storey_id=sid, elevation_mm=base, space_count=len(floor_spaces),
            named_space_count=sum(bool(s['source_names']) for s in floor_spaces),
            source_label_count=len(labels), associated_label_count=len(associated),
            excluded_low_partition_count=sum(c['category']=='wall' and c['height_mm']<POLICY['enclosure_wall_min_height_mm'] for c in items),
            source_barrier_count=len(barriers)))
    result['summary']=dict(space_count=len(result['spaces']), named_space_count=sum(bool(s['source_names']) for s in result['spaces']),
        source_name_count=sum(len(s['source_labels']) for s in result['spaces']),
        door_connection_counts=dict(Counter(d['status'] for d in result['door_connections'])),
        excluded_region_count=len(result['excluded_regions']), unassociated_label_count=len(result['unassociated_labels']))
    return result


def clip_storey_meshes(meshes, components, sid, cut_height_mm=1400.,bounds_mm=None):
    """Display-only triangle clipping; original meshes and IFC remain untouched."""
    selected={c['component_id']:c for c in components if c['storey_id']==sid}
    base=next((c.get('storey_elevation_mm',0.) for c in selected.values()),0.)/1000
    plane=base+cut_height_mm/1000
    planes=[(2,plane,1)]
    if bounds_mm is not None:
        xmin,ymin,xmax,ymax=bounds_mm
        planes.extend([(0,xmin/1000,-1),(0,xmax/1000,1),(1,ymin/1000,-1),(1,ymax/1000,1)])
    output=[]
    for mesh in meshes:
        if mesh['component_id'] not in selected:continue
        if bounds_mm is not None and mesh.get('bounds_m'):
            low,high=mesh['bounds_m']
            if high[0]<xmin/1000 or low[0]>xmax/1000 or high[1]<ymin/1000 or low[1]>ymax/1000:continue
        vertices=[];faces=[]
        for face in mesh['faces']:
            triangle=[mesh['vertices_m'][i] for i in face]
            clipped=triangle
            for axis,limit,direction in planes:
                polygon=clipped;clipped=[]
                for a,b in zip(polygon,polygon[1:]+polygon[:1]):
                    inside_a=direction*(a[axis]-limit)<=0;inside_b=direction*(b[axis]-limit)<=0
                    if inside_a:clipped.append(list(a))
                    if inside_a!=inside_b:
                        ratio=(limit-a[axis])/(b[axis]-a[axis]);point=[a[j]+ratio*(b[j]-a[j]) for j in range(3)];point[axis]=limit;clipped.append(point)
            if len(clipped)<3:continue
            start=len(vertices);vertices.extend(clipped)
            faces.extend([[start,start+i,start+i+1] for i in range(1,len(clipped)-1)])
        if faces:output.append({**mesh,'vertices_m':vertices,'faces':faces})
    return output


def plan_figure(layout, components, sid, show_names=True, selected_space=None):
    """Interactive source-derived plan with room cells and door connectivity."""
    import plotly.graph_objects as go
    from shapely import constrained_delaunay_triangles
    fig=go.Figure()
    spaces=[s for s in layout['spaces'] if s['storey_id']==sid]
    def fill(polys, color, name, opacity=1):
        x=[];y=[]
        for p in polys:
            for tri in constrained_delaunay_triangles(p).geoms:
                if p.covers(tri):
                    points=list(tri.exterior.coords);x.extend([q[0]/1000 for q in points]+[None]);y.extend([q[1]/1000 for q in points]+[None])
        if x:fig.add_trace(go.Scatter(x=x,y=y,mode='lines',line=dict(width=0),fill='toself',fillcolor=color,
            opacity=opacity,name=name,hoverinfo='skip',showlegend=False))
    colors={'circulation':'#d9eee6','room':'#edf2f5','utility':'#f4ead9','unclassified':'#f4f4f2'}
    for kind,color in colors.items():fill([polygon_of(s) for s in spaces if s['kind']==kind],color,kind)
    chosen=next((s for s in spaces if s['space_id']==selected_space),None)
    if chosen:fill([polygon_of(chosen)],'#bce4d5','selected')
    items=[c for c in components if c['storey_id']==sid and c['geometry_status']=='resolved']
    base=next((c.get('storey_elevation_mm',0.) for c in items),0.)
    for category,color in [('wall','#52706e'),('column','#34536b'),('door','#28a580'),('window','#60b6d5')]:
        polys=[polygon_of(c) for c in items if c['category']==category and c['z_mm']<base+3000]
        fill(polys,color,category,.7 if category=='door' else 1)
    furniture=[c for c in items if c['category']=='furniture']
    for kind in ('table','chair','cabinet','sofa','bed','equipment','unknown','toilet','squat_toilet','urinal','washbasin','sanitary'):
        fill([polygon_of(c) for c in furniture if c['furniture_kind']==kind],
            '#d4ae7d' if kind!='unknown' else '#d5d7d8','furniture',.85)
    if furniture:
        centers=[polygon_of(c).representative_point() for c in furniture]
        fig.add_trace(go.Scatter(x=[p.x/1000 for p in centers],y=[p.y/1000 for p in centers],mode='markers',marker=dict(size=4,color='#987344'),
            text=[f'{c["label"]} · {c.get("space_name") or "空间未关联"}<br>来源：{c["source_name"]}<br>高度为演示参数' for c in furniture],
            hovertemplate='%{text}<extra></extra>',showlegend=False))
    for s in spaces:
        p=s['label_position_mm'];name=s['name'];aliases=' / '.join(s['source_names'])
        fig.add_trace(go.Scatter(x=[p[0]/1000],y=[p[1]/1000],mode='markers',marker=dict(size=6,color='#2b6d5d',opacity=.35),
            hovertemplate=f"{name}<br>净平面面积 {s['area_m2']:.1f} m²<br>原图标注：{aliases or '无'}<br>相邻门 {len(s['door_ids'])} 樘<extra></extra>",showlegend=False))
    if show_names:
        labels=[t for s in spaces for t in s['source_labels']]
        if labels:fig.add_trace(go.Scatter(x=[t['position_mm'][0]/1000 for t in labels],y=[t['position_mm'][1]/1000 for t in labels],
            text=[t['text'] for t in labels],mode='text',textposition='middle right',textfont=dict(size=10,color='#1b5147'),
            customdata=[[t['source_entity_id']] for t in labels],hovertemplate='%{text}<br>原图文字 %{customdata[0]}<extra></extra>',showlegend=False))
    connected=[d for d in layout['door_connections'] if d['storey_id']==sid and d['space_ids']]
    if connected:
        names={s['space_id']:s['name'] for s in spaces}
        fig.add_trace(go.Scatter(x=[d['position_mm'][0]/1000 for d in connected],y=[d['position_mm'][1]/1000 for d in connected],
            mode='markers',marker=dict(size=5,color='#199b76',symbol='diamond'),
            text=[' ↔ '.join(names[i] for i in d['space_ids'])+('（另一侧未关联）' if len(d['space_ids'])==1 else '') for d in connected],
            hovertemplate='%{text}<extra>门与空间</extra>',showlegend=False))
    bounds=polygon_of(chosen).bounds if chosen else unary_union([polygon_of(c) for c in items if c['category'] in ('wall','column')]).bounds
    if bounds:
        xmin,ymin,xmax,ymax=bounds;margin=1500 if chosen else max(xmax-xmin,ymax-ymin)*.04
        fig.update_xaxes(range=[(xmin-margin)/1000,(xmax+margin)/1000])
        fig.update_yaxes(range=[(ymin-margin)/1000,(ymax+margin)/1000])
    fig.update_layout(height=480,margin=dict(l=0,r=0,t=8,b=0),paper_bgcolor='white',plot_bgcolor='white',
        dragmode='pan',xaxis=dict(visible=False),yaxis=dict(visible=False,scaleanchor='x',scaleratio=1),
        uirevision=f'interior-{sid}-{selected_space or "all"}')
    return fig

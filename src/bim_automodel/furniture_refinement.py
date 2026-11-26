"""Measured compound-symbol decomposition and contextual type hypotheses.

No source XY is generated. Desk/chair pairs require separate closed outlines;
a plain isolated rectangle or circle remains unknown.
"""
import math
import re
from shapely import set_precision
from shapely.geometry import LineString,Polygon
from shapely.ops import polygonize,unary_union


def desk_chair_parts(children):
    from .furniture import source_points,_acceptable
    lines=[];sources=[];outlines=[]
    for e in children:
        pts=source_points(e)
        if len(pts)<2:continue
        line=LineString([p[:2] for p in pts]);lines.append(set_precision(line,.5));sources.append((e,line))
        if len(pts)>=3 and (e.get('closed') or e['type']=='CIRCLE' or math.dist(pts[0][:2],pts[-1][:2])<.5):
            p=Polygon([v[:2] for v in pts])
            if p.is_valid and _acceptable(p):outlines.append(p)
    if not lines:return []
    outlines.extend(Polygon(p.exterior) for p in polygonize(unary_union(lines)) if _acceptable(p))
    # Seat/back glyphs may be an open U formed by several touching strokes.
    # Its bounds are measured, and only the paired-desk context supplies type.
    remaining=set(range(len(sources)))
    while remaining:
        group={remaining.pop()};front=list(group)
        while front:
            i=front.pop();touching={j for j in remaining if sources[i][1].distance(sources[j][1])<=2}
            remaining-=touching;group|=touching;front.extend(touching)
        if len(group)<2:continue
        geometry=unary_union([sources[i][1] for i in group]);bounds=geometry.minimum_rotated_rectangle
        if bounds.geom_type!='Polygon':continue
        coords=list(bounds.exterior.coords);sizes=sorted(math.dist(a,b) for a,b in zip(coords,coords[1:]))
        if 300<=sizes[0]<=800 and sizes[-1]<=900 and geometry.difference(bounds.boundary.buffer(8)).length>sizes[-1]*.08:outlines.append(bounds)
    # Drop duplicates and contained monitor/keyboard details, keeping separate
    # seat and desk outlines rather than their shared bounding rectangle.
    outer=[]
    for p in sorted(outlines,key=lambda p:-p.area):
        if any(q.buffer(1).covers(p) for q in outer):continue
        outer.append(p)
    pairs=[]
    for desk in outer:
        r=desk.minimum_rotated_rectangle;xy=list(r.exterior.coords);short,long=sorted(math.dist(a,b) for a,b in zip(xy,xy[1:]))[0::2]
        if not 350<=short<=1200 or not 900<=long<=2600 or desk.area/r.area<.97:continue
        detail=[(e,l) for e,l in sources if desk.buffer(2).covers(l)]
        inner=[l for _,l in detail if l.difference(desk.boundary.buffer(10)).length>100]
        if len(inner)<2:continue # Detailed desk, not just a wall or counter box.
        seats=[]
        for seat in outer:
            if seat is desk or seat.intersection(desk).area>100:continue
            coords=list(seat.minimum_rotated_rectangle.exterior.coords);sizes=sorted(math.dist(a,b) for a,b in zip(coords,coords[1:]))
            if not 300<=sizes[0]<=800 or not sizes[-1]<=900:continue
            parts=[(e,l) for e,l in sources if seat.buffer(5).covers(l)]
            if len(parts)<2 or seat.distance(desk)>650:continue
            # Require a nonrectangular seat/back outline as additional shape
            # evidence; a rectangular neighbor alone is insufficient.
            strokes=unary_union([l for _,l in parts])
            if seat.area/seat.minimum_rotated_rectangle.area>.985 and strokes.difference(seat.boundary.buffer(8)).length<max(sizes)*.08:continue
            seats.append((seat,parts))
        if len(seats)!=1:continue
        seat,seat_parts=seats[0]
        evidence=dict(rule='separate_desk_outline_and_detailed_seat_cluster',desk_area_mm2=desk.area,seat_area_mm2=seat.area,separation_mm=desk.distance(seat),seat_footprint='closed source outline or measured connected-stroke bounds',verified=False)
        pairs.append([(desk,[e for e,_ in detail],'table',evidence),(seat,[e for e,_ in seat_parts],'chair',evidence)])
    return pairs[0] if len(pairs)==1 else []


def apply_reading_layout(result):
    """Rectangular reading desks need a repeated, aligned seat arrangement."""
    from .interior import polygon_of
    items=result['items'];proposals=[]
    def center(item):return polygon_of(item).centroid
    for desk in items:
        if desk['furniture_kind']!='unknown' or not desk.get('space_id') or not re.search('阅览|教室|阅读|学习|培训|READING|CLASSROOM',desk.get('space_name') or '',re.I):continue
        p=polygon_of(desk);r=p.minimum_rotated_rectangle;short,long=sorted([desk['length_mm'],desk['width_mm']])
        if not 350<=short<=1100 or not 700<=long<=2400 or p.area/r.area<.98:continue
        frame=desk['template_frame'];angle=math.radians(frame['rotation_deg']);u=(math.cos(angle),math.sin(angle));v=(-u[1],u[0]);a=center(desk)
        # The frame may choose either rectangle edge as its first edge.
        if frame['length_mm']<frame['width_mm']:u,v=v,(-u[0],-u[1])
        neighbors=[]
        for seat in items:
            if seat['component_id']==desk['component_id'] or seat.get('space_id')!=desk['space_id'] or seat['storey_id']!=desk['storey_id'] or seat['furniture_kind'] not in ('chair','unknown'):continue
            sizes=sorted([seat['length_mm'],seat['width_mm']])
            if not 250<=sizes[0]<=700 or not sizes[-1]<=800:continue
            q=polygon_of(seat);b=q.centroid;dx,dy=b.x-a.x,b.y-a.y
            along=dx*u[0]+dy*u[1];across=dx*v[0]+dy*v[1]
            if abs(along)>long/2+100 or not short/2+sizes[0]*.2<=abs(across)<=short/2+sizes[-1]*1.2 or q.intersection(p).area>100:continue
            neighbors.append((a.distance(b),seat))
        if not neighbors:continue
        neighbors.sort(key=lambda row:row[0]);nearest=neighbors[0]
        # Don't allocate the same seat to two neighboring desks later.
        proposals.append((desk,nearest[1],nearest[0],short,long))
    decisions=[];claimed=set()
    groups={}
    for row in proposals:
        key=(row[0]['storey_id'],row[0]['space_id'],round(row[3]/50),round(row[4]/50));groups.setdefault(key,[]).append(row)
    for rows in groups.values():
        if len(rows)<3:continue
        for desk,seat,distance,_,_ in sorted(rows,key=lambda row:row[2]):
            if seat['component_id'] in claimed:continue
            claimed.add(seat['component_id'])
            evidence=dict(rule='repeated_reading_desk_seat_layout',repeated_count=len(rows),desk_component_id=desk['component_id'],seat_component_id=seat['component_id'],center_distance_mm=round(distance,1),source_entity_ids=sorted(set(desk['source_entity_ids']+seat['source_entity_ids'])),verified=False)
            for item,kind in [(desk,'table'),(seat,'chair')]:
                if item['furniture_kind']!='unknown':continue
                item.update(furniture_kind=kind,type_basis='contextual_layout_inference_requires_review',layout_evidence=evidence)
                item['warnings']=[w for w in item['warnings'] if w!='FURNITURE_TYPE_UNCERTAIN']+['FURNITURE_TYPE_INFERRED_REQUIRES_REVIEW']
                decisions.append(dict(component_id=item['component_id'],kind=kind,**evidence))
    result['layout_refinement']=dict(version='furniture-layout-v1',decisions=decisions,confidence_is_calibrated=False)


def apply_shelf_arrays(result):
    """Hypothesize repeated two-sided shelf modules inside a named library.

    Requires touching rows in both axes, at least four source modules, and no
    nearby seat. A single rectangle, a wall strip or a seated desk is untouched.
    """
    from .interior import polygon_of
    items=result['items'];groups={};decisions=[]
    for item in items:
        short,long=sorted([item['length_mm'],item['width_mm']]);p=polygon_of(item)
        if item['furniture_kind']!='unknown' or not item.get('space_id') or not re.search('阅览|图书|LIBRARY',item.get('space_name') or '',re.I):continue
        if not 300<=short<=650 or not 600<=long<=1500 or p.area/p.minimum_rotated_rectangle.area<.98:continue
        groups.setdefault((item['storey_id'],item['space_id'],round(short/50),round(long/50)),[]).append(item)
    for rows in groups.values():
        if len(rows)<4:continue
        centers={i['component_id']:polygon_of(i).centroid for i in rows}
        for item in rows:
            frame=item['template_frame'];angle=math.radians(frame['rotation_deg']);u=(math.cos(angle),math.sin(angle));v=(-u[1],u[0]);short,long=sorted([item['length_mm'],item['width_mm']])
            if frame['length_mm']<frame['width_mm']:u,v=v,(-u[0],-u[1])
            center=centers[item['component_id']];along=[];across=[]
            for other in rows:
                if other is item:continue
                point=centers[other['component_id']];dx,dy=point.x-center.x,point.y-center.y;a=abs(dx*u[0]+dy*u[1]);b=abs(dx*v[0]+dy*v[1])
                if abs(a-long)<5 and b<5:along.append(other)
                if abs(b-short)<5 and a<5:across.append(other)
            if not along or not across:continue
            seats=[i for i in items if i.get('space_id')==item['space_id'] and max(i['length_mm'],i['width_mm'])<800 and i is not item and polygon_of(i).centroid.distance(center)<1200]
            if seats:continue
            evidence=dict(rule='repeated_library_two_sided_shelf_array',source_entity_ids=item['source_entity_ids'],along_neighbor_ids=[i['component_id'] for i in along],across_neighbor_ids=[i['component_id'] for i in across],room_name=item['space_name'],module_count=len(rows),verified=False)
            item.update(furniture_kind='cabinet',type_basis='contextual_layout_inference_requires_review',layout_evidence=evidence)
            item['warnings']=[w for w in item['warnings'] if w!='FURNITURE_TYPE_UNCERTAIN']+['FURNITURE_TYPE_INFERRED_REQUIRES_REVIEW']
            decisions.append(dict(component_id=item['component_id'],kind='cabinet',**evidence))
    result.setdefault('layout_refinement',dict(version='furniture-layout-v1',decisions=[],confidence_is_calibrated=False))['decisions'].extend(decisions)

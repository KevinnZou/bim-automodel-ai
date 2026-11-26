"""Source outlines and balanced seating groups, independent of block names/axes."""
import math

from shapely import set_precision
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union


def closed_outlines(children):
    """Accept a real endpoint closure as well as the CAD closed flag.

    Never bridge an open symbol using its bounding rectangle. Polygonization
    handles exploded lines and arcs, including rings split by internal details.
    """
    from .furniture import source_points, _acceptable
    sources=[]; candidates=[]
    for e in children:
        pts=[p[:2] for p in source_points(e)]
        if len(pts)<2:continue
        if e.get('closed') and pts[0]!=pts[-1]:pts.append(pts[0])
        line=LineString(pts);sources.append((e,line))
        if len(pts)>3 and (e.get('closed') or line.is_ring or math.dist(pts[0],pts[-1])<=.5):
            p=Polygon(pts)
            if _acceptable(p):candidates.append(p)
    if not sources:return []
    # Prefer original coordinates over the slightly snapped polygonized copy.
    native=sorted(candidates,key=lambda p:-p.area)
    noded=sorted((Polygon(p.exterior) for p in polygonize(unary_union([set_precision(l,.5) for _,l in sources])) if _acceptable(p)),key=lambda p:-p.area)
    outer=[]
    for p in [*native,*noded]:
        if any(q.buffer(1).covers(p) for q in outer):continue
        outer.append(p)
    return [(p,[e for e,l in sources if p.buffer(2).covers(l)]) for p in outer]


def seating_groups(rows):
    """Rows are (outline, token, source strokes); require detailed seats on
    opposite sides of a rectangular tabletop. No room-name dependency.
    """
    groups=[]
    for desk,token,_ in rows:
        r=desk.minimum_rotated_rectangle;xy=list(r.exterior.coords)
        sizes=sorted(math.dist(a,b) for a,b in zip(xy,xy[1:]));short,long=sizes[0],sizes[-1]
        if not 600<=short<=1400 or not 700<=long<=3200 or desk.area/r.area<.975:continue
        seats=[];center=desk.centroid
        for seat,other,strokes in rows:
            if other==token or seat.area>desk.area*.7 or seat.intersection(desk).area>100:continue
            coords=list(seat.minimum_rotated_rectangle.exterior.coords)
            ss=sorted(math.dist(a,b) for a,b in zip(coords,coords[1:]))
            if not 260<=ss[0]<=780 or ss[-1]>900 or seat.distance(desk)>450:continue
            ink=unary_union(strokes)
            if len(strokes)<2 or ink.difference(seat.boundary.buffer(12)).length<ss[0]*.25:continue
            c=seat.centroid
            seats.append((other,math.atan2(c.y-center.y,c.x-center.x)%(2*math.pi),seat.distance(desk)))
        if len(seats)<2:continue
        angles=sorted(a for _,a,_ in seats)
        max_gap=max((b-a)%(2*math.pi) for a,b in zip(angles,angles[1:]+angles[:1]))
        if max_gap>math.pi*1.15:continue
        groups.append((token,seats))
    # One source seat belongs to the closest eligible tabletop, never two.
    nearest={}
    for token,seats in groups:
        for seat,_,distance in seats:
            if seat not in nearest or distance<nearest[seat][0]:nearest[seat]=(distance,token)
    return [(token,[s for s,_,_ in seats if nearest[s][1]==token]) for token,seats in groups
            if sum(nearest[s][1]==token for s,_,_ in seats)>=2]


def seating_assembly_parts(children):
    from .furniture import source_points
    outlines=closed_outlines(children)
    rows=[(p,n,[LineString([v[:2] for v in source_points(e)]) for e in es]) for n,(p,es) in enumerate(outlines)]
    groups=seating_groups(rows);parts=[];used=set()
    for desk,seats in groups:
        evidence=dict(rule='closed_tabletop_with_balanced_detailed_seats',seat_count=len(seats),verified=False,
                      closure='CAD flag or measured coincident endpoints / noded source lines')
        for n,kind in [(desk,'table'),*((s,'chair') for s in seats)]:
            if n in used:continue
            used.add(n);p,es=outlines[n];parts.append((p,es,kind,evidence))
    return parts


def apply_seating_layout(result):
    """The same rule also works when an assembly has been exploded."""
    from .interior import polygon_of
    items=result['items'];decisions=[]
    for sid in dict.fromkeys(i['storey_id'] for i in items):
        selected={i['component_id']:i for i in items if i['storey_id']==sid and i['furniture_kind'] in ('unknown','table','chair')}
        rows=[(polygon_of(i),key,[LineString(l) for l in i.get('symbol_lines_mm',[]) if len(l)>1]) for key,i in selected.items()]
        for desk,seats in seating_groups(rows):
            evidence=dict(rule='closed_tabletop_with_balanced_detailed_seats',desk_component_id=desk,seat_component_ids=seats,verified=False)
            for key,kind in [(desk,'table'),*((s,'chair') for s in seats)]:
                item=selected[key]
                if item['furniture_kind']!='unknown':continue
                item.update(furniture_kind=kind,type_basis='contextual_layout_inference_requires_review',layout_evidence=evidence)
                item['warnings']=[w for w in item['warnings'] if w!='FURNITURE_TYPE_UNCERTAIN']+['FURNITURE_TYPE_INFERRED_REQUIRES_REVIEW']
                decisions.append(dict(component_id=key,kind=kind,**evidence))
    result.setdefault('layout_refinement',dict(version='furniture-layout-v1',decisions=[],confidence_is_calibrated=False))['decisions'].extend(decisions)

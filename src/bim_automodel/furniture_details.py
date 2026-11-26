"""Attach measured seat/back strokes without counting them as another chair."""
from copy import deepcopy

from shapely import STRtree
from shapely.affinity import translate
from shapely.geometry import LineString, MultiPoint, Polygon
from shapely.ops import unary_union


def complete_seat_details(result,entities):
    from .furniture import source_points, _acceptable
    from .interior import polygon_of
    from .recognition import rectangle
    sources=[];lines=[]
    for e in entities:
        pts=[p[:2] for p in source_points(e)]
        if len(pts)<2:continue
        if e.get('closed') and pts[0]!=pts[-1]:pts.append(pts[0])
        sources.append(e);lines.append(LineString(pts))
    if not lines:return
    tree=STRtree(lines);by_uid={e['uid']:n for n,e in enumerate(sources)}
    owners={}
    for item in result['items']:
        if item['furniture_kind']=='unknown':continue
        for uid in item['source_entity_paths']:
            if uid in by_uid:owners.setdefault(uid,set()).add(item['component_id'])
    decisions=[]
    for item in result['items']:
        if item['furniture_kind']!='chair':continue
        seed={by_uid[u] for u in item['source_entity_paths'] if u in by_uid}
        if not seed:continue
        dx=item['footprint_mm'][0][0]-item['source_footprint_mm'][0][0]
        dy=item['footprint_mm'][0][1]-item['source_footprint_mm'][0][1]
        outline=Polygon(item['source_footprint_mm']);domain=outline.buffer(250)
        paths={tuple(sources[n].get('block_path',[])) for n in seed}
        candidates={int(n) for n in tree.query(domain) if tuple(sources[int(n)].get('block_path',[])) in paths
                    and (not owners.get(sources[int(n)]['uid']) or owners[sources[int(n)]['uid']]=={item['component_id']})
                    and domain.covers(lines[int(n)])}
        group=set(seed);ink=unary_union([lines[n] for n in group])
        while True:
            touching={n for n in candidates-group if lines[n].distance(ink)<=2}
            if not touching:break
            group|=touching;ink=unary_union([lines[n] for n in group])
        if group==seed:continue
        hull=MultiPoint([p for n in group for p in lines[n].coords]).convex_hull
        if not _acceptable(hull):continue
        frame=rectangle([[x,y,0] for x,y in hull.minimum_rotated_rectangle.exterior.coords[:-1]])
        if max(frame['length_mm'],frame['width_mm'])>1100:continue
        shifted=translate(hull,dx,dy)
        item['seat_surface_footprint_mm']=deepcopy(item['footprint_mm'])
        item['seat_template_frame']=deepcopy(item['template_frame'])
        item['source_footprint_mm']=[list(p) for p in hull.exterior.coords[:-1]]
        item['footprint_mm']=[list(p) for p in shifted.exterior.coords[:-1]]
        item['footprint_basis']='source_seat_and_connected_back_strokes'
        item['template_frame']=rectangle([[x,y,0] for x,y in shifted.minimum_rotated_rectangle.exterior.coords[:-1]])
        item.update(length_mm=frame['length_mm'],width_mm=frame['width_mm'])
        item['symbol_lines_mm']=[[[x+dx,y+dy] for x,y in lines[n].coords] for n in sorted(group)]
        item['source_entity_paths']=sorted(set(item['source_entity_paths'])|{sources[n]['uid'] for n in group})
        item['source_entity_ids']=sorted(set(item['source_entity_ids'])|{sources[n]['entity_id'] for n in group})
        decisions.append(dict(component_id=item['component_id'],added_stroke_count=len(group-seed),verified=False))
    # Some closed back/arm faces were already separate unknown candidates.
    # Absorb them only when one chair now accounts for their actual source ink.
    removed=[]
    for item in result['items']:
        if item['furniture_kind']!='unknown' or max(item['length_mm'],item['width_mm'])>900:continue
        ids={u for u in item['source_entity_paths'] if u in by_uid}
        if not ids:continue
        matches=[c for c in result['items'] if c['furniture_kind']=='chair' and c['storey_id']==item['storey_id']
                 and ids<=set(c['source_entity_paths']) and polygon_of(c).buffer(2).covers(polygon_of(item))]
        if len(matches)==1:
            matches[0].setdefault('absorbed_detail_component_ids',[]).append(item['component_id']);removed.append(item['component_id'])
    result['items']=[i for i in result['items'] if i['component_id'] not in removed]
    result['seat_detail_refinement']=dict(decisions=decisions,absorbed_fragment_ids=removed,
                                        note='Only measured connected source strokes; vertical dimensions remain assumed.')

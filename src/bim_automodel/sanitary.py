"""Conservative plumbing-symbol hypotheses from measured plan topology.

No vendor block handles or numeric block names participate in these rules.
Ambiguous symbols retain the generic sanitary family. Heights remain assumed.
"""
import math

from shapely import set_precision
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union


KINDS=('sanitary','toilet','squat_toilet','urinal','washbasin')


def symbol_features(item):
    from .interior import polygon_of
    outline=polygon_of(item);r=outline.minimum_rotated_rectangle;coords=list(r.exterior.coords)
    edges=[(math.dist(a,b),a,b) for a,b in zip(coords,coords[1:])]
    long,a,b=max(edges,key=lambda row:row[0]);short=min(row[0] for row in edges)
    ux,uy=(b[0]-a[0])/long,(b[1]-a[1])/long;center=r.centroid
    def local(p):
        x,y=p[0]-center.x,p[1]-center.y
        return (x*ux+y*uy,-x*uy+y*ux)
    lines=[LineString(l) for l in item.get('symbol_lines_mm',[]) if len(l)>1]
    loops=[]
    for p in polygonize(unary_union([set_precision(l,.25) for l in lines])):
        for ring in [p.exterior,*p.interiors]:
            q=Polygon(ring)
            if q.area<20 or not outline.buffer(2).covers(q):continue
            if not any(abs(q.area-old.area)<max(5.,q.area*.002) and q.centroid.distance(old.centroid)<1 for old in loops):loops.append(q)
    drains=[];bowls=[]
    for p in loops:
        circularity=4*math.pi*p.area/p.length**2
        diameter=math.sqrt(p.area/math.pi)*2
        if 15<=diameter<=90 and circularity>.91:
            if not any(p.centroid.distance(old.centroid)<12 for old in drains):drains.append(p)
        if .12< p.area/outline.area <.91 and circularity>.6:bowls.append(p)
    footrests=[];tank_lines=[]
    for line in lines:
        xy=list(line.coords)
        # Curves are sampled into many points and are not straight footrests.
        if len(xy)!=2:continue
        u,v=local(xy[0]),local(xy[-1]);dx,dy=abs(v[0]-u[0]),abs(v[1]-u[1])
        if dx>long*.5 and dy<2 and abs((u[1]+v[1])/2)>short*.25:footrests.append((u[1]+v[1])/2)
        if dy>short*.65 and dx<2 and abs((u[0]+v[0])/2)>long*.18:tank_lines.append((u[0]+v[0])/2)
    return dict(outline=outline,long=long,short=short,fill=outline.area/r.area,convexity=outline.area/outline.convex_hull.area,loops=loops,drains=drains,bowls=bowls,
                footrests=footrests,tank_lines=tank_lines,local=local,lines=lines)


def refine_sanitary(result):
    decisions=[]
    for item in result['items']:
        was_unknown=item['furniture_kind']=='unknown'
        if item['furniture_kind'] not in (*KINDS,'unknown'):continue
        # Neutral furniture layers also contain real sanitary fixtures, but
        # detailed keyboards/pianos must not be mistaken for nested bowls.
        if was_unknown and len(item.get('symbol_lines_mm',[]))>60:continue
        f=symbol_features(item);short,long=f['short'],f['long'];kind=None;rule=None
        if item['furniture_kind'] in ('sanitary','unknown'):
            opposed_rests=any(a*b<0 and abs(a-b)>short*.45 for a in f['footrests'] for b in f['footrests'])
            separate_drains=any(a.centroid.distance(b.centroid)>long*.25 for a in f['drains'] for b in f['drains'])
            if 220<=short<=450 and 450<=long<=850 and long/short>=1.55 and f['fill']>.8 and opposed_rests and f['drains']:
                kind='squat_toilet';rule='elongated_pan_with_opposed_footrests_and_drain'
            elif 250<=short<=600 and 280<=long<=700 and f['fill']<.84 and f['convexity']<.97 and separate_drains:
                kind='urinal';rule='tapered_wall_fixture_with_separated_drain_outlines'
            elif 330<=short<=650 and 500<=long<=950 and f['tank_lines'] and f['bowls'] and not f['drains']:
                kind='toilet';rule='bowl_loop_and_end_tank_partition'
            elif 300<=short<=850 and 350<=long<=1100 and long/short<2.2 and f['drains'] and (f['bowls'] or (f['convexity']>.98 and len(f['drains'])>=3)) and len(f['lines'])>=4:
                kind='washbasin';rule='nested_basin_bowl_with_drain_and_tap_details'
            if was_unknown:
                rounded_bowls=[p for p in f['bowls'] if p.area/p.minimum_rotated_rectangle.area<.92]
                if kind not in ('toilet','washbasin') or not rounded_bowls:kind=None
            if kind:
                evidence=dict(rule=rule,measured_short_mm=round(short,2),measured_long_mm=round(long,2),
                    outline_fill_ratio=round(f['fill'],4),closed_loop_count=len(f['loops']),drain_count=len(f['drains']),
                    source_entity_ids=item['source_entity_ids'],neutral_layer_symbol=was_unknown,verified=False)
                item.update(furniture_kind=kind,type_basis='sanitary_geometry_inference_requires_review',sanitary_evidence=evidence)
                item['warnings'].append('FURNITURE_TYPE_INFERRED_REQUIRES_REVIEW')
                item['warnings']=[w for w in item['warnings'] if w!='FURNITURE_TYPE_UNCERTAIN']
                decisions.append(dict(component_id=item['component_id'],kind=kind,**evidence))
        if f['bowls']:
            bowl=max(f['bowls'],key=lambda p:p.area)
            item['sanitary_bowl_mm']=[list(p) for p in bowl.exterior.coords[:-1]]
        if f['tank_lines'] and item['furniture_kind']=='toilet':
            # Half-plane through the measured partition; retain only the end
            # opposite the source bowl, never invent a tank outside the symbol.
            from shapely.ops import split
            outline=f['outline'];bowls=f['bowls']
            if bowls:
                bowl=max(bowls,key=lambda p:p.area)
                candidates=[]
                for line in f['lines']:
                    if len(line.coords)!=2:continue
                    u,v=f['local'](line.coords[0]),f['local'](line.coords[-1])
                    if abs(u[0]-v[0])<2 and abs(u[1]-v[1])>short*.65:
                        a,b=list(line.coords);dx,dy=b[0]-a[0],b[1]-a[1]
                        cut=LineString([(a[0]-dx,a[1]-dy),(b[0]+dx,b[1]+dy)])
                        for p in split(outline,cut).geoms:
                            if .12< p.area/outline.area <.45 and p.intersection(bowl).area<10:candidates.append(p)
                if candidates:item['sanitary_tank_mm']=[list(p) for p in min(candidates,key=lambda p:p.area).exterior.coords[:-1]]
    result['sanitary_refinement']=dict(version='sanitary-topology-v1',decisions=decisions,confidence_is_calibrated=False)

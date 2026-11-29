"""Versioned furniture profiles and measured layout rules; never edit source XY.

Library matches are hypotheses, not source-name confirmations or accuracy scores.
Only explicitly named source blocks may seed additional, run-local profiles.
"""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

from shapely import hausdorff_distance
from shapely.geometry import LineString,Point
from shapely.ops import unary_union

LIBRARY=Path(__file__).resolve().parents[2]/'configs/furniture-symbols-v2.json'


def normalized_lines(item):
    frame=item['template_frame'];angle=math.radians(frame['rotation_deg']);u,v=math.cos(angle),math.sin(angle)
    scale=max(frame['length_mm'],frame['width_mm']);cx=frame['x_mm']+u*frame['length_mm']/2-v*frame['width_mm']/2
    cy=frame['y_mm']+v*frame['length_mm']/2+u*frame['width_mm']/2
    return [[[(u*(p[0]-cx)+v*(p[1]-cy))/scale,(-v*(p[0]-cx)+u*(p[1]-cy))/scale] for p in line] for line in item['symbol_lines_mm'] if len(line)>1]


def variants(lines):
    for mirror in (1,-1):
        for turn in range(4):
            out=[]
            for line in lines:
                pts=[]
                for x,y in line:
                    x*=mirror
                    for _ in range(turn):x,y=-y,x
                    pts.append([x,y])
                out.append(pts)
            yield out


def fingerprint(item):
    def encode(lines):
        return json.dumps(sorted(min([[round(x,3),round(y,3)] for x,y in line],[[round(x,3),round(y,3)] for x,y in reversed(line)]) for line in lines),separators=(',',':'))
    shape=min(encode(lines) for lines in variants(normalized_lines(item)))
    return hashlib.sha256((str(sorted(round(item[k]/10)*10 for k in ('length_mm','width_mm')))+shape).encode()).hexdigest()


def detailed(item):
    from .interior import polygon_of
    lines=[LineString(line) for line in item['symbol_lines_mm'] if len(line)>1]
    scale=max(item['length_mm'],item['width_mm'])
    # A bare rectangle/circle is shared by many object types, so cannot seed a profile.
    return len(lines)>=2 and unary_union(lines).difference(polygon_of(item).boundary.buffer(scale*.02)).length>scale*.08


def apply_library(result,path=LIBRARY):
    from .interior import polygon_of
    library=json.loads(Path(path).read_text(encoding='utf-8'));items=result['items'];decisions=[]
    log=dict(version=library['version'],sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),
        policy=library['policy'],profiles=library['profiles'],decisions=decisions,confidence_is_calibrated=False)
    def infer(item,kind,rule,evidence):
        item.update(furniture_kind=kind,type_basis='symbol_library_inference_requires_review',semantic_confidence=None,
            library_evidence=dict(rule=rule,library_version=library['version'],**evidence))
        item['warnings']=[w for w in item['warnings'] if w!='FURNITURE_TYPE_UNCERTAIN']+['FURNITURE_TYPE_INFERRED_REQUIRES_REVIEW']
        decisions.append(dict(component_id=item['component_id'],kind=kind,**item['library_evidence']))
    prototypes=list(library['profiles']);seen=set()
    for item in items:
        if item['type_basis']!='source_name' or not detailed(item):continue
        key=(item['furniture_kind'],fingerprint(item))
        if key in seen:continue
        seen.add(key)
        prototypes.append(dict(profile_id='source:'+item['component_id'],kind=item['furniture_kind'],
            size_mm=sorted([item['length_mm'],item['width_mm']]),lines=normalized_lines(item),
            source_entity_ids=item['source_entity_ids'],source_file=item['source_file']))
    log['run_local_profile_count']=len(seen)
    profiles=[(p,unary_union([LineString(line) for line in p['lines']])) for p in prototypes]
    cache={}
    for item in items:
        if item['furniture_kind']!='unknown' or not detailed(item):continue
        key=fingerprint(item)
        if key not in cache:
            sizes=sorted([item['length_mm'],item['width_mm']]);matches=[]
            for profile,geometry in profiles:
                if any(abs(a/b-1)>library['policy']['size_tolerance_ratio'] for a,b in zip(sizes,profile['size_mm'])):continue
                distance=min(float(hausdorff_distance(unary_union([LineString(line) for line in lines]),geometry,densify=.25)) for lines in variants(normalized_lines(item)))
                if distance<=library['policy']['normalized_shape_tolerance']:matches.append((distance,profile))
            cache[key]=matches
        matches=cache[key]
        if matches and len({p['kind'] for _,p in matches})==1:
            distance,profile=min(matches,key=lambda pair:pair[0])
            infer(item,profile['kind'],'detailed_symbol_profile',dict(profile_id=profile['profile_id'],normalized_distance=round(distance,6),
                source_entity_ids=item['source_entity_ids'],profile_source_entities=profile.get('source_entity_ids',[])))
    # Repeated circular tables surrounded by a regular ring of detailed small
    # seat symbols. Single circles and bare rectangular neighbors are insufficient.
    policy=library['policy']['seating_ring'];rings=[]
    polys={i['component_id']:polygon_of(i) for i in items}
    for table in items:
        if table['furniture_kind'] not in ('unknown','table'):continue
        poly=polys[table['component_id']];r=math.sqrt(poly.area/math.pi)
        if not policy['radius_mm'][0]<=r<=policy['radius_mm'][1] or 4*math.pi*poly.area/poly.length**2<.98:continue
        center=poly.centroid;candidates=[]
        for seat in items:
            if seat['storey_id']!=table['storey_id'] or seat.get('space_id')!=table.get('space_id') or not table.get('space_id'):continue
            short,long=sorted([seat['length_mm'],seat['width_mm']])
            if seat['furniture_kind'] not in ('unknown','chair') or not 250<=short<=750 or not long<=850 or long/short>1.6:continue
            if len(seat['symbol_lines_mm'])<6:continue
            p=polys[seat['component_id']].centroid;distance=p.distance(center)
            if r+short*.15<=distance<=r+long*1.2:candidates.append((distance,math.atan2(p.y-center.y,p.x-center.x)%(2*math.pi),seat))
        # A stray unrelated symbol must not join a regular circular seat ring.
        cluster=max(([row for row in candidates if abs(row[0]-candidate[0])<=policy['radial_tolerance_mm']] for candidate in candidates),key=len,default=[])
        if len(cluster)<policy['min_seats']:continue
        angles=sorted(row[1] for row in cluster);max_gap=max((b-a)%(2*math.pi) for a,b in zip(angles,angles[1:]+[angles[0]]))
        if max_gap>math.radians(policy['max_gap_degrees']):continue
        rings.append((table,cluster,r))
    for table,cluster,radius in rings:
        peers=[r for r in rings if abs(r[2]-radius)/radius<=.1 and r[0]['storey_id']==table['storey_id']]
        if len(peers)<policy['min_repeated_tables']:continue
        evidence=dict(source_entity_ids=table['source_entity_ids'],seat_component_ids=[r[2]['component_id'] for r in cluster],
            measured_radius_mm=round(radius,1),repeated_layout_count=len(peers))
        if table['furniture_kind']=='unknown':infer(table,'table','repeated_circular_seating_layout',evidence)
        for distance,angle,seat in cluster:
            if seat['furniture_kind']=='unknown':infer(seat,'chair','repeated_circular_seating_layout',dict(source_entity_ids=seat['source_entity_ids'],
                table_component_id=table['component_id'],measured_center_distance_mm=round(distance,1),seat_count=len(cluster)))
    log['inferred_counts']=dict(Counter(d['kind'] for d in decisions));result['symbol_library']=log
    return log

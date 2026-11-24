"""Reconstruct bounded straight-line loops with original LINE evidence."""
from __future__ import annotations
from collections import defaultdict
from hashlib import sha256
import math
from shapely.geometry import LineString,Polygon
from shapely.ops import polygonize,unary_union
from .recognition import category_from_layer


def line_loops(drawing,include_unknown=False):
    groups=defaultdict(list)
    for e in drawing['entities']:
        if e['type']=='LINE' and len(e.get('points_mm',[]))==2 and (include_unknown or category_from_layer(e['layer'])!='unknown'):
            groups[(e.get('source_file',drawing['source_file']),e['layer'])].append(e)
    derived=[]
    for (source,layer),records in groups.items():
        lines=[LineString([p[:2] for p in e['points_mm']]) for e in records]
        lines=[l for l in lines if l.length>1e-5]
        if not lines:continue
        for poly in polygonize(unary_union(lines)):
            if poly.area<1e-4 or poly.interiors:continue
            points=list(poly.exterior.coords)[:-1]
            # Keep straight vertices only; explicit reconstruction does not guess gaps.
            compact=[]
            for i,p in enumerate(points):
                prev,nxt=points[i-1],points[(i+1)%len(points)]
                cross=(p[0]-prev[0])*(nxt[1]-p[1])-(p[1]-prev[1])*(nxt[0]-p[0])
                if abs(cross)>1e-5:compact.append(p)
            contributors=[(e,LineString([p[:2] for p in e['points_mm']])) for e in records]
            contributors=[(e,l) for e,l in contributors if abs(l.intersection(poly.boundary).length-l.length)<1e-4]
            coverage=unary_union([l for _,l in contributors]).length if contributors else 0
            if coverage < poly.length-1e-3:continue
            ids=[e['entity_id'] for e,_ in contributors]
            key='lines-'+sha256('|'.join(sorted(ids)).encode()).hexdigest()[:12]
            derived.append(dict(uid=key,entity_id=key,evidence_entity_ids=ids,source_file=source,
                type='LWPOLYLINE',layer=layer,block_path=[],closed=True,curved=False,
                points_mm=[[x,y,0.] for x,y in compact],raw_points=[],status='derived',
                derivation='polygonize exact LINE network; no gap healing',source_type='DERIVED'))
    return derived


def parallel_wall_pairs(drawing, excluded_ids=()):
    """Propose isolated, aligned straight pairs; never bridge a missing wall segment.

    The two end caps are derived from measured aligned endpoints. This is a
    geometric proposal, not proof of a wall: a source label/schedule is still needed.
    Ambiguous partners, unequal endpoints and different elevations are rejected.
    """
    groups=defaultdict(list)
    excluded=set(excluded_ids)
    for e in drawing['entities']:
        if e['type']=='LINE' and e['entity_id'] not in excluded and len(e.get('points_mm',[]))==2 and e.get('status')!='parse_error':
            groups[(e.get('source_file',drawing['source_file']),e['layer'])].append(e)
    result=[]
    for (source,layer),records in groups.items():
        pairs=[];partners=defaultdict(int)
        for i,a in enumerate(records):
            p,q=a['points_mm'];length=math.dist(p[:2],q[:2])
            if length<500 or abs(p[2]-q[2])>.1:continue
            ux,uy=(q[0]-p[0])/length,(q[1]-p[1])/length
            for j in range(i+1,len(records)):
                b=records[j];r,s=b['points_mm']
                if any(abs(v[2]-p[2])>.1 for v in (r,s)):continue
                if (s[0]-r[0])*ux+(s[1]-r[1])*uy<0:r,s=s,r
                project=lambda v:(v[0]-p[0])*ux+(v[1]-p[1])*uy
                offset=lambda v:-(v[0]-p[0])*uy+(v[1]-p[1])*ux
                width=abs(offset(r))
                if not (50<=width<=600 and length>=3*width):continue
                if abs(project(r))>.1 or abs(project(s)-length)>.1 or abs(offset(s)-offset(r))>.01:continue
                pairs.append((i,j,[p,q,s,r]));partners[i]+=1;partners[j]+=1
        for i,j,points in pairs:
            if partners[i]!=1 or partners[j]!=1:continue
            ids=[records[i]['entity_id'],records[j]['entity_id']]
            key='parallel-'+sha256('|'.join(sorted(ids)).encode()).hexdigest()[:12]
            result.append(dict(uid=key,entity_id=key,evidence_entity_ids=ids,source_file=source,
                type='LWPOLYLINE',layer=layer,block_path=[],closed=True,curved=False,
                points_mm=points,raw_points=[],status='derived',source_type='DERIVED',
                derivation='Aligned parallel source LINE pair; measured separation and endpoints; two derived end caps. Wall semantics require source evidence.'))
    return result


def derived_candidates(drawing,include_unknown=False):
    loops=line_loops(drawing,include_unknown)
    if not include_unknown:return loops
    used={eid for loop in loops for eid in loop['evidence_entity_ids']}
    return [*loops,*parallel_wall_pairs(drawing,used)]

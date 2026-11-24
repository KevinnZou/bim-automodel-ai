"""Reconstruct bounded straight-line loops with original LINE evidence."""
from __future__ import annotations
from collections import defaultdict
from hashlib import sha256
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

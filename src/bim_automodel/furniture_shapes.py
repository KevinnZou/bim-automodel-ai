"""Display details clipped to measured CAD footprints; heights remain assumed."""
import math
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from .interior import polygon_of, polygons


def refine_parts(item, parts):
    kind=item['furniture_kind'];outline=polygon_of(item);base=item['z_mm'];height=item['height_mm']
    frame=item['template_frame'];short=min(item['length_mm'],item['width_mm'])
    def solids(shape,z,h):
        return [dict(footprint_mm=[list(p) for p in poly.exterior.coords[:-1]],
            footprint_holes_mm=[[list(p) for p in ring.coords[:-1]] for ring in poly.interiors],z_mm=base+z,height_mm=h)
            for poly in polygons(shape) if poly.is_valid and poly.area>4 and h>0]
    lines=[LineString(line) for line in item.get('symbol_lines_mm',[]) if len(line)>1]
    if kind=='unknown':
        # Unknown symbols retain their drawn internal detail without turning
        # an arbitrary enclosing box into a tall, opaque piece of furniture.
        ink=unary_union([line.buffer(max(8.,min(18.,short*.025)),cap_style='flat') for line in lines]).intersection(outline)
        item['shape_detail_basis']='source_symbol_strokes_at_assumed_display_height'
        return solids(outline,0,15.)+solids(ink,max(15.,height-25),25.) if not ink.is_empty else solids(outline,0,40.)
    if kind in ('sanitary','toilet','washbasin'):
        wall=max(18.,min(40.,short*.08));inner=outline.buffer(-wall)
        rim=outline.difference(inner) if not inner.is_empty else outline
        # Generic unnamed sanitary symbols keep their family classification;
        # no claim that an anonymous symbol is specifically a toilet or basin.
        support=outline.buffer(-short*.2)
        if support.is_empty:support=outline
        item['shape_detail_basis']='source_sanitary_outline_with_assumed_rim_and_pedestal'
        return solids(support,0,max(40.,height-140))+solids(rim,max(40.,height-140),100.)+solids(outline,max(0.,height-160),20.)
    if kind in ('chair','sofa'):
        # Search the actual symbol for a long edge near its perimeter. This
        # works with rotated/reflected blocks; a symmetric symbol keeps the
        # template back and explicitly retains its orientation uncertainty.
        candidates=[]
        for line in lines:
            xy=list(line.coords)
            for a,b in zip(xy,xy[1:]):
                edge=LineString([a,b]);mid=edge.interpolate(.5,normalized=True)
                if .55*short<=edge.length<=1.4*max(item['length_mm'],item['width_mm']) and outline.boundary.distance(mid)<short*.12 and outline.centroid.distance(mid)>short*.25:
                    candidates.append(edge)
        if candidates:
            edge=max(candidates,key=lambda e:e.length)
            back=edge.buffer(min(65.,short*.15),cap_style='flat').intersection(outline)
            if not back.is_empty:
                parts=[part for part in parts if part['z_mm']<base+450.]
                parts+=solids(back,450.,max(10.,height-450.))
                item['shape_detail_basis']='back_edge_from_positioned_source_strokes; vertical_sizes_assumed'
    if kind=='cabinet':
        # Open shelf panels give an actual cabinet silhouette instead of one
        # solid cuboid, while remaining wholly inside the measured footprint.
        thickness=min(30.,short*.08);side=outline.difference(outline.buffer(-thickness))
        levels=max(2,min(5,round(height/400)))
        parts=solids(side,0,height)
        for n in range(levels+1):parts+=solids(outline,(height-thickness)*n/levels,thickness)
        item['shape_detail_basis']='source_envelope_with_assumed_shelf_panels'
    return parts

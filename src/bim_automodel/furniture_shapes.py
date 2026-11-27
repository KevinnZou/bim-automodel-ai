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
    if kind=='bed':
        mattress=solids(outline,350.,100.)
        evidence=item.get('plan_symbol_evidence',{})
        edge=LineString(evidence.get('head_edge_mm') or item['footprint_mm'][:2]).buffer(35,cap_style='flat').intersection(outline)
        pillow=Polygon(evidence['pillow_outline_mm']).buffer(-min(25.,short*.04)).intersection(outline) if evidence.get('pillow_outline_mm') else None
        item['shape_detail_basis']='source_bed_envelope_and_measured_pillow_band; vertical_sizes_assumed' if pillow is not None else 'source_bed_envelope; mattress_and_headboard_heights_assumed'
        return solids(outline.buffer(-short*.15),0,350.)+mattress+solids(edge,450.,200.)+(solids(pillow,450.,70.) if pillow is not None else [])
    if kind=='equipment':
        ink=unary_union([line.buffer(15.,cap_style='flat') for line in lines]).intersection(outline)
        item['shape_detail_basis']='source_equipment_strokes; generic_display_height_not_recovered_machine'
        return solids(outline,0,40.)+solids(ink,40.,height-40.)
    if kind=='unknown':
        # Unknown symbols retain their drawn internal detail without turning
        # an arbitrary enclosing box into a tall, opaque piece of furniture.
        ink=unary_union([line.buffer(max(8.,min(18.,short*.025)),cap_style='flat') for line in lines]).intersection(outline)
        item['shape_detail_basis']='source_symbol_strokes_at_assumed_display_height'
        return solids(outline,0,15.)+solids(ink,max(15.,height-25),25.) if not ink.is_empty else solids(outline,0,40.)
    if kind in ('sanitary','toilet','squat_toilet','urinal','washbasin'):
        wall=max(18.,min(40.,short*.08));inner=outline.buffer(-wall)
        if item.get('sanitary_bowl_mm'):
            measured=Polygon(item['sanitary_bowl_mm']).intersection(outline)
            if measured.is_valid and measured.area>outline.area*.1:inner=measured
        rim=outline.difference(inner) if not inner.is_empty else outline
        if kind=='squat_toilet':
            # Low pan at floor level, with the source rim and drain position.
            item['shape_detail_basis']='source_squat_pan_outline_and_bowl; floor_pan_height_assumed'
            return solids(outline,0,20.)+solids(rim,20.,height-20.)
        if kind=='toilet':
            tank=Polygon(item['sanitary_tank_mm']) if item.get('sanitary_tank_mm') else None
            body=outline.difference(tank) if tank is not None else outline
            support=body.buffer(-short*.18)
            if support.is_empty:support=body
            item['shape_detail_basis']='source_toilet_bowl_and_tank_partition; vertical_sizes_assumed'
            return (solids(support,0,height-90.)+solids(rim.intersection(body),height-90.,90.)+
                    solids(inner.intersection(body),height-110.,20.)+(solids(tank,0,760.) if tank is not None else []))
        if kind=='urinal':
            item['shape_detail_basis']='source_urinal_outline_and_bowl; wall_mount_height_assumed'
            return solids(outline,500.,30.)+solids(rim,530.,height-530.)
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
                inset=outline.boundary.distance(mid)
                if .55*short<=edge.length<=1.4*max(item['length_mm'],item['width_mm']) and inset<short*.25 and outline.centroid.distance(mid)>short*.25:
                    # An inset parallel back stroke is stronger evidence than
                    # the arbitrary longest side of a rectangular seat outline.
                    candidates.append((inset>max(12.,short*.03),edge))
        if candidates:
            edge=max(candidates,key=lambda row:(row[0],row[1].length))[1]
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

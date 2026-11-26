"""Roof facets from a noded CAD line network and positioned height annotations.

No special drawing coordinates or fixed pitch. A ridge is accepted only near a
shared source edge. Missing eaves remain an explicitly recorded floor-span
assumption; unassociated/contradictory datums never silently set an entire roof.
"""
import math
import re
from shapely import set_precision
from shapely.affinity import translate
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize, snap, triangulate, unary_union
from .level_context import positioned_datums


def build_roof_surfaces(drawing, metadata, levels, case_id, thickness=150.):
    from .extended_building import ROOF, RAIL, make_component, points, _in_level
    datums=positioned_datums(drawing,metadata)
    contextual=metadata.get('elevation_display_factor_to_mm')
    report=dict(components=[],consumed_paths=[],decisions=[],rejected=[])
    for level in levels:
        sources, lines = [], []
        for e in drawing['entities']:
            if not ROOF.search(e['layer']) or RAIL.search(e['layer']) or e.get('native_component') or not _in_level(e, level): continue
            pts = points(e)
            if len(pts) < 2 or max(p[2] for p in pts)-min(p[2] for p in pts)>1: continue
            xy = [p[:2] for p in pts]
            if e.get('closed') and xy[0] != xy[-1]: xy.append(xy[0])
            line = LineString(xy)
            if line.length < 100: continue
            sources.append(e); lines.append(set_precision(line, .01))
        if not lines or len(lines)>3000: continue
        network = unary_union(lines)
        # Small endpoint imperfections only, bounded in physical millimetres.
        network = unary_union([snap(line, network, 50.) for line in lines])
        cells = [p for p in polygonize(network) if 1e6 <= p.area <= 1e10]
        if len(cells)>500: continue
        scoped = [r for r in datums if r['floor_label']==level['label']]
        ridges = []
        for row in scoped:
            if not re.search(r'屋脊|RIDGE', row['text'], re.I): continue
            factor = row['explicit_factor'] or contextual
            if factor is None:
                report['rejected'].append(dict(entity_id=row['entity_id'], reason='RIDGE_DISPLAY_UNIT_UNRESOLVED'));continue
            point = Point(row['position_mm'])
            ranked = []
            for line, source in zip(lines, sources):
                # A polyline containing several turns is not one ridge axis.
                if len(line.coords) != 2 or line.length<1000: continue
                neighbors = [p for p in cells if p.boundary.buffer(1).intersection(line).length > 500]
                if len(neighbors)<2: continue
                ranked.append((line.distance(point), line, source))
            ranked.sort(key=lambda row: row[0])
            if not ranked or ranked[0][0]>1000: continue
            if len(ranked)>1 and abs(ranked[1][0]-ranked[0][0])<50: continue
            _, line, source = ranked[0]
            value = row['raw_value']*factor
            if not -100000<=value<=300000:continue
            old = [r for r in ridges if r['source']['uid']==source['uid']]
            if old and abs(old[0]['value_mm']-value)>1:
                old[0]['conflict']=True
                report['rejected'].append(dict(reason='CONFLICTING_RIDGE_DATUMS',source_entity_id=source['entity_id'],entity_ids=[old[0]['datum']['entity_id'],row['entity_id']]))
                continue
            if not old:ridges.append(dict(line=line, source=source, datum=row, value_mm=value, conflict=False))
        ridges = [r for r in ridges if not r['conflict']]
        tx, ty = level['alignment']['translation_mm']
        default_eave = level['elevation_mm'] if level.get('is_roof') else level['elevation_mm']+level.get('height_mm',3000.)
        # Flat lower roofs may be drawn as an open U against the building.
        # A positioned local roof datum and a valid simple polygon are required
        # before adding the one missing edge; the closure remains an assumption.
        flat_outlines=[]
        for e,line in zip(sources,lines):
            if len(line.coords)<4:continue
            p=Polygon(line.coords)
            if not p.is_valid or p.interiors or not 4e6<=p.area<=1e10:continue
            gap=math.dist(line.coords[0],line.coords[-1])
            if gap>line.length*.6:continue
            matches=[r for r in scoped if r['local'] and not re.search(r'屋脊|RIDGE',r['text'],re.I) and p.covers(Point(r['position_mm'])) and (r['explicit_factor'] or contextual)]
            heights={round(r['raw_value']*(r['explicit_factor'] or contextual),1) for r in matches}
            if len(heights)!=1:continue
            z=next(iter(heights))
            if not -100000<=z<=300000:continue
            if any(p.buffer(1).covers(r['line']) for r in ridges):continue
            flat_outlines.append((p,e,z,matches,gap))
        retained=[]
        for p,e,z,matches,gap in sorted(flat_outlines,key=lambda row:-row[0].area):
            if any(abs(z-height)<1 and outer.buffer(1).covers(p) for outer,height in retained):continue
            retained.append((p,z))
            c=make_component(translate(p,tx,ty),'roof',level,[e],case_id,'source_roof_outline_with_local_datum',z-thickness,thickness,
                [dict(parameter='missing_roof_boundary_edge_mm',value=gap,verified=False),dict(parameter='roof_thickness_mm',value=thickness,verified=False)])
            c['extended_metadata'].update(local_roof_datums=matches,surface_height_mm=z,display_unit_inferred=any(r['explicit_factor'] is None for r in matches),verified=False)
            report['components'].append(c);report['consumed_paths'].append(e['uid'])
            report['decisions'].append(dict(component_id=c['component_id'],flat_surface_mm=z,source_entity_ids=[e['entity_id']],closure_assumed=gap>1))
        for poly in cells:
            touching = [r for r in ridges if poly.boundary.buffer(1).intersection(r['line']).length>500]
            if not touching: continue
            flat = [r for r in scoped if not re.search(r'屋脊|RIDGE',r['text'],re.I) and poly.covers(Point(r['position_mm'])) and (r['explicit_factor'] or contextual)]
            values = {round(r['raw_value']*(r['explicit_factor'] or contextual),1) for r in flat}
            if len(values)>1:
                report['rejected'].append(dict(reason='CONFLICTING_EAVE_DATUMS', entity_ids=[r['entity_id'] for r in flat]));continue
            eave = next(iter(values)) if values else default_eave
            if any(not 100<r['value_mm']-eave<15000 for r in touching):
                report['rejected'].append(dict(reason='RIDGE_NOT_ABOVE_EAVE', entity_ids=[r['datum']['entity_id'] for r in touching]));continue
            # Each atomic facet has a ridge edge and an outer edge. Linear
            # interpolation preserves the source XY and shared ridge height.
            def z_at(x,y):
                result=[]
                for ridge in touching:
                    extent=max(Point(v).distance(ridge['line']) for v in poly.exterior.coords)
                    result.append(eave+(ridge['value_mm']-eave)*max(0.,1-Point(x,y).distance(ridge['line'])/max(extent,1.)))
                return max(result)
            contributors=[e for e,line in zip(sources,lines) if poly.boundary.buffer(1).intersection(line).length>100]
            if not contributors:continue
            c=make_component(translate(poly,tx,ty),'roof',level,contributors,case_id,'source_roof_network_with_annotated_ridge',eave-thickness,max(r['value_mm'] for r in touching)-eave+thickness,
                [dict(parameter='roof_eave_mm',value=eave,verified=False,source='local_annotation' if values else 'assumed_top_floor_span'),
                 dict(parameter='roof_thickness_mm',value=thickness,verified=False),dict(parameter='roof_pitch_interpolation',value='linear distance within source facets',verified=False)])
            parts=[]
            for triangle in triangulate(poly):
                if not poly.covers(triangle.representative_point()) or triangle.difference(poly).area>1:continue
                xy=list(triangle.exterior.coords)[:-1];tops=[z_at(x,y) for x,y in xy]
                parts.append(dict(vertices_mm=[[x+tx,y+ty,z-thickness] for (x,y),z in zip(xy,tops)]+[[x+tx,y+ty,z] for (x,y),z in zip(xy,tops)],
                    faces=[[2,1,0],[3,4,5],[0,1,4,3],[1,2,5,4],[2,0,3,5]]))
            if not parts:continue
            c['geometry_mesh_parts']=parts;c['predefined_type']='FREEFORM'
            c['extended_metadata'].update(ridge_annotations=[{k:v for k,v in r.items() if k not in ('line','source')} for r in touching],
                eave_mm=eave,eave_inferred=not bool(values),endpoint_snap_tolerance_mm=50.,verified=False)
            report['components'].append(c)
            report['consumed_paths'].extend(e['uid'] for e in contributors)
            report['decisions'].append(dict(component_id=c['component_id'],ridge_mm=[r['value_mm'] for r in touching],eave_mm=eave,eave_inferred=not bool(values),source_entity_ids=c['source_entity_ids']))
    report['consumed_paths']=sorted(set(report['consumed_paths']))
    return report

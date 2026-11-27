"""Per-floor source linework versus projections of the exported IFC meshes.

Coverage measures retained, readable CAD outlines, not recognition accuracy or
the completeness of proprietary objects that could not be decoded.
"""
import math
import re
from collections import defaultdict
from pathlib import Path
from PIL import Image, ImageDraw
from shapely import set_precision
from shapely.affinity import translate
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union
from .common import dump_json
from .interior import polygon_of, polygons
from .preview import font


def project_mesh(mesh):
    vertices=mesh['vertices_m'];triangles=[]
    for face in mesh['faces']:
        p=Polygon([[vertices[i][0]*1000,vertices[i][1]*1000] for i in face])
        if p.is_valid and p.area>.1:triangles.append(set_precision(p,.1))
    return unary_union(triangles)


def compare_source_ifc(drawing,components,furniture,meshes,metadata,out):
    from .architectural import architectural_category
    out=Path(out);out.mkdir(parents=True,exist_ok=True);metadata=metadata or {}
    levels=metadata.get('storeys') or [dict(label=sid,alignment={'translation_mm':[0,0]}) for sid in dict.fromkeys(c['storey_id'] for c in components)]
    regions={r['region_id']:r for r in metadata.get('available_regions',[]) if r.get('boundary_mm')}
    objects={c['component_id']:c for c in [*components,*furniture.get('items',[])]}
    inserts={tuple([*e.get('block_path',[]),e['entity_id']]):e for e in drawing['entities'] if e['type']=='INSERT'}
    by_floor=defaultdict(list)
    for mesh in meshes:
        c=objects.get(mesh.get('component_id'))
        if c:by_floor[c['storey_id']].append(mesh)
    report=dict(version='source-ifc-overlay-v1',floors=[],note='Readable CAD outlines compared with actual exported IFC mesh projections. Not an independent accuracy score; unreadable CAD objects and unknown semantics are outside coverage.',
        source_recovery_unresolved=drawing.get('custom_object_recovery',{}).get('unrecovered_count'))
    for index,level in enumerate(levels):
        sid=level['label'];tx,ty=level.get('alignment',{}).get('translation_mm',[0,0])
        region=regions.get(level.get('region_id'));scope=Polygon(region['boundary_mm']) if region else None
        if scope is None and len(levels)>1 and not any(e.get('storey_id')==sid for e in drawing['entities']):continue
        source=[];outlines=defaultdict(list);source_ids=defaultdict(list);native_openings=[];cutout_count=0;excluded_family_count=0
        for e in drawing['entities']:
            native=e.get('native_component',{})
            if native.get('category') not in ('door','window','unknown') or not native.get('footprint_mm'):continue
            if e.get('storey_id') and e['storey_id']!=sid:continue
            if scope is not None and not scope.covers(Point(native['footprint_mm'][0])):continue
            q=Polygon(native['footprint_mm'])
            if q.is_valid:native_openings.append((q,native))
        for e in drawing['entities']:
            if e.get('storey_id') and e['storey_id']!=sid:continue
            pts=e.get('curve_points_mm') or e.get('points_mm',[])
            if len(pts)<2 or e['type'] in ('TEXT','MTEXT','DIMENSION','INSERT') or e.get('status')=='parse_error':continue
            if scope is not None and not scope.covers(Point(pts[0][:2])):continue
            if any(k in e['layer'].upper() for k in ('TTLB','BORDER','图框')):continue
            xy=[[p[0]+tx,p[1]+ty] for p in pts]
            if e.get('closed') and xy[0]!=xy[-1]:xy.append(xy[0])
            source.append(xy)
            category=e.get('native_component',{}).get('category') or architectural_category(e['layer'])
            ancestors=[inserts.get(tuple(e.get('block_path',[])[:i])) for i in range(1,len(e.get('block_path',[]))+1)]
            if any(a and re.search(r'TTLB|ANNO|DIM|图框|标注|图例|家具|FURN',a['layer'],re.I) for a in ancestors):continue
            if re.search(r'家具|FURN|DESK|TABLE|CABINET',e['layer'],re.I):
                excluded_family_count+=1;continue
            if category not in ('wall','column','door','window'):continue
            if not (e.get('closed') or math.dist(xy[0],xy[-1])<1):continue
            # Closed two-point/zero-length CAD entities are linework, not
            # polygon evidence. They must not abort the entire floor report.
            if len({tuple(p) for p in xy})<3:continue
            poly=Polygon(xy,e.get('footprint_holes_mm',[]))
            if poly.is_valid and poly.area>1:
                native=e.get('native_component',{})
                if category=='wall' and native:
                    raw_wall=Polygon(native['footprint_mm']);cuts=[q for q,n in native_openings if n.get('z_mm',0)<=native.get('z_mm',0)+1 and
                        n.get('z_mm',0)+n.get('height_mm',0)>=native.get('z_mm',0)+native.get('height_mm',0)-1 and raw_wall.intersection(q).area>1]
                    if cuts:poly=poly.difference(translate(unary_union(cuts),tx,ty));cutout_count+=len(cuts)
                outlines[category].append(poly);source_ids[category].append(e['uid'])
        actual=defaultdict(list)
        for mesh in by_floor[sid]:
            projected=project_mesh(mesh)
            if not projected.is_empty:actual[mesh['category']].append(projected)
        stats=[]
        for category,ps in outlines.items():
            cad=unary_union(ps);model=unary_union(actual[category]);missing=cad.difference(model.buffer(2.))
            stats.append(dict(category=category,source_entity_paths=source_ids[category],readable_source_area_m2=cad.area/1e6,
                uncovered_readable_source_area_m2=missing.area/1e6,readable_outline_coverage=1-missing.area/cad.area if cad.area>0 else None,
                tolerance_mm=2.,not_recognition_accuracy=True))
        points=[p for line in source for p in line]
        if not points:continue
        xmin=min(p[0] for p in points);xmax=max(p[0] for p in points);ymin=min(p[1] for p in points);ymax=max(p[1] for p in points)
        scale=min(2240/max(xmax-xmin,1),1120/max(ymax-ymin,1))
        xy=lambda p:(60+(p[0]-xmin)*scale,100+(ymax-p[1])*scale)
        im=Image.new('RGB',(2360,1340),'white');pen=ImageDraw.Draw(im)
        pen.text((35,20),sid+'  原始 CAD / 实际 IFC 俯视投影',font=font(30),fill='#243746')
        for line in source:pen.line([xy(p) for p in line],fill='#afb5bb',width=1)
        colors={'wall':'#167ead','column':'#167ead','door':'#e29328','window':'#18a388','furniture':'#9a5bb5'}
        for category,ps in actual.items():
            if category not in colors:continue
            for p in polygons(unary_union(ps)):
                pen.line([xy(v) for v in p.exterior.coords],fill=colors[category],width=2)
                for ring in p.interiors:pen.line([xy(v) for v in ring.coords],fill=colors[category],width=2)
        pen.text((35,1250),'灰：原始线条   蓝：IFC墙柱   橙：IFC门   绿：IFC窗   紫：IFC家具/洁具',font=font(25),fill='#33485c')
        pen.text((35,1292),'仅核对可读取的原图几何；叠合率不是识别准确率，未恢复对象不计入。',font=font(21),fill='#5c6872')
        filename=f'source-ifc-floor-{index+1}.png';im.save(out/filename)
        report['floors'].append(dict(storey_id=sid,elevation_mm=level.get('elevation_mm'),height_mm=level.get('height_mm'),
            elevation_inferred=level.get('elevation_inferred',False),image=filename,source_line_count=len(source),exported_mesh_count=len(by_floor[sid]),outline_checks=stats,
            source_full_height_cutout_count=cutout_count,excluded_nonbuilding_family_count=excluded_family_count))
    dump_json(out/'source-ifc-comparison.json',report)
    return report

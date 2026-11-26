"""Read DXF only. Preserve original handles, block paths and transformations."""
from __future__ import annotations
import math
from pathlib import Path
import ezdxf
from ezdxf import units
from ezdxf.math import Matrix44


class DrawingError(ValueError):
    def __init__(self,message,code=None):
        super().__init__(message)
        self.code=code


def parse_dxf(path, unit_override=None,recover_errors=False):
    path = Path(path)
    if path.suffix.lower() != '.dxf':
        reason = ('DWG needs explicit conversion to DXF (e.g. ODA File Converter); renaming is invalid.'
                  if path.suffix.lower() == '.dwg' else 'Only DXF is supported for modeling in v0.1; convert DWG/PDF explicitly.')
        raise DrawingError(reason)
    if not path.is_file() or path.stat().st_size == 0:
        raise DrawingError('Input is missing or empty.')
    recovery_note=[]
    try:
        try:doc = ezdxf.readfile(path)
        except Exception:
            if not recover_errors:raise
            from ezdxf import recover
            doc,auditor=recover.readfile(path)
            recovery_note=[f'DXF_RECOVERED: fixes={len(auditor.fixes)}, remaining_errors={len(auditor.errors)}; source file preserved.']
    except Exception as exc:
        raise DrawingError(f'Invalid DXF: {type(exc).__name__}') from exc
    source_units = int(doc.units)
    if unit_override is not None and unit_override not in ('mm','cm','m'):
        raise DrawingError(f'Unsupported unit override {unit_override}')
    unit_code = {'mm': units.MM, 'm': units.M, 'cm': units.CM}.get(unit_override, source_units)
    assumptions=[]
    if unit_code == 0:
        unit_code=units.MM
        assumptions=[dict(source_file=path.name,assumed_unit='mm',reason='missing_declaration',verified=False)]
    try:
        scale = float(units.conversion_factor(unit_code, units.MM))
    except Exception as exc:
        raise DrawingError(f'Unsupported unit code {unit_code}') from exc
    records, warnings = [], list(recovery_note)
    if assumptions:warnings.append('UNIT_ASSUMED_MM: source has no declared units; processing assumes millimetres, unverified.')

    def walk(entity, matrix, block_path=(), inherited_layer='0', stack=()):
        kind = entity.dxftype()
        handle = entity.dxf.get('handle', '?')
        layer = entity.dxf.get('layer', '0')
        if layer == '0' and block_path:
            layer = inherited_layer
        uid = '/'.join((*block_path, handle))
        if kind == 'INSERT':
            name = entity.dxf.name
            records.append(dict(uid=uid, type=kind, entity_id=handle, layer=layer,
                                block_path=list(block_path), block_name=name,
                                block_names=list(stack),source_file=path.name,unit_scale_to_mm=scale,
                                points_mm=[[float(v)*scale for v in matrix.transform(entity.dxf.insert)]],
                                raw_insert=list(entity.dxf.insert), matrix=list(matrix),
                                insert_matrix=list(entity.matrix44())))
            if name in stack or len(stack) > 24:
                warnings.append(f'{uid}: cyclic/deep block skipped')
                return
            if entity.mcount > 1:
                if recover_errors:
                    from itertools import islice
                    for index,insert in enumerate(islice(entity.multi_insert(),4096)):
                        insert.dxf.handle=handle # virtual INSERT retains its source array handle
                        walk(insert,matrix,(*block_path,f'array{index}'),layer,stack)
                    if entity.mcount>4096:warnings.append(f'{uid}: array limited to 4096 instances')
                else:warnings.append(f'{uid}: MINSERT array unsupported; geometry skipped')
                return
            block = doc.blocks.get(name)
            if block is None:
                warnings.append(f'{uid}: missing block definition')
                return
            # Row-vector matrices: local block -> INSERT -> parent/global.
            combined = entity.matrix44() @ matrix
            for child in block:
                walk(child, combined, (*block_path, handle), layer, (*stack, name))
            for attribute in entity.attribs:
                walk(attribute, matrix, (*block_path, handle), layer, stack)
            return
        rec = dict(uid=uid, type=kind, entity_id=handle, layer=layer,
                   block_path=list(block_path),block_names=list(stack), matrix=list(matrix),
                   source_file=path.name, source_unit_code=source_units,
                   unit_scale_to_mm=scale, unit_override=unit_override,
                   unit_assumption='mm' if assumptions else None)
        if kind=='HATCH' and recover_errors:
            try:
                from ezdxf.path import from_hatch
                from itertools import islice
                from shapely.geometry import Polygon
                filled=Polygon()
                for boundary in islice(from_hatch(entity),512):
                    samples=list(islice(boundary.transform(matrix).flattening(distance=max(.5/scale,1e-6)),8192))
                    poly=Polygon([(p.x*scale,p.y*scale) for p in samples])
                    if poly.is_valid and not poly.is_empty:filled=filled.symmetric_difference(poly)
                polys=[filled] if filled.geom_type=='Polygon' else list(getattr(filled,'geoms',[]))
                for index,poly in enumerate(polys):
                    if poly.geom_type!='Polygon' or poly.is_empty:continue
                    points=[[x,y,0.] for x,y in poly.exterior.coords[:-1]]
                    records.append({**rec,'uid':f'{uid}:hatch{index}','type':'LWPOLYLINE','closed':True,'curved':False,
                        'points_mm':points,'raw_points':[],'footprint_holes_mm':[[list(p) for p in ring.coords[:-1]] for ring in poly.interiors],
                        'status':'sampled_hatch_boundary','geometry_source_type':'CAD_HATCH_BOUNDARY'})
                return
            except Exception as exc:warnings.append(f'{uid}: hatch boundary recovery failed ({type(exc).__name__})')
        try:
            raw_points, points = [], []
            transformed = entity.copy()
            if not matrix.is_cartesian or matrix != Matrix44():
                transformed.transform(matrix)
            if kind in ('LWPOLYLINE', 'POLYLINE'):
                if kind == 'LWPOLYLINE':
                    raw_points = [list(p) for p in entity.vertices_in_wcs()]
                    points = [list(p) for p in transformed.vertices_in_wcs()]
                    rec['closed'] = bool(entity.closed)
                    rec['curved'] = bool(entity.has_arc)
                else:
                    raw_points = [list(p) for p in entity.points_in_wcs()]
                    points = [list(p) for p in transformed.points_in_wcs()]
                    rec['closed'] = bool(entity.is_closed)
                    rec['curved'] = any(abs(v.dxf.bulge) > 1e-12 for v in entity.vertices)
            elif kind == 'LINE':
                raw_points = [list(entity.dxf.start), list(entity.dxf.end)]
                points = [list(transformed.dxf.start), list(transformed.dxf.end)]
            elif kind in ('3DFACE','SOLID','TRACE') and recover_errors:
                raw_points=[list(p) for p in entity.wcs_vertices()]
                points=[list(matrix.transform(p)) for p in entity.wcs_vertices()]
                rec['closed']=True
            elif kind in ('TEXT', 'MTEXT', 'ATTRIB'):
                rec['text'] = entity.plain_text() if kind == 'MTEXT' else entity.dxf.text
                raw_points = [list(entity.dxf.insert)]
                points = [list(transformed.dxf.insert)]
            elif kind in ('ARC', 'CIRCLE'):
                raw_points = [list(entity.ocs().to_wcs(entity.dxf.center))]
                points = [list(transformed.ocs().to_wcs(transformed.dxf.center))]
                rec['radius_mm'] = float(transformed.dxf.radius) * scale
                if kind == 'ARC':
                    rec.update(start_angle=transformed.dxf.start_angle, end_angle=transformed.dxf.end_angle)
                start=float(transformed.dxf.start_angle) if kind=='ARC' else 0.
                span=(float(transformed.dxf.end_angle)-start)%360 if kind=='ARC' else 360.
                count=max(2,math.ceil(span/5))
                rec['curve_points_mm']=[[float(v)*scale for v in p] for p in transformed.vertices(start+span*i/count for i in range(count+1))]
            elif kind == 'DIMENSION':
                rec['measurement'] = entity.get_measurement()
                if hasattr(rec['measurement'], '__iter__'):
                    rec['measurement'] = list(rec['measurement'])
                rec['override_text'] = entity.dxf.get('text', '')
            else:
                rec['status'] = 'retained_unsupported'
            rec['raw_points'] = raw_points
            rec['points_mm'] = [[float(v) * scale for v in p] for p in points]
            if recover_errors and (kind in ('SPLINE','ELLIPSE') or rec.get('curved')):
                from ezdxf.path import make_path
                from itertools import islice
                curve=make_path(entity).transform(matrix)
                samples=list(islice(curve.flattening(distance=max(.5/scale,1e-6)),8193))
                if len(samples)>8192:samples=samples[:8192];warnings.append(f'{uid}: curve sampling limited to 8192 points')
                rec['curve_points_mm']=[[float(v)*scale for v in p] for p in samples]
                rec['closed']=bool(curve.is_closed)
                if not rec['points_mm']:rec['points_mm']=rec['curve_points_mm']
                rec['status']='sampled_source_curve'
            if any(not math.isfinite(v) for p in rec['points_mm'] for v in p):
                raise ValueError('nonfinite coordinates')
        except Exception as exc:
            if recover_errors and kind in ('ARC','CIRCLE','ELLIPSE','SPLINE','LWPOLYLINE','POLYLINE'):
                try:
                    from ezdxf.path import make_path
                    from itertools import islice
                    curve=make_path(entity).transform(matrix)
                    samples=list(islice(curve.flattening(distance=max(.5/scale,1e-6)),8192))
                    rec.update(curve_points_mm=[[float(v)*scale for v in p] for p in samples],
                        points_mm=[[float(v)*scale for v in p] for p in samples],closed=bool(curve.is_closed),
                        status='sampled_source_curve',curved=True)
                    records.append(rec);return
                except Exception:pass
            rec['status'] = 'parse_error'
            rec['error'] = type(exc).__name__
            warnings.append(f'{uid}: {kind} parse failed ({type(exc).__name__})')
        records.append(rec)

    layout=doc.modelspace()
    if recover_errors and not len(layout):
        alternatives=[l for l in doc.layouts if l.name!='Model' and len(l)]
        if alternatives:
            layout=max(alternatives,key=len);warnings.append(f'PAPERSPACE_IMPORTED: {layout.name}; modelspace was empty.')
    for entity in layout:
        walk(entity, Matrix44())
    synthetic = any('SYNTHETIC' in r.get('text', '').upper() for r in records)
    outline_fixture=any('合成演示' in r.get('text','') or 'SYNTHETIC_ARCHITECTURE' in r.get('text','').upper() for r in records)
    return dict(source_file=path.name, dataset_kind='synthetic_outline_dev' if outline_fixture else ('synthetic_dev' if synthetic else 'user_supplied_unverified'),
                source_unit_code=source_units, unit_override=unit_override, unit_scale_to_mm=scale,
                effective_unit_code=unit_code,unit_assumptions=assumptions,
                entities=records, warnings=warnings)

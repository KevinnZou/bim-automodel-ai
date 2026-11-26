"""Evidence-preserving multi-sheet, DWG-converter and vector-PDF import."""
from __future__ import annotations
import math
import os
from pathlib import Path
import shutil
import tempfile
import yaml
import ezdxf
from .cad import parse_dxf,DrawingError
from .common import dump_json,sha256


def parse_pdf(path,calibration=None):
    import pymupdf as fitz
    path=Path(path)
    if not calibration:
        raise DrawingError('PDF needs verified two-point calibration in case.yaml; page scale is not assumed. Scanned PDF/OCR is unsupported.')
    document=fitz.open(path)
    page_index=int(calibration.get('page',1))-1
    if page_index<0 or page_index>=len(document):raise DrawingError('PDF calibration page out of range')
    page=document[page_index]
    a,b=calibration['point1_pt'],calibration['point2_pt']
    distance=float(calibration['distance_mm'])
    length=math.dist(a,b)
    if length<=0 or not math.isfinite(distance) or distance<=0:raise DrawingError('Invalid PDF calibration')
    required=str(calibration.get('evidence_text','')).strip()
    text=page.get_text()
    if not required or required not in text or not __import__('re').search(r'(?<!\d)'+__import__('re').escape(f'{distance:g}')+r'(?!\d)',required):
        raise DrawingError('Calibration must cite existing dimension text containing the stated millimetre distance')
    factor=distance/length
    records=[]
    def pt(p):return [float(p[0])*factor,-float(p[1])*factor,0.]
    for index,path_data in enumerate(page.get_drawings()):
        for j,item in enumerate(path_data['items']):
            handle=f'pdf:p{page_index+1}:path{index}:item{j}'
            points=[]
            if item[0]=='re':
                rect=item[1]
                points=[rect.tl,rect.tr,rect.br,rect.bl]
            elif item[0]=='qu':
                quad=item[1];points=[quad.ul,quad.ur,quad.lr,quad.ll]
            elif item[0]=='l':points=[item[1],item[2]]
            else:continue
            records.append(dict(uid=handle,entity_id=handle,type='LWPOLYLINE' if len(points)==4 else 'LINE',
                closed=len(points)==4,curved=False,layer=path_data.get('layer') or 'PDF_VECTOR',
                source_file=path.name,block_path=[],raw_points=[[p.x,p.y] for p in points],
                points_mm=[pt(p) for p in points],status='parsed',geometry_source_type='DERIVED',
                calibration={'source_file':path.name,**calibration,'mm_per_pt':factor}))
    # Extract individual spans; no OCR and no invented text.
    for bi,block in enumerate(page.get_text('dict')['blocks']):
        for li,line in enumerate(block.get('lines',[])):
            for si,span in enumerate(line['spans']):
                handle=f'pdf:p{page_index+1}:text{bi}:{li}:{si}'
                records.append(dict(uid=handle,entity_id=handle,type='TEXT',layer='PDF_TEXT',source_file=path.name,
                    block_path=[],text=span['text'],raw_points=[list(span['origin'])],points_mm=[pt(span['origin'])],status='parsed'))
    if not any(r['type'] in ('LINE','LWPOLYLINE') for r in records):raise DrawingError('PDF has no supported vector paths; scanned PDFs are not modeled')
    return dict(source_file=path.name,entities=records,source_unit_code='PDF_POINT',unit_scale_to_mm=factor,
        unit_override=None,dataset_kind='synthetic_dev' if 'SYNTHETIC' in text.upper() else 'user_supplied_unverified',
        calibration=calibration,warnings=['PDF uses an explicit local coordinate frame: X right, Y up. Only the calibrated page is imported.'])


def converter_status():
    # Retained for callers checking ODA specifically.
    from .dwg import oda_available
    return oda_available()


def parse_source(path,unit_override=None,calibration=None,work_dir=None,classroom=False):
    path=Path(path)
    if path.suffix.lower()=='.pdf':
        if classroom and not calibration:
            from .pdf_auto import parse_pdf_auto
            return parse_pdf_auto(path)
        return parse_pdf(path,calibration)
    if path.suffix.lower()=='.dwg':
        from .dwg import convert_dwg
        converted=Path(work_dir or tempfile.mkdtemp())/'converted'/f'{path.stem}.dxf'
        conversion=convert_dwg(path,converted,resilient=True) if classroom else convert_dwg(path,converted)
        result=parse_dxf(converted,unit_override,recover_errors=classroom)
        if any(name.startswith('TCH_') for name in conversion.get('skipped_custom_classes',{})):
            from .dwg import libredwg_executable
            from .tianzheng import recover_dwg
            reader=Path(libredwg_executable()).with_name('dwgread')
            try:
                if not reader.is_file():raise ValueError('dwgread is unavailable')
                recovery=recover_dwg(path,result,converted.parent,reader,extended=True) if classroom else recover_dwg(path,result,converted.parent,reader)
                conversion['custom_object_recovery']={k:v for k,v in recovery.items() if k!='objects'}
                result['warnings'].append(f'CUSTOM_RECOVERY_EXPERIMENTAL: recovered {recovery["recovered_count"]} native custom entities; verify against enabled CAD.')
            except Exception as exc:
                conversion['custom_object_recovery']={'status':'failed','error_type':type(exc).__name__}
                result['warnings'].append('CUSTOM_RECOVERY_FAILED: conversion is incomplete; see custom object inventory.')
        for assumption in result['unit_assumptions']:assumption['source_file']=path.name
        if result['unit_assumptions']:
            from .preview import render_source_preview
            try:
                preview_source=converted.parent/'custom-blocks-recovered.dxf' if (converted.parent/'custom-blocks-recovered.dxf').is_file() else converted
                recovered=[e for e in result['entities'] if e.get('adapter_version')]
                if recovered:
                    document=ezdxf.readfile(preview_source)
                    space=document.modelspace()
                    for e in recovered:
                        if e['type']=='LWPOLYLINE':space.add_lwpolyline([p[:2] for p in e['raw_points']],close=True,dxfattribs={'layer':e['layer']})
                        elif e.get('text'):space.add_text(e['text'],dxfattribs={'insert':e['raw_points'][0],'height':180,'layer':e['layer']})
                    preview_source=converted.parent/'recovered-preview.dxf';document.saveas(preview_source)
                    conversion['preview_basis']='converted DXF plus experimentally recovered source custom geometry; omitted classes listed separately'
                render_source_preview(preview_source,converted.parent)
                conversion['preview_status']='success'
            except Exception as preview_error:
                conversion['preview_status']='failed'
                conversion['preview_error_type']=type(preview_error).__name__
        conversion['unit_assumptions']=result['unit_assumptions']
        dump_json(converted.parent/'conversion.json',conversion)
        result['conversion']=conversion
        result['warnings'].extend(conversion.get('warnings',[]))
        result['converted_source']=str(converted)
        result['original_source_file']=path.name
        for r in result['entities']:r['source_file']=path.name;r['converted_source_file']=converted.name
        result['source_file']=path.name
        return result
    return parse_dxf(path,unit_override,recover_errors=classroom)


def import_case(source,input_dir,unit_override=None,classroom=False):
    source=Path(source)
    input_dir=Path(input_dir);input_dir.mkdir(parents=True,exist_ok=True)
    if source.suffix.lower() == '.zip':
        import zipfile
        shutil.copy2(source,input_dir/source.name)
        with tempfile.TemporaryDirectory(prefix='cad_case_') as temp:
            temp=Path(temp)
            with zipfile.ZipFile(source) as archive:
                if len(archive.infolist())>500 or sum(i.file_size for i in archive.infolist())>200*1024*1024:
                    raise DrawingError('Case archive exceeds 500 files or 200MB uncompressed')
                for item in archive.infolist():
                    target=(temp/item.filename).resolve()
                    if not target.is_relative_to(temp.resolve()) or (item.external_attr>>16)&0o170000==0o120000:
                        raise DrawingError('Archive contains an invalid path or symlink')
                archive.extractall(temp)
            manifests=[*temp.rglob('case.yaml'),*temp.rglob('case.yml')]
            if len(manifests)!=1:raise DrawingError('Upload one case.zip containing exactly one case.yaml and its referenced sheets')
            result=import_case(manifests[0],input_dir,unit_override,classroom=classroom)
            result['archive_source_file']=source.name
            return result
    if source.suffix.lower() not in ('.yaml','.yml'):

        shutil.copy2(source,input_dir/source.name)
        return parse_source(input_dir/source.name,unit_override,work_dir=input_dir,classroom=classroom)
    spec=yaml.safe_load(source.read_text(encoding='utf-8'))
    if not isinstance(spec,dict) or not spec.get('sheets'):raise DrawingError('case.yaml requires a nonempty sheets array')
    shutil.copy2(source,input_dir/source.name)
    plans=[s for s in spec['sheets'] if s.get('role','plan')=='plan']
    unaligned=len(plans)>1 and not all(s.get('alignment_verified') is True and s.get('alignment_evidence') for s in plans)
    if unaligned and not classroom:
        raise DrawingError('Multiple geometry sheets require explicit verified alignment and evidence for every plan; no alignment is guessed.')
    entities,warnings,sheets,assumptions=[],[],[],[]
    for i,entry in enumerate(spec['sheets']):
        rel=Path(entry['file'])
        path=(source.parent/rel).resolve()
        if not path.is_relative_to(source.parent.resolve()):raise DrawingError('Sheet path must remain inside the case directory')
        if entry.get('role','plan') not in ('plan','schedule','elevation','section','notes'):raise DrawingError('Unsupported sheet role')
        target=input_dir/rel
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(path,target)
        d=parse_source(target,entry.get('units',unit_override),entry.get('pdf_calibration'),input_dir/f'conversion_{i}',classroom=classroom)
        assumptions.extend({**a,'source_file':rel.as_posix()} for a in d.get('unit_assumptions',[]))
        transform=entry.get('transform_mm',{})
        angle=math.radians(float(transform.get('rotation_deg',0)))
        tx,ty=transform.get('translation',[0,0])
        if not all(math.isfinite(float(v)) for v in (angle,tx,ty)):raise DrawingError('Nonfinite alignment transform')
        prefix=f'sheet{i+1}'
        for r in d['entities']:
            if entry.get('role','plan')!='plan' and not (r.get('text') or r['type']=='DIMENSION'):continue
            r['source_file']=rel.as_posix()
            r['raw_entity_id']=r['entity_id']
            r['entity_id']=f'{prefix}:{r["entity_id"]}'
            r['uid']=f'{prefix}/{r["uid"]}'
            r['block_path']=[f'{prefix}:{h}' for h in r.get('block_path',[])]
            r['sheet_points_mm']=r.get('points_mm',[])
            r['points_mm']=[[x*math.cos(angle)-y*math.sin(angle)+tx,x*math.sin(angle)+y*math.cos(angle)+ty,z] for x,y,z in r.get('points_mm',[])]
            if r.get('curve_points_mm'):
                r['curve_points_mm']=[[x*math.cos(angle)-y*math.sin(angle)+tx,x*math.sin(angle)+y*math.cos(angle)+ty,z] for x,y,z in r['curve_points_mm']]
            r['alignment_evidence']=entry.get('alignment_evidence')
            r['storey_id']=entry.get('storey_id',f'独立图幅 {i+1}' if unaligned and entry.get('role','plan')=='plan' else spec.get('storey_id','UNASSIGNED'))
            r['sheet_role']=entry.get('role','plan')
            entities.append(r)
        sheets.append(dict(file=rel.as_posix(),sha256=sha256(path),role=entry.get('role','plan'),dataset_kind=d['dataset_kind'],calibration=d.get('calibration'),transform_mm=transform))
        warnings.extend(d['warnings'])
    if unaligned:warnings.append('MULTIPLAN_UNALIGNED: source plans retained as independent storeys at source coordinates; no building alignment claimed.')
    return dict(source_file=source.name,case_id=spec.get('case_id'),entities=entities,sheets=sheets,independent_plans=unaligned,
        unit_scale_to_mm=1.,source_unit_code='PER_SHEET',unit_override=unit_override,
        unit_assumptions=assumptions,
        dataset_kind='synthetic_dev' if any(s['dataset_kind']=='synthetic_dev' for s in sheets) else 'user_supplied_unverified',warnings=warnings)


def discover_inputs(root):
    root=Path(root)
    manifests=sorted([*root.rglob('case.yaml'),*root.rglob('case.yml')])
    return [*manifests,*sorted(p for p in root.rglob('*') if p.suffix.lower() in ('.dxf','.dwg','.pdf') and
           not any(p.is_relative_to(m.parent) for m in manifests))]


def identify_case_id(source):
    source=Path(source)
    fallback=source.parent.name if source.stem.lower() in ('case','plan','drawing') else source.stem
    try:
        if source.suffix.lower() in ('.yaml','.yml'):
            data=yaml.safe_load(source.read_text(encoding='utf-8'))
        elif source.suffix.lower()=='.zip':
            import zipfile
            with zipfile.ZipFile(source) as archive:
                names=[i for i in archive.infolist() if Path(i.filename).name in ('case.yaml','case.yml')]
                if len(names)!=1 or names[0].file_size>1_000_000:return fallback
                data=yaml.safe_load(archive.read(names[0]))
        else:return fallback
        return str(data.get('case_id',fallback)) if isinstance(data,dict) else fallback
    except (OSError,ValueError,KeyError,yaml.YAMLError):return fallback

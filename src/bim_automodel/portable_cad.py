"""Portable source DXF, with edit-sensitive provenance and parsed CAD attributes.

The snapshot contains source entities only, never predictions, IFC or reference
answers. Ordinary CAD viewers display the vectors. Our importer can also recover
source block ancestry, measured native heights and stairs without a DWG plugin.
Editing visible entities invalidates the snapshot and uses normal DXF parsing.
"""
import base64
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import zlib
import ezdxf
from ezdxf.lldxf.tagwriter import TagCollector
from shapely.geometry import Point,Polygon

KEY='BIM_SOURCE_ARCHIVE_V1'
MAX_BYTES=64*1024*1024
FIELDS=set('uid type entity_id layer block_path block_names block_name points_mm curve_points_mm closed curved text override_text measurement measurement_mm dimension_type radius_mm start_angle end_angle footprint_holes_mm native_component native_stair native_elevation custom_class custom_layout source_family adapter_version field_offsets geometry_source_type proxy_source_handle requires_review status source_type'.split())


def fingerprint(doc):
    digest=hashlib.sha256(str(int(doc.units)).encode())
    # Canonical tags include visible geometry/text/layers and block definitions.
    layouts=[doc.modelspace(),*sorted((b for b in doc.blocks if not b.name.startswith('*')),key=lambda b:b.name)]
    for layout in layouts:
        digest.update(layout.name.encode())
        for e in layout:
            collector=TagCollector(dxfversion=doc.dxfversion);e.export_dxf(collector)
            for tag in collector.tags:
                value=tag.value
                if not isinstance(value,(int,float,str,bytes)):
                    try:value=list(value)
                    except TypeError:value=str(value)
                if isinstance(value,bytes):value=value.hex()
                digest.update(json.dumps([tag.code,value],ensure_ascii=False,separators=(',',':')).encode())
    return digest.hexdigest()


def source_scope(drawing,region_ids=None,heading_id=None):
    rows=drawing['entities']
    if region_ids:
        from .architectural import plan_regions
        scopes=[Polygon(r['boundary_mm']).buffer(.5) for r in plan_regions(drawing) if r['region_id'] in region_ids]
        if len(scopes)!=len(region_ids):raise ValueError('Source plan scopes unavailable')
        selected=[e for e in rows if e.get('points_mm') and (e['entity_id']==heading_id or
                  any(all(s.covers(Point(p[:2])) for p in (e.get('curve_points_mm') or e['points_mm'])) for s in scopes))]
        ancestry={tuple(e.get('block_path',[])[:i]) for e in selected for i in range(1,len(e.get('block_path',[]))+1)}
        selected_ids={id(e) for e in selected}
        parents=[e for e in rows if e['type']=='INSERT' and tuple([*e.get('block_path',[]),e['entity_id']]) in ancestry and id(e) not in selected_ids]
        rows=[*selected,*parents]
    return [{k:deepcopy(v) for k,v in e.items() if k in FIELDS} for e in rows]


def export_source_dxf(drawing,path,*,source_hash,region_ids=None,heading_id=None,group_label=None):
    records=source_scope(drawing,region_ids,heading_id)
    doc=ezdxf.new('R2010');doc.units=4;doc.appids.new('BIM_ORIGIN')
    m=doc.modelspace();emitted=0;omitted=[]
    for e in records:
        layer=e['layer']
        if layer not in doc.layers:doc.layers.new(layer)
        attrs={'layer':layer};kind=e['type'];pts=e.get('curve_points_mm') or e.get('points_mm',[])
        if not pts or e.get('status')=='parse_error' or kind=='INSERT':continue
        try:
            if e.get('text'):
                obj=m.add_mtext(e['text'],dxfattribs={**attrs,'insert':pts[0],'char_height':180.})
            elif kind=='DIMENSION':
                if len(pts)<2:continue
                obj=m.add_lwpolyline([p[:2] for p in pts],dxfattribs=attrs)
                if e.get('measurement_mm') is not None:m.add_text(f'{e["measurement_mm"]:g}',dxfattribs={**attrs,'insert':pts[-1],'height':150.})
            elif len(pts)>=2:
                obj=m.add_lwpolyline([p[:2] for p in pts],close=bool(e.get('closed')),dxfattribs=attrs)
            elif e.get('native_stair'):obj=m.add_point(pts[0],dxfattribs=attrs)
            else:continue
            obj.set_xdata('BIM_ORIGIN',[(1000,e['uid'][:240])]);emitted+=1
        except Exception as exc:omitted.append(dict(uid=e['uid'],error_type=type(exc).__name__))
    # A write/read normalization makes hashes stable across the DXF round trip.
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);doc.saveas(path);doc=ezdxf.readfile(path)
    metadata=dict(format=KEY,version=1,source_file=drawing['source_file'],source_sha256=source_hash,
                  source_region_ids=region_ids or [],building_group=group_label,
                  unit_assumptions=drawing.get('unit_assumptions',[]),
                  custom_object_recovery={k:v for k,v in drawing.get('custom_object_recovery',{}).items() if k in ('source_class_counts','recovered_class_counts','failed_class_counts')},
                  warnings=['PORTABLE_SOURCE_DXF: parsed source geometry/attributes; curves use source sampling. Original DWG remains the authoritative source.'],
                  entities=records,geometry_fingerprint=fingerprint(doc))
    raw=json.dumps(metadata,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    if len(raw)>MAX_BYTES:raise ValueError('Portable source archive exceeds limit')
    encoded=base64.b64encode(zlib.compress(raw,9)).decode('ascii')
    doc.rootdict.add_xrecord(KEY).reset([(1,encoded[i:i+200]) for i in range(0,len(encoded),200)])
    doc.saveas(path)
    return dict(source_entities=len(records),visible_entities=emitted,omitted_visible_entities=omitted,
                source_sha256=source_hash,dxf_bytes=path.stat().st_size)


def read_source_archive(doc,path,unit_override=None):
    if KEY not in doc.rootdict:return None,None
    try:
        if unit_override not in (None,'mm'):raise ValueError('Unit override invalidates source snapshot')
        tags=doc.rootdict[KEY].tags
        if sum(len(t.value) for t in tags if t.code==1)>MAX_BYTES:raise ValueError('Oversized encoded source')
        data=base64.b64decode(''.join(t.value for t in tags if t.code==1),validate=True)
        decoder=zlib.decompressobj();raw=decoder.decompress(data,MAX_BYTES+1)
        if len(raw)>MAX_BYTES or not decoder.eof:raise ValueError('Oversized or truncated source archive')
        payload=json.loads(raw)
        if payload['version']!=1 or payload['geometry_fingerprint']!=fingerprint(doc):raise ValueError('Visible source drawing changed')
        rows=payload['entities']
        if not isinstance(rows,list) or not 1<=len(rows)<=100000:raise ValueError('Invalid source entity count')
        for e in rows:
            if not isinstance(e,dict) or not {'uid','entity_id','layer','type'}<=e.keys():raise ValueError('Invalid source entity')
            pts=e.get('points_mm',[])
            if any(len(p)!=3 or any(not isinstance(v,(int,float)) or not math.isfinite(v) for v in p) for p in pts):raise ValueError('Invalid source coordinates')
            e.update(source_file=Path(path).name,unit_scale_to_mm=1.,source_unit_code=4)
            if e.get('native_component'):
                n=e['native_component']
                if n['category'] not in ('wall','column','beam','slab','door','window','unknown','curtain_wall') or not all(isinstance(n[k],(int,float)) and math.isfinite(n[k]) for k in ('x_mm','y_mm','z_mm','length_mm','width_mm','height_mm','rotation_deg')):raise ValueError('Invalid source component')
                if n['height_mm']<=0 or not Polygon(n['footprint_mm']).is_valid:raise ValueError('Invalid source profile')
        original=payload['source_file'];payload.pop('entities');payload.pop('geometry_fingerprint')
        return dict(source_file=Path(path).name,dataset_kind='user_supplied_unverified',entities=rows,
                    source_unit_code=4,effective_unit_code=4,unit_scale_to_mm=1.,unit_override=unit_override,
                    unit_assumptions=payload.get('unit_assumptions',[]),warnings=payload['warnings'],
                    custom_object_recovery=payload.get('custom_object_recovery',{}),portable_source=payload,
                    original_source_file=original),None
    except Exception as exc:
        return None,f'PORTABLE_SOURCE_INVALIDATED: {type(exc).__name__}; using current DXF vectors without archived native attributes.'

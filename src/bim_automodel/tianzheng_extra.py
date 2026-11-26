"""Experimental source-field extensions; no model-generated coordinates."""
from collections import Counter
import hashlib,math,struct
from pathlib import Path
from shapely.geometry import Polygon
from .tianzheng import Bits,_finite,_decode_wall
from .recognition import rectangle
import re


def decode_elevation(hex_data):
    bits=Bits(hex_data,216);point=[bits.rd(),bits.rd(),0.]
    text=bits.text_after('TDBXDATAMAP_BLOCK_END_')
    if not _finite(point) or not re.fullmatch(r'[+±-]?\d+(?:\.\d+)?(?:&[^\x00-\x1f]{1,40})?',text):
        raise ValueError('Unsupported source elevation symbol')
    return dict(anchor_mm=point,display_text=text,field_offsets={'anchor_xy':216},layout='tch-elevation-v6@216',unit_verified=False)


def decode_stair(hex_data):
    bits=Bits(hex_data,182);fields={};values=[]
    for name in ('x','y','z','angle','riser_mm','tread_mm','flight_width_mm','landing_mm'):
        fields[name]=bits.offset;values.append(bits.bd())
    x,y,z,angle,riser,tread,width,landing=values
    if not (_finite(values) and abs(z)<100000 and abs(angle)<=2*math.pi+.001 and 60<=riser<=250 and 150<=tread<=500 and 500<=width<=4000 and 500<=landing<=5000):
        raise ValueError('Unsupported source stair layout')
    return dict(insert_mm=[x,y,z],rotation_deg=math.degrees(angle),riser_mm=riser,tread_mm=tread,
        flight_width_mm=width,landing_mm=landing,
        field_offsets=fields,layout='tch-v6-double-flight-stair@182',verified=False)


def _dd(bits,default):
    flag=bits.integer(2);data=bytearray(struct.pack('<d',default))
    if flag==0:return default
    if flag==3:return bits.rd()
    if flag==1:data[:4]=bits.raw(4)
    else:data[4:6]=bits.raw(2);data[:4]=bits.raw(4)
    return struct.unpack('<d',data)[0]


def decode_block(hex_data):
    b=Bits(hex_data);point=[b.bd() for _ in range(3)];scale_offset=b.offset;flag=b.integer(2)
    if flag==3:scales=[1.,1.,1.]
    elif flag==2:scales=[b.rd()]*3
    elif flag==1:scales=[1.,_dd(b,1.),_dd(b,1.)]
    else:
        x=b.rd();scales=[x,_dd(b,x),_dd(b,x)]
    angle_offset=b.offset;angle=b.bd()
    if not (_finite([*point,*scales,angle]) and all(.001<=abs(s)<=1000 for s in scales) and abs(angle)<=2*math.pi+.001):
        raise ValueError('Unsupported source block transform')
    return dict(insert=point,xscale=scales[0],yscale=scales[1],zscale=scales[2],rotation=math.degrees(angle),field_offsets={'point':0,'scale':scale_offset,'rotation':angle_offset})


def recover_extra_objects(payload,source_name,scale,already):
    classes={c['number']:c['dxfname'] for c in payload.get('CLASSES',[])}
    layers={o['handle'][-1]:o['name'] for o in payload['OBJECTS'] if o.get('object')=='LAYER'}
    records=[];inventory={}
    for obj in payload['OBJECTS']:
        kind=classes.get(obj.get('type'));handle=f'{obj["handle"][-1]:X}'
        if handle in already or obj.get('entmode')!=2 or kind not in ('TCH_RECTSTAIR','TCH_WALL','TCH_CURTAIN_WALL','TCH_ELEVATION'):continue
        raw=obj.get('unknown_bits','')
        if not raw.startswith('06000000000000'):continue
        try:
            record=dict(uid=f'tch/{handle}',entity_id=handle,layer=layers.get(obj['layer'][-1],'0'),source_file=source_name,
                block_path=[],custom_class=kind,adapter_version='tch-extended-v1',geometry_source_type='CUSTOM_OBJECT',requires_review=True,
                status='recovered_experimental',custom_payload_sha256=hashlib.sha256(bytes.fromhex(raw)).hexdigest())
            if kind=='TCH_ELEVATION':
                elevation=decode_elevation(raw);point=[v*scale for v in elevation['anchor_mm']]
                record.update(type='TEXT',text='标高 '+elevation['display_text'].replace('&',' '),points_mm=[point],raw_points=[elevation['anchor_mm']],
                    native_elevation=elevation,custom_layout=elevation['layout'],field_offsets=elevation['field_offsets'])
            elif kind=='TCH_RECTSTAIR':
                stair=decode_stair(raw)
                stair['insert_mm']=[v*scale for v in stair['insert_mm']]
                for key in ('riser_mm','tread_mm','flight_width_mm','landing_mm'):stair[key]*=scale
                record.update(type='POINT',points_mm=[stair['insert_mm']],native_stair=stair,custom_layout=stair['layout'],field_offsets=stair['field_offsets'])
            else:
                decoded=_decode_wall(raw,allow_curves=True,curtain=kind=='TCH_CURTAIN_WALL');pts=decoded['points']
                poly=Polygon([p[:2] for p in pts]);geometry=rectangle(pts)
                if geometry is None:
                    a,b,c,d=poly.bounds
                    geometry=dict(footprint_kind='polygon',footprint_mm=[list(p) for p in poly.exterior.coords[:-1]],footprint_holes_mm=[],x_mm=a,y_mm=b,length_mm=c-a,width_mm=d-b,rotation_deg=0.)
                native={**geometry,'height_mm':decoded['height'],'z_mm':decoded['z'],'category':'curtain_wall' if kind=='TCH_CURTAIN_WALL' else 'wall'}
                for key in ('x_mm','y_mm','length_mm','width_mm','height_mm','z_mm'):native[key]*=scale
                native['footprint_mm']=[[v*scale for v in p] for p in native['footprint_mm']]
                record.update(type='LWPOLYLINE',closed=True,curved=False,raw_points=pts,points_mm=[[v*scale for v in p] for p in pts],
                    native_component=native,custom_layout=decoded['layout'],field_offsets=decoded['field_offsets'])
            records.append(record);inventory[handle]=dict(status='recovered_experimental',reason=None,layout=record['custom_layout'])
        except (ValueError,KeyError,IndexError,struct.error):continue
    return records,inventory


def restore_block_inserts(payload,drawing,folder,source_name):
    import ezdxf
    from .cad import parse_dxf
    folder=Path(folder);dxf=folder/f'{Path(source_name).stem}.dxf'
    doc=ezdxf.readfile(dxf);classes={c['number']:c['dxfname'] for c in payload['CLASSES']}
    heads=[o for o in payload['OBJECTS'] if o.get('object')=='BLOCK_HEADER']
    names={r[-1]:h['name'] for h in heads for r in h.get('inserts',[])}
    owners={r[-1]:h['name'] for h in heads for r in h.get('entities',[])}
    layers={o['handle'][-1]:o['name'] for o in payload['OBJECTS'] if o.get('object')=='LAYER'}
    restored={};skipped=[]
    for obj in payload['OBJECTS']:
        if classes.get(obj.get('type'))!='TCH_BLOCK_INSERT':continue
        ident=obj['handle'][-1];handle=f'{ident:X}';name=names.get(ident)
        try:
            if name is None or name not in doc.blocks:raise ValueError('Source block definition unavailable')
            target=doc.modelspace() if obj.get('entmode')==2 else doc.blocks.get(owners.get(ident,''))
            if target is None:raise ValueError('Source block owner unavailable')
            if obj.get('entmode') not in (0,2):raise ValueError('Unsupported source block space')
            values=decode_block(obj['unknown_bits']);offsets=values.pop('field_offsets')
            if doc.entitydb.get(handle) is not None:raise ValueError('Handle already exists in converted drawing')
            insert=target.add_blockref(name,values.pop('insert'),dxfattribs={**values,'layer':layers.get(obj['layer'][-1],'0')})
            if not doc.entitydb.reset_handle(insert,handle):raise ValueError('Could not preserve source handle')
            restored[handle]=dict(source_class='TCH_BLOCK_INSERT',block_name=name,field_offsets=offsets,
                source_payload_sha256=hashlib.sha256(bytes.fromhex(obj['unknown_bits'])).hexdigest())
        except (ValueError,KeyError,IndexError,struct.error) as exc:skipped.append(dict(entity_id=handle,reason=str(exc)))
    if restored:
        destination=folder/'custom-blocks-recovered.dxf';doc.saveas(destination)
        parsed=parse_dxf(destination,drawing.get('unit_override'),recover_errors=True)
        for rec in parsed['entities']:
            rec['source_file']=source_name
            handles=[*rec.get('block_path',[]),rec['entity_id']]
            provenance=[restored[h] for h in handles if h in restored]
            if provenance:rec['custom_block_evidence']=provenance
        drawing['entities']=parsed['entities']
        drawing['warnings'].extend(parsed['warnings'])
    return dict(restored_count=len(restored),by_block=dict(Counter(v['block_name'] for v in restored.values())),
        objects=[dict(entity_id=k,**v) for k,v in restored.items()],skipped=skipped,experimental=True)

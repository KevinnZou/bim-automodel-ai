"""Bounded recovery of Tianzheng v5/v6 entities from LibreDWG's lossless JSON.

The DXF writer drops these classes. This experimental adapter reads the observed
AC1018/v5 and AC1024/v6 layouts, not screen pixels or LLM coordinates. Unsupported layouts are
inventoried rather than guessed. Raw JSON and every field's bit offset are saved
so the interpretation can be independently checked against an enabled CAD tool.
It is deliberately not advertised as a general Tianzheng object enabler.
"""
from __future__ import annotations
from collections import Counter
import json
import math
from pathlib import Path
import struct
import subprocess
from shapely.geometry import Polygon
from .common import dump_json, sha256
from .recognition import rectangle

ADAPTER_VERSION='tch-v5-v6-v10-experimental-3'


class Bits:
    def __init__(self, hex_data, offset=0):
        if len(hex_data)>2_000_000:raise ValueError('Oversized custom entity')
        self.data=''.join(f'{v:08b}' for v in bytes.fromhex(hex_data))
        self.offset=offset

    def integer(self, count):
        if self.offset+count>len(self.data):raise ValueError('Truncated custom entity')
        value=int(self.data[self.offset:self.offset+count],2)
        self.offset+=count
        return value

    def raw(self, count):return bytes(self.integer(8) for _ in range(count))
    def rd(self):return struct.unpack('<d',self.raw(8))[0]
    def bd(self):
        flag=self.integer(2)
        if flag==0:return self.rd()
        if flag==1:return 1.
        if flag==2:return 0.
        raise ValueError('Invalid DWG bitdouble')

    def bs(self):
        flag=self.integer(2)
        return int.from_bytes(self.raw(2 if flag==0 else 1),'little') if flag<2 else (0 if flag==2 else 256)

    def text_after(self, marker):
        pattern=''.join(f'{v:08b}' for v in marker.encode('utf-16le'))
        if self.data.count(pattern)!=1:raise ValueError('Missing/ambiguous custom string marker')
        self.offset=self.data.index(pattern)+len(pattern)
        length=self.bs()
        if not 0<length<=4096:raise ValueError('Invalid custom string length')
        return self.raw(2*length).decode('utf-16le')

    def contains(self,text):
        return ''.join(f'{v:08b}' for v in text.encode('utf-16le')) in self.data


def _finite(values):return all(math.isfinite(v) and abs(v)<1e9 for v in values)


def _decode_wall(hex_data,allow_curves=False,curtain=False):
    hex_data=hex_data.upper()
    if hex_data.startswith('0A11'):
        from .tianzheng_cipher import decode_wall
        return decode_wall(hex_data)
    v5=hex_data.startswith('05')
    for offset in ((118,) if v5 else (444,118)):
        bits=Bits(hex_data,offset)
        try:
            key=0x0b;mark=8
            if v5:
                header=Bits(hex_data);header.integer(8);scale=header.bd()
                if not 0<scale<=10000 or header.bs()!=0 or header.integer(8)!=3 or header.integer(2)!=0 or int.from_bytes(header.raw(2),'little')!=512:
                    raise ValueError('Unsupported v5 wall header')
                mark,key=header.raw(2)
                if mark not in (7,8,9) or header.offset!=offset:raise ValueError('Unsupported v5 wall encoding')
            raw=bits.raw(84)
            if mark==7:raw=bytes(((v&15)<<4)|(v>>4) for v in raw)
            values=struct.unpack('<7dI3d',bytes(v^key for v in raw))
        except (ValueError,struct.error):continue
        x,y,z,ex,ey,ez,bulge,flags,left,right,height=values
        length=math.hypot(ex-x,ey-y)
        if not (_finite(values) and abs(z-ez)<.01 and (abs(bulge)<1e-9 or allow_curves and abs(bulge)<=2) and
                1<=length<=2_000_000 and 0<=left<=1000 and 0<=right<=1000 and
                5<=left+right<=2000 and 50<=height<=20000 and flags<(1048576 if curtain else 65536)):continue
        ux,uy=(ex-x)/length,(ey-y)/length;nx,ny=-uy,ux
        points=[[x-nx*right,y-ny*right,z],[ex-nx*right,ey-ny*right,z],
                [ex+nx*left,ey+ny*left,z],[x+nx*left,y+ny*left,z]]
        if abs(bulge)>1e-9:
            from shapely.geometry import LineString
            angle=4*math.atan(bulge);radius=length*(1+bulge*bulge)/(4*abs(bulge))
            cx,cy=(x+ex)/2+nx*length*(1-bulge*bulge)/(4*bulge),(y+ey)/2+ny*length*(1-bulge*bulge)/(4*bulge)
            start=math.atan2(y-cy,x-cx);count=max(16,math.ceil(abs(angle)/math.radians(2)))
            axis=LineString([(cx+radius*math.cos(start+angle*i/count),cy+radius*math.sin(start+angle*i/count)) for i in range(count+1)])
            from shapely.ops import unary_union
            poly=unary_union([axis.buffer(left,single_sided=True),axis.buffer(-right,single_sided=True)])
            if poly.geom_type!='Polygon' or not poly.is_valid:continue
            points=[[a,b,z] for a,b in poly.exterior.coords[:-1]]
        return dict(category='wall',points=points,height=height,z=z,
            layout=f'axis-widths-mark{mark}-xor{key:02x}@{offset}',field_offsets={'axis_start':offset,'axis_end':offset+192,
                'bulge':offset+384,'flags':offset+448,'left_width':offset+480,'right_width':offset+544,'height':offset+608},
            axis=[[x,y,z],[ex,ey,ez]],left_width=left,right_width=right)
    raise ValueError('Unsupported wall layout or curve')


def _decode_column(hex_data):
    hex_data=hex_data.upper()
    if hex_data.startswith('0A11'):
        from .tianzheng_cipher import decode_column
        return decode_column(hex_data)
    offset=110 if hex_data.startswith('05') else 272
    bits=Bits(hex_data,offset)
    center=[bits.bd() for _ in range(3)]
    if bits.raw(1)!=b'\x01':raise ValueError('Unsupported column profile')
    count=bits.bs()
    if count not in (2,4):raise ValueError('Unsupported column profile')
    profile_offset=bits.offset
    points=[[bits.rd(),bits.rd(),bits.bd()] for _ in range(count)]
    height_offset=bits.offset;height=bits.bd()
    circle=False
    if count==2:
        a,b=points;radius=math.dist(a[:2],b[:2])/2
        if not (25<=radius<=5000 and all(abs(p[2]-math.pi)<1e-8 for p in points) and
                math.dist([(a[0]+b[0])/2,(a[1]+b[1])/2],center[:2])<.1):
            raise ValueError('Unsupported circular column arcs')
        points=[[center[0]+radius*math.cos(i*math.pi/32),center[1]+radius*math.sin(i*math.pi/32),center[2]] for i in range(64)]
        circle=True
    geometry=rectangle(points)
    if not ((geometry or circle) and _finite([*center,height,*[v for p in points for v in p]]) and
            50<=height<=20000 and (circle or 25<=min(geometry['length_mm'],geometry['width_mm']) and
            max(geometry['length_mm'],geometry['width_mm'])<=10000) and
            Polygon([p[:2] for p in points]).buffer(.1).covers(__import__('shapely').geometry.Point(center[:2]))):
        raise ValueError('Invalid column geometry')
    return dict(category='column',points=points,height=height,z=center[2],layout=f'{"circular-two-source-arcs" if circle else "rectangle"}@{offset}',
        field_offsets={'center':offset,'profile':profile_offset,'height':height_offset})


def _decode_opening(hex_data):
    hex_data=hex_data.upper()
    if hex_data.startswith('0A11'):
        from .tianzheng_cipher import decode_opening
        return decode_opening(hex_data)
    source=Bits(hex_data)
    terms={'普通窗':'window','平开窗':'window','推拉窗':'window','凸窗':'window',
        '普通门':'door','防火门':'door','隔断门':'door','电梯门':'door','推拉门':'door'}
    v5=hex_data.startswith('05');family_offsets=[]
    if v5:
        found=[]
        for term,category in terms.items():
            pattern=''.join(f'{v:08b}' for v in term.encode('gbk'))
            if source.data.count(pattern)==1:
                end=source.data.index(pattern)+len(pattern)
                if source.data[end:end+8]!='00000000':continue
                found.append((term,category));family_offsets.append(end+16)
        if not family_offsets:
            header=Bits(hex_data);header.integer(8);drawing_scale=header.bd();rotation=header.bd()
            # The no-family form carries a fixed header, followed by the
            # same seven dimensions. Its category remains unclassified.
            if 0<drawing_scale<=10000 and math.isfinite(rotation) and header.integer(34)==0xc000204:
                family_offsets.append(header.offset)
    else:found=[(term,category) for term,category in terms.items() if source.contains(term)]
    categories={category for _,category in found}
    category=next(iter(categories)) if len(categories)==1 else 'unknown'
    for offset in (family_offsets if v5 else (128,140,122)):
        bits=Bits(hex_data,offset)
        try:values=[bits.bd() for _ in range(7)]
        except (ValueError,struct.error):continue
        x,y,z,length,width,height,angle=values
        if not (_finite(values) and abs(z)<=100000 and 50<=length<=20000 and 5<=width<=2000 and
                50<=height<=20000 and -2*math.pi-.001<=angle<=2*math.pi+.001):continue
        ux,uy=math.cos(angle),math.sin(angle);nx,ny=-uy,ux
        points=[[x+ux*a+nx*b,y+uy*a+ny*b,z] for a,b in
            [(-length/2,-width/2),(length/2,-width/2),(length/2,width/2),(-length/2,width/2)]]
        return dict(category=category,points=points,height=height,z=z,layout=f'opening-v{5 if v5 else 6}@{offset}',
            field_offsets={'center_length_depth_height_angle':offset},family=';'.join(term for term,_ in found),
            center=[x,y,z])
    raise ValueError('Unsupported opening layout')


def recover_objects(payload, source_name, scale=1.):
    """Pure decoder; does not read other drawings, truth or network services."""
    classes={c['number']:c['dxfname'] for c in payload.get('CLASSES',[])}
    objects=payload.get('OBJECTS',[])
    if len(objects)>500_000:raise ValueError('DWG object inventory too large')
    layers={o['handle'][-1]:o['name'] for o in objects if o.get('object')=='LAYER'}
    recovered=[];inventory=[]
    decoders={'TCH_WALL':_decode_wall,'TCH_COLUMN':_decode_column,'TCH_OPENING':_decode_opening}
    for obj in objects:
        name=classes.get(obj.get('type'),'')
        if obj.get('entity')!='UNKNOWN_ENT' or not name.startswith('TCH_'):continue
        handle=f'{obj["handle"][-1]:X}'
        item=dict(entity_id=handle,class_name=name,status='unsupported',reason='Class not supported by adapter')
        inventory.append(item)
        try:
            if obj.get('entmode')!=2:raise ValueError('Nested/paperspace custom entity requires an object enabler')
            hex_data=obj.get('unknown_bits','').upper()
            if not hex_data.startswith(('050000000000','06000000000000','0A11')):raise ValueError('Unsupported custom object version')
            bits=Bits(hex_data)
            rec=dict(uid=f'tch/{handle}',entity_id=handle,layer=layers.get(obj['layer'][-1],'0'),
                source_file=source_name,block_path=[],custom_class=name,adapter_version=ADAPTER_VERSION,
                geometry_source_type='CUSTOM_OBJECT',custom_payload_sha256=__import__('hashlib').sha256(bytes.fromhex(hex_data)).hexdigest(),
                requires_review=True,status='recovered_experimental')
            if name in ('TCH_TEXT','TCH_DRAWINGNAME') and hex_data.startswith('0A11'):
                from .tianzheng_cipher import decode_text
                decoded=decode_text(hex_data,title=name=='TCH_DRAWINGNAME');point=decoded['point']
                rec.update(type='TEXT',text=decoded['text'],subtitle=decoded['subtitle'],raw_points=[point],
                    points_mm=[[v*scale for v in point]],custom_layout=decoded['layout'],field_offsets=decoded['field_offsets'])
            elif name=='TCH_TEXT':
                if hex_data.startswith('05'):
                    bits.integer(8);drawing_scale=bits.bd();rotation=bits.bd()
                    if not 0<drawing_scale<=10000 or not math.isfinite(rotation) or bits.integer(18)!=0x202:
                        raise ValueError('Unsupported v5 text header')
                    length=bits.bs()
                    if not 0<length<=4096:raise ValueError('Invalid v5 text length')
                    text=bits.raw(length).decode('gbk').rstrip('\x00');point=[bits.bd() for _ in range(3)]
                else:
                    bits.offset=94;point=[bits.bd() for _ in range(3)]
                    text=bits.text_after('TDBXDATAMAP_BLOCK_END_')
                if not _finite(point) or any(ord(c)<32 and c not in '\n\t' for c in text):raise ValueError('Invalid source text')
                rec.update(type='TEXT',text=text,raw_points=[point],points_mm=[[v*scale for v in point]])
            elif name=='TCH_DRAWINGNAME' and hex_data.startswith('05'):
                bits.integer(8);drawing_scale=bits.bd();rotation=bits.bd()
                if not 0<drawing_scale<=10000 or not math.isfinite(rotation) or bits.integer(26)!=0x240ea:
                    raise ValueError('Unsupported v5 drawing title header')
                length=bits.bs()
                if not 0<length<=4096:raise ValueError('Invalid drawing title length')
                text=bits.raw(length).decode('gbk').rstrip('\x00')
                length=bits.bs()
                if not 0<=length<=4096:raise ValueError('Invalid drawing subtitle length')
                subtitle=bits.raw(length).decode('gbk').rstrip('\x00')
                style=[bits.bd() for _ in range(5)]
                if not _finite(style) or bits.integer(21)!=0x140507:raise ValueError('Unsupported drawing title style')
                offset=bits.offset;point=[bits.bd() for _ in range(3)]
                if not _finite(point) or not text or any(ord(c)<32 for c in text):raise ValueError('Invalid drawing title')
                rec.update(type='TEXT',text=text,subtitle=subtitle,raw_points=[point],points_mm=[[v*scale for v in point]],
                    custom_layout='v5-gbk-drawing-title',field_offsets={'anchor':offset},source_rotation_rad=rotation)
            elif name in decoders:
                decoded=decoders[name](hex_data);geometry=rectangle(decoded['points'])
                if not geometry and decoded['layout'].startswith('circular-two-source-arcs'):
                    p=Polygon([v[:2] for v in decoded['points']]);a,b,c,d=p.bounds
                    geometry=dict(footprint_kind='polygon',footprint_mm=[list(v) for v in p.exterior.coords[:-1]],
                        x_mm=a,y_mm=b,length_mm=c-a,width_mm=d-b,rotation_deg=0.)
                if not geometry:raise ValueError('Invalid recovered footprint')
                native={**geometry,'height_mm':decoded['height'],'z_mm':decoded['z'],'category':decoded['category']}
                for key in ('x_mm','y_mm','length_mm','width_mm','height_mm','z_mm'):native[key]*=scale
                native['footprint_mm']=[[v*scale for v in p] for p in native['footprint_mm']]
                rec.update(type='LWPOLYLINE',closed=True,curved=False,raw_points=decoded['points'],
                    points_mm=[[v*scale for v in p] for p in decoded['points']],native_component=native,
                    custom_layout=decoded['layout'],field_offsets=decoded['field_offsets'],
                    source_family=decoded.get('family'),source_axis_mm=[[v*scale for v in p] for p in decoded.get('axis',[])])
                item.update(layout=decoded['layout'],category=decoded['category'])
            else:continue
            recovered.append(rec);item.update(status='recovered_experimental',reason=None)
        except (ValueError,KeyError,IndexError,UnicodeError,struct.error) as exc:item['reason']=str(exc)
    return recovered,dict(adapter_version=ADAPTER_VERSION,experimental=True,independently_verified=False,
        source_class_counts=dict(Counter(i['class_name'] for i in inventory)),
        recovered_class_counts=dict(Counter(r['custom_class'] for r in recovered)),
        unrecovered_count=sum(i['status']=='unsupported' for i in inventory),objects=inventory,
        limitation='Observed Tianzheng v5/v6/v10 wall, rectangular column, typed opening and text layouts only. '
        'Source object fields recovered experimentally; verify in Tianzheng/AutoCAD before engineering use. '
        'Unsupported classes/layouts and nested objects are retained in the raw JSON inventory.')


def recover_dwg(source,drawing,folder,executable,extended=False):
    source,folder=Path(source),Path(folder)
    with source.open('rb') as stream:header=stream.read(6)
    if header not in (b'AC1018',b'AC1024'):return {'status':'unsupported_version','recovered_count':0}
    path=folder/'source-objects.json'
    result=subprocess.run([str(executable),'-O','JSON','-o',str(path),str(source)],capture_output=True,text=True,
        errors='replace',timeout=120)
    (folder/'object-reader.log').write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    if result.returncode or not path.is_file() or path.stat().st_size>100*1024*1024:
        raise ValueError('Custom object reader failed or exceeded size budget')
    payload=json.loads(path.read_text(encoding='utf-8'))
    recovered,report=recover_objects(payload,source.name,drawing['unit_scale_to_mm'])
    if extended:
        from .tianzheng_extra import recover_extra_objects,restore_block_inserts,recover_nested_native
        extra,inventory=recover_extra_objects(payload,source.name,drawing['unit_scale_to_mm'],{e['entity_id'] for e in recovered})
        recovered.extend(extra)
        for item in report['objects']:
            if item['entity_id'] in inventory:item.update(inventory[item['entity_id']])
        report['recovered_class_counts']=dict(Counter(e['custom_class'] for e in recovered))
        report['unrecovered_count']=sum(i['status']=='unsupported' for i in report['objects'])
        report['extended_adapter']='source-stairs-curves-curtain-and-blocks-v1'
        report['block_restoration']=restore_block_inserts(payload,drawing,folder,source.name)
        nested,nested_report=recover_nested_native(payload,drawing,source.name)
        recovered.extend(nested);report['nested_restoration']=nested_report
        nested_ids={o['entity_id'] for o in nested}
        for item in report['objects']:
            if item['entity_id'] in nested_ids:item.update(status='recovered_block_instances',reason=None)
        restored_ids={o['entity_id'] for o in report['block_restoration']['objects']}
        for item in report['objects']:
            if item['entity_id'] in restored_ids:item.update(status='restored_block_definition',reason=None)
        report['recovered_class_counts']['TCH_BLOCK_INSERT']=len(restored_ids)
        report['recovered_instance_class_counts']=dict(Counter(e['custom_class'] for e in recovered))
        report['unrecovered_count']=sum(i['status']=='unsupported' for i in report['objects'])
    report.update(status='partial_recovery' if report['unrecovered_count'] else 'recovered_experimental',
        recovered_count=sum(i['status']!='unsupported' for i in report['objects']),raw_json_sha256=sha256(path),raw_json_file=path.name)
    drawing['entities'].extend(recovered)
    drawing['custom_object_recovery']=report
    dump_json(folder/'custom-object-recovery.json',report)
    return report

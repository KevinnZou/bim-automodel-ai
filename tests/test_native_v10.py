"""Cipher fields, negative coordinates and unframed multi-plan imports."""
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path
import struct

import pytest
from shapely.geometry import Polygon, box

from bim_automodel.architectural import build_architectural_demo
from bim_automodel.import_quality import assess_recognition_quality
from bim_automodel.interior import _positioned_labels
from bim_automodel.recognition import rectangle,bind_topology
from bim_automodel.tianzheng import Bits, _decode_wall, _decode_opening, recover_objects
from bim_automodel.tianzheng_cipher import fields, scalar
from bim_automodel.tianzheng_extra import decode_stair


def payload():
    return json.loads((Path(__file__).parent/'fixtures/tch_ac1024_v10_subset.json').read_text())


def raw(handle):
    return next(o['unknown_bits'] for o in payload()['OBJECTS'] if f'{o["handle"][-1]:X}'==handle)


def cipher(number,xor=9):
    padded='7'+str(number)[0]+'4'+str(number)[1:]
    return ''.join(chr(223+(ord(c)^xor)//26)+chr(223+(ord(c)^xor)%26) for c in padded)


def bits_of(data):return ''.join(f'{c:08b}' for c in data)


def encode(bits):
    bits+='0'*(-len(bits)%8)
    return bytes(int(bits[i:i+8],2) for i in range(0,len(bits),8)).hex()


def replace_numbers(source,changes):
    values=fields(source);data=Bits(source).data
    for i,number in sorted(changes.items(),reverse=True):
        at=values[i][0];b=Bits(source,at);size=b.bs();end=b.offset+size*16
        value=cipher(number);framed='01'+f'{len(value):08b}'+bits_of(value.encode('utf-16le'))
        data=data[:at]+framed+data[end:]
    return encode(data)


def bd(value):
    return '10' if value==0 else ('01' if value==1 else '00'+bits_of(struct.pack('<d',value)))


def test_v10_classes_and_negative_coordinates_are_recovered_without_dropping_walls():
    records,report=recover_objects(payload(),'unfamiliar-name.dwg')
    assert report['recovered_class_counts']=={'TCH_WALL':3,'TCH_OPENING':3,'TCH_COLUMN':1,'TCH_TEXT':2,'TCH_DRAWINGNAME':2}
    assert not any(i['reason']=='Unsupported custom object version' for i in report['objects'])
    wall=next(e for e in records if e['entity_id']=='D61B')
    assert wall['source_axis_mm'][0]==pytest.approx([47111.58226986579,-146360.42854325322,0])
    assert wall['native_component']['height_mm']==4200
    assert wall['native_component']['width_mm']==200
    column=next(e for e in records if e['entity_id']=='DAE2')
    assert Polygon(column['native_component']['footprint_mm']).area==pytest.approx(600*600)
    assert column['native_component']['height_mm']==3000
    assert any(e.get('text')=='首层平面图' and e['points_mm'][0][1]<0 for e in records)
    stair=decode_stair(raw('D641'))
    assert stair['insert_mm']==pytest.approx([50211.5822698657,-158260.42854325316,0])
    assert [stair[k] for k in ('rotation_deg','riser_mm','tread_mm','flight_width_mm','landing_mm')]==pytest.approx([90,150,280,1350,1400])


@pytest.mark.parametrize('number',['0','-123.456','3200.0000000000000000','1.5707963267948966'])
def test_cipher_context_and_padding_are_decoded_exactly(number):
    assert scalar(cipher(number),9)==float(number)
    with pytest.raises(ValueError):scalar('123456',9)


def test_rotated_translated_wall_and_changed_numeric_fields_are_read_from_source_bits():
    source=replace_numbers(raw('61'),{3:90,4:160,5:3850})
    x,y=-925000.,615000.;angle=.83;length=7600
    end=[x+length*math.cos(angle),y+length*math.sin(angle),0]
    inline=''.join(bd(v) for p in ([x,y,0],end) for v in (p[1],p[2],p[0]))
    data=Bits(source).data;source=encode(data[:34]+inline+data[302:])
    decoded=_decode_wall(source)
    assert decoded['axis'][0]==[x,y,0]
    assert decoded['axis'][1]==pytest.approx(end)
    assert Polygon([p[:2] for p in decoded['points']]).area==pytest.approx(length*250)
    assert decoded['height']==3850


def test_opening_uses_full_depth_and_source_sill_with_modified_dimensions():
    source=replace_numbers(raw('64'),{1:1830,2:150,3:1260})
    decoded=_decode_opening(source)
    assert decoded['category']=='window'
    assert Polygon([p[:2] for p in decoded['points']]).area==pytest.approx(1830*300)
    assert decoded['height']==1260


def test_repeated_unframed_floor_titles_stay_independent_and_selectable():
    entities=[]
    for i,shift in enumerate((0,100000)):
        entities.append(dict(type='TEXT',text='首层平面图',layer='TEXT',custom_class='TCH_DRAWINGNAME',
            entity_id=f't{i}',points_mm=[[shift+5000,-3000,0]]))
        for j in range(4):
            pts=[[x,y,0] for x,y in box(shift+j*2000,0,shift+j*2000+500,500).exterior.coords[:-1]]
            entities.append(dict(type='LWPOLYLINE',uid=f'{i}-{j}',entity_id=f'{i}-{j}',layer='COLUMN',
                source_file='multiple.dwg',points_mm=pts,closed=True,custom_class='TCH_COLUMN',
                custom_layout='fixture',adapter_version='fixture',field_offsets={},
                native_component={**rectangle(pts),'category':'column','height_mm':3000,'z_mm':0}))
    drawing=dict(entities=entities,source_file='multiple.dwg',unit_scale_to_mm=1)
    first,meta=build_architectural_demo(drawing,'test')
    assert meta['independent_plans'] and len(meta['available_regions'])==2
    assert len(first)==4 and len({c['storey_id'] for c in first})==1
    second,other=build_architectural_demo(drawing,'test',{'region_id':meta['available_regions'][1]['region_id']})
    assert len(second)==4 and min(c['x_mm'] for c in second)>=100000
    assert not set(c['source_entity_ids'][0] for c in first)&set(c['source_entity_ids'][0] for c in second)


def test_english_room_labels_keep_spaces_and_do_not_accept_arbitrary_notes():
    def label(value,i):return dict(type='TEXT',layer='PUB_TEXT',text=value,points_mm=[[i*1000,0,0]],entity_id=str(i))
    drawing=dict(source_file='english.dwg',entities=[label('LIVING ROOM',0),label('BEDROOM 1',1),label('MAIN ENTRANCE',2),label('GENERAL NOTES',3)])
    result=_positioned_labels(drawing,{},'L1')
    assert [r['text'] for r in result]==['LIVING ROOM','BEDROOM 1','MAIN ENTRANCE']


def test_valid_ifc_of_furniture_and_slabs_does_not_mask_missing_source_walls():
    drawing={'custom_object_recovery':dict(source_class_counts={'TCH_WALL':295,'TCH_OPENING':146},recovered_class_counts={'TCH_BLOCK_INSERT':116})}
    result=assess_recognition_quality(drawing,[dict(category='slab',ifc_guid='valid')])
    assert result['status']=='partial' and set(result['missing_source_classes'])=={'TCH_WALL','TCH_OPENING'}
    drawing['custom_object_recovery']['recovered_class_counts'].update(TCH_WALL=295,TCH_OPENING=146)
    assert not assess_recognition_quality(drawing,[])['missing_source_classes']
    converter_only={'conversion':{'skipped_custom_classes':{'TCH_WALL':5}}}
    assert assess_recognition_quality(converter_only,[])['missing_source_classes']==['TCH_WALL']


def test_native_frame_deeper_than_partition_gets_host_without_relaxing_orientation_or_extent():
    records,_=recover_objects(payload(),'partition.dwg')
    records=[r for r in records if r['entity_id'] in ('BFE','BFF')]
    drawing=dict(entities=records,source_file='partition.dwg',unit_scale_to_mm=1.)
    components,_=build_architectural_demo(drawing,'partition')
    edges=bind_topology(components)
    door=next(c for c in components if c['category']=='door')
    wall=next(c for c in components if c['category']=='wall')
    assert door['width_mm']==200 and wall['width_mm']==100
    assert door['host_id']==wall['component_id']
    assert any(e['type']=='opening_in_wall' for e in edges)
    assert Polygon(door['opening_geometry']['footprint_mm']).area==pytest.approx(900*100.2)
    for rotation,shift in [(90,2000),(0,0)]:
        moved=deepcopy(door);moved['geometry_status']='resolved';moved['host_id']=None
        moved['rotation_deg']=rotation
        moved['footprint_mm']=[[x+shift,y] for x,y in door['footprint_mm']]
        assert not any(e['type']=='opening_in_wall' for e in bind_topology([wall,moved]))


def test_independent_plan_roof_completion_uses_source_wall_span_not_unrelated_display_height():
    from bim_automodel.extended_building import detect_extended_components
    entities=[]
    for i,p in enumerate([box(0,0,8000,200),box(0,5800,8000,6000),box(0,200,200,5800),box(7800,200,8000,5800)]):
        pts=[[x,y,0] for x,y in p.exterior.coords[:-1]]
        entities.append(dict(type='LWPOLYLINE',uid=str(i),entity_id=str(i),layer='WALL',source_file='tall.dwg',
            points_mm=pts,closed=True,custom_class='TCH_WALL',custom_layout='fixture',adapter_version='fixture',field_offsets={},
            native_component={**rectangle(pts),'category':'wall','height_mm':4200,'z_mm':0}))
    drawing=dict(entities=entities,source_file='tall.dwg',unit_scale_to_mm=1.)
    components,metadata=build_architectural_demo(drawing,'tall')
    assert build_architectural_demo(drawing,'tall',{'storey_height_mm':3900})[1]['parameters']['storey_height_mm']==3900
    level=dict(label='模型空间',elevation_mm=0,height_mm=3000,region_id='modelspace',alignment={'translation_mm':[0,0]})
    metadata['storeys']=[level]
    result=detect_extended_components(components,drawing,dict(excluded_regions=[]),metadata,'tall')
    roofs=[c for c in result['components'] if c['category']=='roof']
    assert roofs and all(c['z_mm']+c['height_mm']==4200 for c in roofs)
    assert result['completion_spans']['模型空间']['verified'] is False
    assert all(c['height_mm']==4200 for c in components)
    explicit=detect_extended_components(components,drawing,dict(excluded_regions=[]),metadata,'tall',{'storey_height_mm':3000})
    assert not explicit['completion_spans']

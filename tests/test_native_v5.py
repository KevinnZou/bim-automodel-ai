"""Older native DWGs, nested circular columns, setback floors and IFC solids."""
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path
import struct

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
import pytest
from ezdxf.math import Matrix44
from shapely.geometry import Polygon,box
from shapely.ops import unary_union

from bim_automodel.architectural import build_architectural_demo,column_translation
from bim_automodel.extended_building import detect_extended_components,make_component
from bim_automodel.ifc_export import export_ifc
from bim_automodel.recognition import rectangle
from bim_automodel.tianzheng import Bits,_decode_wall,recover_objects
from bim_automodel.tianzheng_extra import recover_nested_native,decode_stair


def payload(name):
    return json.loads((Path(__file__).parent/f'fixtures/tch_ac1018_{name}_subset.json').read_text())


@pytest.mark.parametrize('name,category,xy',[
    ('kindergarten','window',(300362.653376,2240.958729)),
    ('service-center','door',(6322498.888904,-1316673.045240))])
def test_old_native_source_fields_and_gbk_text_are_not_silently_dropped(name,category,xy):
    records,report=recover_objects(payload(name),'unfamiliar.dwg')
    assert report['recovered_class_counts']=={'TCH_WALL':1,'TCH_COLUMN':1,'TCH_TEXT':1,'TCH_DRAWINGNAME':1,'TCH_OPENING':2}
    opening=next(r for r in records if r.get('native_component',{}).get('category')==category)
    p=Polygon(opening['native_component']['footprint_mm'])
    assert (p.centroid.x,p.centroid.y)==pytest.approx(xy,abs=.001)
    assert opening['native_component']['height_mm']==(1100 if category=='window' else 2100)
    hole=next(r for r in records if r.get('native_component',{}).get('category')=='unknown')
    assert not hole['source_family'] and hole['native_component']['height_mm'] in (100,2400)
    assert any('平面图' in r.get('text','') for r in records)
    assert all(r['custom_payload_sha256'] and r['requires_review'] for r in records)


@pytest.mark.parametrize('name,tread,width',[('kindergarten',260,1500),('service-center',320,1675)])
def test_native_stair_dimensions_follow_variable_length_property_maps(name,tread,width):
    p=payload(name);classes={c['number']:c['dxfname'] for c in p['CLASSES']}
    raw=next(o['unknown_bits'] for o in p['OBJECTS'] if classes.get(o.get('type'))=='TCH_RECTSTAIR')
    stair=decode_stair(raw)
    assert stair['tread_mm']==tread and stair['flight_width_mm']==width
    assert stair['riser_mm']==127.27 and not stair['verified']


def test_native_stair_class_on_symbol_layer_is_not_discarded_as_dimension_text():
    stair=dict(uid='n',entity_id='n',source_file='native.dwg',layer='DIM_SYMB',type='POINT',points_mm=[[0,0,0]],
        native_stair=dict(insert_mm=[0,0,0],rotation_deg=0,flight_width_mm=1500,landing_mm=1200,tread_mm=260,riser_mm=150))
    annotation={**stair,'uid':'a','entity_id':'a','layer':'图例'}
    level=dict(label='一层平面图',elevation_mm=0,alignment={'translation_mm':[0,0]})
    result=detect_extended_components([],dict(entities=[stair,annotation]),dict(excluded_regions=[]),dict(storeys=[level]),'native')
    stairs=[c for c in result['components'] if c['category']=='stair']
    assert len(stairs)==1 and stairs[0]['source_entity_ids']==['n']
    assert stairs[0]['geometry_parts']


@pytest.mark.parametrize('mark,key',[(7,0),(7,42),(7,170),(8,11),(9,198)])
def test_encoding_header_and_translated_rotated_source_values_drive_wall_geometry(mark,key):
    p=payload('kindergarten');classes={c['number']:c['dxfname'] for c in p['CLASSES']}
    obj=next(o for o in p['OBJECTS'] if classes.get(o.get('type'))=='TCH_WALL')
    bits=Bits(obj['unknown_bits']);angle=.83;x,y=-925000.,615000.
    axis_end=(x+7600*math.cos(angle),y+7600*math.sin(angle))
    raw=struct.pack('<7dI3d',x,y,0,*axis_end,0,0,32,90,160,3850)
    raw=bytes(v^key for v in raw)
    if mark==7:raw=bytes(((v&15)<<4)|(v>>4) for v in raw)
    data=bits.data[:102]+f'{mark:08b}{key:08b}'+''.join(f'{v:08b}' for v in raw)+bits.data[790:]
    encoded=bytes(int(data[i:i+8],2) for i in range(0,len(data),8)).hex()
    decoded=_decode_wall(encoded)
    assert decoded['axis'][0]==[x,y,0] and decoded['axis'][1][:2]==pytest.approx(axis_end)
    assert Polygon([v[:2] for v in decoded['points']]).area==pytest.approx(7600*250)
    assert decoded['height']==3850
    bad=data[:102]+'00000110'+data[110:]
    with pytest.raises(ValueError):_decode_wall(bytes(int(bad[i:i+8],2) for i in range(0,len(bad),8)).hex())


@pytest.mark.parametrize('mirror,unit_scale',[(1,1),(-1,10)])
def test_only_reachable_nested_circle_instances_are_transformed_and_exported(tmp_path,mirror,unit_scale):
    p=payload('kindergarten');matrix=Matrix44.chain(Matrix44.scale(mirror,1,1),Matrix44.z_rotate(.41),Matrix44.translate(14500,-8200,0))
    block=next(o['name'] for o in p['OBJECTS'] if o.get('object')=='BLOCK_HEADER')
    row=dict(type='INSERT',uid='i1',entity_id='i1',block_path=[],block_name=block,layer='COLUMN',matrix=list(Matrix44()),insert_matrix=list(matrix))
    drawing=dict(entities=[row],unit_scale_to_mm=unit_scale,source_file='nested.dwg')
    items,report=recover_nested_native(p,drawing,'nested.dwg')
    assert report['instance_count']==1 and len(items)==1
    item=items[0];poly=Polygon(item['native_component']['footprint_mm']);center=matrix.transform((31246.82763199511,24778.89149578579,0))
    assert (poly.centroid.x,poly.centroid.y)==pytest.approx((center.x*unit_scale,center.y*unit_scale))
    assert poly.area==pytest.approx(math.pi*(300*unit_scale)**2,rel=.002)
    assert item['block_path']==['i1'] and item['source_block_transform']
    drawing['entities'].extend(items);cs,_=build_architectural_demo(drawing,'nested')
    assert export_ifc(cs,tmp_path/'nested.ifc','nested')==1
    model=ifcopenshell.open(str(tmp_path/'nested.ifc'));settings=ifcopenshell.geom.settings()
    shape=ifcopenshell.geom.create_shape(settings,model.by_type('IfcColumn')[0])
    assert ifcopenshell.util.shape.get_volume(shape.geometry)==pytest.approx(poly.area/1e6*(3000*unit_scale/1000),rel=.002)
    drawing['entities']=[];assert not recover_nested_native(p,drawing,'nested.dwg')[0]


def test_unknown_layer_frames_and_setback_columns_keep_three_correctly_ordered_storeys():
    points=[(0,0),(5000,0),(0,5000),(4200,3700),(10500,3200),(2000,1800),(13000,8000),(3500,14000),(1000,9500)]
    entities=[]
    for level,(label,shift,count) in enumerate([('三层平面图',(100000,0),3),('首层平面图',(0,0),9),('二层平面图',(0,100000),5)]):
        tx,ty=shift;frame=box(tx-5000,ty-5000,tx+35000,ty+35000)
        entities.append(dict(type='LWPOLYLINE',layer='_0',closed=True,entity_id=f'f{level}',points_mm=[[x,y,0] for x,y in frame.exterior.coords[:-1]]))
        entities.append(dict(type='TEXT',text=label,layer='TEXT',entity_id=f't{level}',points_mm=[[tx,ty-3000,0]]))
        for i,(x,y) in enumerate(points[:count]):
            poly=box(x+tx-300,y+ty-300,x+tx+300,y+ty+300);pts=[[x,y,0] for x,y in poly.exterior.coords[:-1]]
            entities.append(dict(type='LWPOLYLINE',layer='COLUMN',closed=True,entity_id=f'{level}-{i}',uid=f'{level}-{i}',block_path=[],
                points_mm=pts,native_component={**rectangle(pts),'height_mm':3000,'z_mm':0,'category':'column'},
                custom_class='TCH_COLUMN',custom_layout='test',adapter_version='test',field_offsets={},source_file='setback.dxf'))
    components,metadata=build_architectural_demo(dict(entities=entities,unit_scale_to_mm=1.,source_file='setback.dxf'),'case')
    assert [s['label'] for s in metadata['storeys']]==['首层平面图','二层平面图','三层平面图']
    assert [s['elevation_mm'] for s in metadata['storeys']]==[0,3000,6000]
    assert metadata['storeys'][2]['alignment']['chained_alignment']
    assert Counter(c['storey_id'] for c in components)=={'首层平面图':9,'二层平面图':5,'三层平面图':3}
    assert max(c['x_mm'] for c in components)<20000


def test_tiny_profile_bridge_splits_inferred_plates_into_valid_ifc_solids(tmp_path):
    p=unary_union([box(0,0,5000,5000),box(6000,0,11000,5000),box(4999,2499.999,6001,2500.001)])
    assert p.geom_type=='Polygon'
    source=dict(uid='s',entity_id='s',layer='WALL',source_file='test.dxf',type='LWPOLYLINE',closed=True,points_mm=[[x,y,0] for x,y in p.exterior.coords[:-1]])
    level=dict(label='L1',elevation_mm=0,alignment={'translation_mm':[0,0]})
    wall=make_component(p,'wall',level,[source],'case','test',0,3000)
    result=detect_extended_components([wall],dict(entities=[source]),dict(excluded_regions=[]),dict(profile='source_architectural',storeys=[level]),'case',{'infer_roof_cap':False})
    slabs=[c for c in result['components'] if c['category']=='slab']
    assert len(slabs)==2
    assert export_ifc(slabs,tmp_path/'plates.ifc','case')==2
    model=ifcopenshell.open(str(tmp_path/'plates.ifc'));settings=ifcopenshell.geom.settings()
    volumes=[ifcopenshell.util.shape.get_volume(ifcopenshell.geom.create_shape(settings,s).geometry) for s in model.by_type('IfcSlab')]
    assert sum(volumes)==pytest.approx(50*.15)

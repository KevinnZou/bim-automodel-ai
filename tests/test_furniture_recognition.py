"""Independent anonymous symbols, transformed before CAD parsing."""
from collections import Counter
from copy import deepcopy
import math

import ezdxf
from ezdxf.math import Matrix44
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
import pytest
from shapely.affinity import scale
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from bim_automodel.cad import parse_dxf
from bim_automodel.furniture import detect_furniture, kind_from_name
from bim_automodel.ifc_export import export_ifc


def ring(block, points, layer='0'):
    # Intentionally omit the closed flag; endpoints themselves are coincident.
    points=list(points)
    if points[0]!=points[-1]:points.append(points[0])
    return block.add_lwpolyline(points,close=False,dxfattribs={'layer':layer})


def ellipse(block,x,y,rx,ry):
    return ring(block,[(x+rx*math.cos(a*math.tau/96),y+ry*math.sin(a*math.tau/96)) for a in range(96)])


def assembly(doc,detailed=True):
    b=doc.blocks.new('anonymous-group')
    ring(b,list(box(-600,-400,600,400).exterior.coords))
    for x in (-1350,850):
        for y in (-550,50):
            ring(b,list(box(x,y,x+500,y+500).exterior.coords))
            if detailed:b.add_line((x+70,y+30),(x+70,y+470))
    return b


@pytest.mark.parametrize('angle,mirror,units,factor,exploded',[
    (0,1,4,1,False),(37,1,5,.1,False),(-61,-1,6,.001,False),
    (123,-1,4,1,True),(47,1,5,.1,True)])
def test_balanced_seating_recovers_rotated_mirrored_and_exploded_assemblies(tmp_path,angle,mirror,units,factor,exploded):
    doc=ezdxf.new();doc.units=units;assembly(doc)
    ref=doc.modelspace().add_blockref('anonymous-group',(0,0),dxfattribs={'layer':'FURNITURE'})
    if exploded:
        for e in ref.explode():e.dxf.layer='FURNITURE'
    transform=Matrix44.chain(Matrix44.scale(mirror*factor,factor,factor),Matrix44.z_rotate(math.radians(angle)),Matrix44.translate(2100000*factor,-430000*factor,0))
    for e in doc.modelspace():e.transform(transform)
    path=tmp_path/'anonymous.dxf';doc.saveas(path)
    f=detect_furniture(parse_dxf(path),[],dict(spaces=[]))
    assert Counter(i['furniture_kind'] for i in f['items'])=={'table':1,'chair':4}
    table=next(i for i in f['items'] if i['furniture_kind']=='table')
    assert Polygon(table['footprint_mm']).area==pytest.approx(1200*800,rel=1e-6)
    assert all(i['source_entity_paths'] and not i['height_verified'] for i in f['items'])
    assert len({i['component_id'] for i in f['items']})==5
    for chair in (i for i in f['items'] if i['furniture_kind']=='chair'):
        back=next(LineString(l) for l in chair['symbol_lines_mm'] if len(l)==2)
        upper=unary_union([Polygon(p['footprint_mm']) for p in chair['geometry_parts'] if p['z_mm']>=450])
        assert upper.buffer(1).intersection(back).length>=back.length*.9


def plumbing(doc):
    b=doc.blocks.new('anonymous-pan')
    ring(b,list(box(0,0,320,640).exterior.coords))
    b.add_line((35,40),(35,550));b.add_line((285,40),(285,550));b.add_circle((160,400),20)
    b=doc.blocks.new('anonymous-2')
    ellipse(b,0,0,325,250);ellipse(b,0,0,270,190);b.add_circle((0,0),20);b.add_line((0,180),(0,240))
    b=doc.blocks.new('anonymous-wc')
    outline=unary_union([scale(Point(0,0).buffer(1,quad_segs=32),225,350),box(-250,200,250,400)])
    ring(b,list(outline.exterior.coords));ellipse(b,0,0,160,220);b.add_line((-250,200),(250,200))
    b=doc.blocks.new('anonymous-wall-fixture')
    ring(b,[(-220,0),(220,0),(220,130),(100,170),(50,300),(0,350),(-50,300),(-100,170),(-220,130)])
    b.add_circle((0,65),15);b.add_circle((0,260),15)
    # One curved interior bowl stroke supplies source detail without a name.
    b.add_arc((0,60),120,0,180)
    for n,name in enumerate(('anonymous-pan','anonymous-2','anonymous-wc','anonymous-wall-fixture')):
        doc.modelspace().add_blockref(name,(n*2000,0),dxfattribs={'layer':'SANITARY'})


@pytest.mark.parametrize('angle,mirror,units,factor',[(0,1,4,1),(39,-1,5,.1),(-72,1,6,.001)])
def test_anonymous_sanitary_topology_survives_units_and_exports_valid_ifc(tmp_path,angle,mirror,units,factor):
    doc=ezdxf.new();doc.units=units;plumbing(doc)
    transform=Matrix44.chain(Matrix44.scale(factor*mirror,factor,factor),Matrix44.z_rotate(math.radians(angle)),Matrix44.translate(-130000*factor,720000*factor,0))
    for e in doc.modelspace():e.transform(transform)
    path=tmp_path/'fixtures.dxf';doc.saveas(path)
    f=detect_furniture(parse_dxf(path),[],dict(spaces=[]))
    assert Counter(i['furniture_kind'] for i in f['items'])=={'squat_toilet':1,'washbasin':1,'toilet':1,'urinal':1}
    assert all(i['type_basis']=='sanitary_geometry_inference_requires_review' and not i['height_verified'] for i in f['items'])
    wc=next(i for i in f['items'] if i['furniture_kind']=='toilet')
    assert wc.get('sanitary_tank_mm') and len(wc['geometry_parts'])>=3
    pan=next(i for i in f['items'] if i['furniture_kind']=='squat_toilet')
    assert max(p['z_mm']+p['height_mm'] for p in pan['geometry_parts'])==80
    export_ifc([],tmp_path/'fixtures.ifc','fixtures',furniture=f)
    model=ifcopenshell.open(str(tmp_path/'fixtures.ifc'))
    assert Counter(o.PredefinedType for o in model.by_type('IfcSanitaryTerminal'))=={'TOILETPAN':2,'WASHHANDBASIN':1,'URINAL':1}
    for item in f['items']:
        shape=ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(),model.by_guid(item['ifc_guid']))
        assert ifcopenshell.util.shape.get_volume(shape.geometry)>0
        outline=Polygon(item['footprint_mm']).buffer(.1)
        assert all(outline.covers(Polygon(p['footprint_mm'])) for p in item['geometry_parts'])


def test_bare_boxes_and_sanitary_clearance_do_not_become_specific_fixtures(tmp_path):
    doc=ezdxf.new();doc.units=4;assembly(doc,False)
    doc.modelspace().add_blockref('anonymous-group',(0,0),dxfattribs={'layer':'FURNITURE'})
    doc.modelspace().add_circle((10000,0),750,dxfattribs={'layer':'SANITARY'})
    ring(doc.modelspace(),[(12000,0),(12600,0),(12600,450),(12000,450)],'SANITARY')
    path=tmp_path/'negative.dxf';doc.saveas(path)
    f=detect_furniture(parse_dxf(path),[],dict(spaces=[]))
    assert not any(i['furniture_kind'] in ('table','chair','toilet','squat_toilet','urinal','washbasin') for i in f['items'])
    assert any(i['furniture_kind']=='sanitary' for i in f['items'])
    assert any(r['reason']=='SANITARY_CLEARANCE_CIRCLE_NOT_A_FIXTURE' for r in f['rejected'])


def test_names_distinguish_seated_squat_and_urinal():
    assert kind_from_name('小便器')=='urinal'
    assert kind_from_name('蹲便器')=='squat_toilet'
    assert kind_from_name('TOILET')=='toilet'


def test_connected_back_is_absorbed_once_without_stealing_adjacent_chair():
    from bim_automodel.furniture_details import complete_seat_details
    from bim_automodel.recognition import rectangle
    shapes=[box(0,0,400,400),box(0,400,400,650),box(400,400,800,800)]
    entities=[];items=[]
    for n,p in enumerate(shapes):
        pts=[list(v) for v in p.exterior.coords[:-1]];uid='group/'+str(n)
        entities.append(dict(uid=uid,entity_id=str(n),type='LWPOLYLINE',closed=True,points_mm=[[*v,0] for v in pts],block_path=['group']))
        items.append(dict(component_id=str(n),furniture_kind='unknown' if n==1 else 'chair',storey_id='L1',
            source_footprint_mm=deepcopy(pts),footprint_mm=pts,footprint_holes_mm=[],footprint_basis='source_closed_outline',
            source_entity_paths=[uid],source_entity_ids=[str(n)],length_mm=400,width_mm=400,
            template_frame=rectangle([[*v,0] for v in pts])))
    f=dict(items=items);complete_seat_details(f,entities)
    assert len(f['items'])==2
    expanded=next(i for i in f['items'] if i['component_id']=='0')
    neighbor=next(i for i in f['items'] if i['component_id']=='2')
    assert Polygon(expanded['footprint_mm']).bounds==(0,0,400,650)
    assert expanded['absorbed_detail_component_ids']==['1']
    assert expanded['source_entity_paths']==['group/0','group/1']
    assert neighbor['source_entity_paths']==['group/2']


@pytest.mark.parametrize('layer,name,expected',[('TEXT','untyped',5),('TEXT','TABLE_SET',5),('ANNO','untyped',0)])
def test_child_furniture_layers_work_through_neutral_carrier_but_not_annotation(tmp_path,layer,name,expected):
    doc=ezdxf.new();doc.units=4;b=assembly(doc)
    for e in b:e.dxf.layer='FURNITURE'
    doc.blocks.rename_block('anonymous-group',name)
    # Degenerate closed CAD paths must not abort furniture detection.
    b.add_lwpolyline([(3000,3000),(3100,3000)],close=True,dxfattribs={'layer':'FURNITURE'})
    doc.modelspace().add_blockref(name,(1000,2000),dxfattribs={'layer':layer})
    path=tmp_path/'carrier.dxf';doc.saveas(path)
    f=detect_furniture(parse_dxf(path),[],dict(spaces=[]))
    assert len(f['items'])==expected
    if expected:assert Counter(i['furniture_kind'] for i in f['items'])=={'table':1,'chair':4}

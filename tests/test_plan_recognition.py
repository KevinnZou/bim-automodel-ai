"""Independent plan symbols and exploded walls, including ambiguous counterexamples."""
from collections import Counter
from copy import deepcopy
import math

import ezdxf
from ezdxf.math import Matrix44
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
from ifcopenshell.util.element import get_psets
import pytest
from shapely.geometry import Polygon, box

from bim_automodel.architectural import build_architectural_demo, complete_mixed_outlines
from bim_automodel.cad import parse_dxf
from bim_automodel.furniture import detect_furniture, POLICY
from bim_automodel.ifc_export import export_ifc
from bim_automodel.plan_symbols import apply_plan_symbols
from bim_automodel.pipeline import run_batch


def transform_and_save(doc, path, angle=0, mirror=1, unit=4, factor=1.):
    doc.units=unit
    transform=Matrix44.chain(Matrix44.scale(mirror*factor,factor,factor),
        Matrix44.z_rotate(math.radians(angle)), Matrix44.translate(2300000*factor,-630000*factor,0))
    for e in doc.modelspace():e.transform(transform)
    doc.saveas(path)
    return parse_dxf(path)


def anonymous_symbols():
    doc=ezdxf.new()
    b=doc.blocks.new('opaque-a')
    b.add_lwpolyline([(0,0),(600,0),(600,1400),(0,1400)],close=True)
    b.add_line((0,1160),(600,1160))
    b.add_line((0,1160),(600,0))
    b=doc.blocks.new('opaque-b')
    b.add_lwpolyline([(0,0),(350,0),(350,350),(0,350)],close=True)
    b.add_line((0,305),(350,305))
    doc.modelspace().add_blockref('opaque-a',(0,0),dxfattribs={'layer':'A-FUR'})
    for x,y in [(2500,0),(3100,0),(2500,600),(3100,600)]:
        doc.modelspace().add_blockref('opaque-b',(x,y),dxfattribs={'layer':'A-FUR'})
    return doc


@pytest.mark.parametrize('angle,mirror,unit,factor',[(0,1,4,1.),(37,-1,5,.1),(-73,1,6,.001),(158,-1,4,1.)])
def test_anonymous_pillow_and_repeated_backrests_survive_transforms(tmp_path,angle,mirror,unit,factor):
    drawing=transform_and_save(anonymous_symbols(),tmp_path/'opaque.dxf',angle,mirror,unit,factor)
    f=detect_furniture(drawing,[],dict(spaces=[]))
    assert Counter(i['furniture_kind'] for i in f['items'])=={'bed':1,'chair':4}
    assert f['plan_symbol_refinement']['inferred_counts']=={'bed':1,'chair':4}
    bed=next(i for i in f['items'] if i['furniture_kind']=='bed')
    assert Polygon(bed['footprint_mm']).area==pytest.approx(600*1400,rel=1e-6)
    assert bed['plan_symbol_evidence']['pillow_outline_mm']
    assert all(i['type_basis']=='plan_symbol_inference_requires_review' and not i['height_verified'] for i in f['items'])
    export_ifc([],tmp_path/'symbols.ifc','opaque',furniture=f)
    model=ifcopenshell.open(str(tmp_path/'symbols.ifc'))
    assert Counter(o.PredefinedType for o in model.by_type('IfcFurniture'))=={'BED':1,'CHAIR':4}
    for item in f['items']:
        shape=ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(),model.by_guid(item['ifc_guid']))
        assert ifcopenshell.util.shape.get_volume(shape.geometry)>0
        assert all(Polygon(item['footprint_mm']).buffer(.1).covers(Polygon(p['footprint_mm'])) for p in item['geometry_parts'])
        assert get_psets(model.by_guid(item['ifc_guid']))['Pset_AutoModelFurniture']['PlanSymbolEvidenceJSON']


@pytest.mark.parametrize('remove,expected',[('cover','unknown'),('pillow','unknown'),('center_pillow','unknown'),('none','bed')])
def test_bed_needs_both_end_band_and_full_diagonal_cover(tmp_path,remove,expected):
    doc=anonymous_symbols();b=doc.blocks.get('opaque-a')
    lines=list(b.query('LINE'))
    if remove=='cover':b.delete_entity(lines[1])
    if remove=='pillow':b.delete_entity(lines[0])
    if remove=='center_pillow':
        b.delete_entity(lines[0]);b.add_line((0,700),(600,700))
    f=detect_furniture(transform_and_save(doc,tmp_path/'shapes.dxf'),[],dict(spaces=[]))
    bed=next(i for i in f['items'] if max(i['length_mm'],i['width_mm'])>1000)
    assert bed['furniture_kind']==expected


def test_isolated_or_cross_storey_small_boxes_stay_unknown(tmp_path):
    doc=anonymous_symbols()
    refs=list(doc.modelspace().query('INSERT'))
    for ref in refs[2:]:doc.modelspace().delete_entity(ref)
    f=detect_furniture(transform_and_save(doc,tmp_path/'single.dxf'),[],dict(spaces=[]))
    chair=next(i for i in f['items'] if i['furniture_kind']=='unknown')
    f['items']=[deepcopy(chair) for _ in range(4)]
    for n,item in enumerate(f['items']):item.update(component_id=str(n),storey_id=str(n))
    apply_plan_symbols(f)
    assert all(i['furniture_kind']=='unknown' for i in f['items'])


def test_budget_retains_recognized_furniture_instead_of_discarding_stage(tmp_path,monkeypatch):
    monkeypatch.setitem(POLICY,'max_candidates',2)
    f=detect_furniture(transform_and_save(anonymous_symbols(),tmp_path/'many.dxf'),[],dict(spaces=[]))
    assert len(f['items'])==2 and f['summary']['candidate_budget_reached']
    assert f['candidate_budget']['retained_partial_result'] and f['candidate_budget']['rejected_attempts']>0


@pytest.mark.parametrize('angle,mirror,unit,factor',[(0,1,4,1.),(41,-1,5,.1),(-68,1,6,.001)])
def test_neutral_layer_basin_uses_rounded_bowl_drain_and_tap_not_keyboard(tmp_path,angle,mirror,unit,factor):
    doc=ezdxf.new();b=doc.blocks.new('opaque-round')
    for rx,ry in [(325,250),(265,190)]:
        b.add_lwpolyline([(rx*math.cos(n*math.tau/96),ry*math.sin(n*math.tau/96)) for n in range(96)],close=True)
    b.add_circle((0,0),20);b.add_line((0,180),(0,240))
    doc.modelspace().add_blockref('opaque-round',(0,0),dxfattribs={'layer':'FUR'})
    b=doc.blocks.new('opaque-screen')
    for p in [box(0,0,600,900),box(50,100,550,700)]:b.add_lwpolyline(list(p.exterior.coords)[:-1],close=True)
    b.add_line((0,740),(600,740))
    doc.modelspace().add_blockref('opaque-screen',(3000,0),dxfattribs={'layer':'FUR'})
    f=detect_furniture(transform_and_save(doc,tmp_path/'neutral.dxf',angle,mirror,unit,factor),[],dict(spaces=[]))
    assert Counter(i['furniture_kind'] for i in f['items'])=={'washbasin':1,'unknown':1}
    basin=next(i for i in f['items'] if i['furniture_kind']=='washbasin')
    assert basin['sanitary_evidence']['neutral_layer_symbol']
    export_ifc([],tmp_path/'neutral.ifc','neutral',furniture=f)
    model=ifcopenshell.open(str(tmp_path/'neutral.ifc'))
    assert len(model.by_type('IfcSanitaryTerminal'))==1


def test_bare_repeated_boxes_and_multiple_drawer_lines_are_not_chairs(tmp_path):
    doc=anonymous_symbols();b=doc.blocks.get('opaque-b')
    b.add_line((0,180),(350,180))
    f=detect_furniture(transform_and_save(doc,tmp_path/'drawers.dxf'),[],dict(spaces=[]))
    assert Counter(i['furniture_kind'] for i in f['items'])=={'bed':1,'unknown':4}
    for e in list(b.query('LINE')):b.delete_entity(e)
    f=detect_furniture(transform_and_save(doc,tmp_path/'bare.dxf'),[],dict(spaces=[]))
    assert Counter(i['furniture_kind'] for i in f['items'])=={'bed':1,'unknown':4}


def architectural_lines():
    doc=ezdxf.new();m=doc.modelspace()
    shape=[(0,0),(6000,0),(6000,200),(200,200),(200,5000),(0,5000),(0,0)]
    for a,b in zip(shape,shape[1:]):m.add_line(a,b,dxfattribs={'layer':'A-WALL'})
    m.add_line((7000,1000),(9000,1000),dxfattribs={'layer':'A-WALL'})
    m.add_line((7000,1200),(9000,1200),dxfattribs={'layer':'A-WALL'})
    m.add_circle((10000,4000),300,dxfattribs={'layer':'A-COLUMN'})
    # Closed broad room, ambiguous triple pair, unequal end points and furniture.
    for a,b in zip(list(box(20000,0,24000,4000).exterior.coords),list(box(20000,0,24000,4000).exterior.coords)[1:]):m.add_line(a,b,dxfattribs={'layer':'A-WALL'})
    for y in (7000,7200,7400):m.add_line((0,y),(4000,y),dxfattribs={'layer':'A-WALL'})
    m.add_line((0,9000),(4000,9000),dxfattribs={'layer':'A-WALL'})
    m.add_line((300,9200),(3500,9200),dxfattribs={'layer':'A-WALL'})
    for a,b in zip(list(box(30000,0,34000,200).exterior.coords),list(box(30000,0,34000,200).exterior.coords)[1:]):m.add_line(a,b,dxfattribs={'layer':'FURNITURE'})
    b=doc.blocks.new('legend')
    for a,c in zip(shape,shape[1:]):b.add_line(a,c,dxfattribs={'layer':'A-WALL'})
    m.add_blockref('legend',(40000,0),dxfattribs={'layer':'ANNO'})
    return doc


@pytest.mark.parametrize('angle,mirror,unit,factor',[(0,1,4,1.),(29,-1,5,.1),(-61,1,6,.001)])
def test_exploded_architecture_keeps_original_sources_and_rejects_rooms(tmp_path,angle,mirror,unit,factor):
    drawing=transform_and_save(architectural_lines(),tmp_path/'lines.dxf',angle,mirror,unit,factor)
    cs,metadata=build_architectural_demo(drawing,'lines')
    assert Counter(c['category'] for c in cs)=={'wall':2,'column':1}
    assert sum(Polygon(c['footprint_mm']).area for c in cs if c['category']=='wall')==pytest.approx(2.56e6,rel=1e-6)
    lookup={e['entity_id']:e for e in drawing['entities']}
    for c in cs:
        assert all(h in lookup for h in c['source_entity_ids'])
        assert all('ANNO' not in e['calculation'] for e in c['dimension_evidence'])
        assert c['height_mm']==3000 and all(not a['verified'] for a in c['modeling_assumptions'])
    export_ifc(cs,tmp_path/'lines.ifc','lines',modeling_metadata=metadata)
    model=ifcopenshell.open(str(tmp_path/'lines.ifc'))
    assert len(model.by_type('IfcWall'))==2 and len(model.by_type('IfcColumn'))==1
    for c in cs:
        shape=ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(),model.by_guid(c['ifc_guid']))
        assert ifcopenshell.util.shape.get_volume(shape.geometry)>0


def test_native_supplement_translates_source_pairs_without_editing_native_members(tmp_path):
    drawing=transform_and_save(architectural_lines(),tmp_path/'mixed.dxf')
    from bim_automodel.extended_building import make_component
    source=next(e for e in drawing['entities'] if e['type']=='LINE')
    base=make_component(box(0,0,1000,200),'wall',dict(label='L2',elevation_mm=4500),[source],'mixed','source_native',4500,4200)
    before=deepcopy(base)
    metadata=dict(profile='source_architectural',available_regions=[],storeys=[dict(label='L2',elevation_mm=4500,height_mm=4200,alignment={'translation_mm':[-2300000,630000]})])
    additions=complete_mixed_outlines([base],drawing,metadata,'mixed')
    assert base==before and Counter(c['category'] for c in additions)=={'wall':3,'column':1}
    assert all(c['z_mm']==4500 and c['height_mm']==4200 for c in additions)
    assert complete_mixed_outlines([base,*additions],drawing,metadata,'mixed')==[]


def test_classroom_line_drawing_can_export_building_instead_of_reference_only(tmp_path):
    source=tmp_path/'classroom.dxf';transform_and_save(architectural_lines(),source)
    run=run_batch([source],tmp_path/'runs',classroom=True)
    import json
    case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['status']=='completed' and case['validation_passed']
    cs=json.loads((run/'cases/classroom/predictions.json').read_text())
    assert {'wall','column'}<={c['category'] for c in cs}
    assert not any(c['category']=='reference' for c in cs)


def test_exploded_wall_ring_keeps_room_void_and_actual_ifc_volume(tmp_path):
    doc=ezdxf.new();m=doc.modelspace()
    for p in [box(0,0,6000,5000),box(200,200,5800,4800)]:
        for a,b in zip(p.exterior.coords,list(p.exterior.coords)[1:]):
            m.add_line(a,b,dxfattribs={'layer':'WALL'})
    drawing=transform_and_save(doc,tmp_path/'ring.dxf',33,-1)
    cs,meta=build_architectural_demo(drawing,'ring')
    assert len(cs)==1 and len(cs[0]['footprint_holes_mm'])==1
    export_ifc(cs,tmp_path/'ring.ifc','ring',modeling_metadata=meta)
    model=ifcopenshell.open(str(tmp_path/'ring.ifc'))
    shape=ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(),model.by_type('IfcWall')[0])
    assert ifcopenshell.util.shape.get_volume(shape.geometry)==pytest.approx((30-5.6*4.6)*3,rel=1e-6)


def test_small_open_gaps_and_annotation_closed_paths_are_not_manufactured_walls(tmp_path):
    doc=ezdxf.new();m=doc.modelspace()
    for a,b in [((0,0),(3000,0)),((3000.2,0),(6000,0)),((6000,0),(6000,200)),((6000,200),(0,200)),((0,200),(0,0))]:
        m.add_line(a,b,dxfattribs={'layer':'WALL'})
    b=doc.blocks.new('legend')
    b.add_lwpolyline([(0,0),(4000,0),(4000,200),(0,200)],close=True,dxfattribs={'layer':'WALL'})
    m.add_blockref('legend',(20000,0),dxfattribs={'layer':'ANNO'})
    drawing=transform_and_save(doc,tmp_path/'gap.dxf')
    assert build_architectural_demo(drawing,'gap') is None

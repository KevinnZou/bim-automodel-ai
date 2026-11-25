import json
from copy import deepcopy

import ezdxf
import ifcopenshell
from ifcopenshell.util.element import get_psets
import pytest
from shapely.geometry import Polygon
from streamlit.testing.v1 import AppTest

from bim_automodel.architectural import build_architectural_demo,outline_polygon,plan_regions
from bim_automodel.cad import parse_dxf
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.recognition import bind_topology


@pytest.fixture
def architectural_file(tmp_path):
    document=ezdxf.new();document.units=4
    for name in ['Wall-GZ','家具','S_TTLB_SYMB','A-PUB-文字','墙柱尺寸标注']:document.layers.new(name)
    model=document.modelspace()
    for dy,title in [(0,'首层平面图'),(-40000,'二层平面图'),(-80000,'屋顶平面图')]:
        model.add_lwpolyline([(-1000,dy-1000),(29000,dy-1000),(29000,dy+21000),(-1000,dy+21000)],close=True,dxfattribs={'layer':'S_TTLB_SYMB'})
        model.add_lwpolyline([(-1000,dy-1000),(29000,dy-1000),(29000,dy+21000),(-1000,dy+21000)],close=True,dxfattribs={'layer':'S_TTLB_SYMB'})
        model.add_text(title,dxfattribs={'insert':(20000,dy+19000),'layer':'A-PUB-文字'})
        model.add_lwpolyline([(0,dy),(4000,dy),(4000,dy+200),(200,dy+200),(200,dy+4000),(0,dy+4000)],close=False,dxfattribs={'layer':'Wall-GZ'})
        model.add_lwpolyline([(5000,dy),(9000,dy),(9000,dy+2000),(5000,dy+2000)],close=True,dxfattribs={'layer':'家具'})
        model.add_lwpolyline([(10000,dy),(14000,dy),(14000,dy+200),(10000,dy+200)],close=True,dxfattribs={'layer':'墙柱尺寸标注'})
    # A wall-like legend outside every frame must not enter the building model.
    model.add_lwpolyline([(40000,0),(41000,0),(41000,200),(40000,200)],close=True,dxfattribs={'layer':'Wall-GZ'})
    source=tmp_path/'architecture.dxf';document.saveas(source)
    return source


def test_plan_titles_and_frame_duplicates_are_handled(architectural_file):
    drawing=parse_dxf(architectural_file)
    regions=plan_regions(drawing)
    assert [r['label'] for r in regions]==['首层平面图','二层平面图','屋顶平面图']
    components,metadata=build_architectural_demo(drawing,'test')
    assert len(components)==1 and metadata['selected_region']['label']=='首层平面图'
    assert [r['label'] for r in metadata['available_regions']]==['首层平面图','二层平面图']
    component=components[0]
    assert Polygon(component['footprint_mm']).area==pytest.approx(1560000)
    assert component['height_mm']==3000 and 'DEMO_OPEN_OUTLINE_CLOSED' in component['warnings']
    lookup={e['entity_id']:e for e in drawing['entities']}
    assert all(lookup[e]['layer']=='Wall-GZ' for e in component['source_entity_ids'])
    assert component['modeling_assumptions'] and all(not a['verified'] for a in component['modeling_assumptions'])


def test_height_and_plan_selection_change_only_requested_scope(architectural_file):
    drawing=parse_dxf(architectural_file)
    first,_=build_architectural_demo(drawing,'test')
    higher,_=build_architectural_demo(drawing,'test',{'wall_height_mm':4200})
    second,metadata=build_architectural_demo(drawing,'test',{'region_id':'plan_2'})
    assert first[0]['footprint_mm']==higher[0]['footprint_mm'] and higher[0]['height_mm']==4200
    assert second[0]['y_mm']==first[0]['y_mm']-40000
    assert metadata['selected_region']['label']=='二层平面图'
    with pytest.raises(ValueError,match='unavailable'):build_architectural_demo(drawing,'test',{'region_id':'plan_3'})
    with pytest.raises(ValueError,match='dimensions'):build_architectural_demo(drawing,'test',{'wall_height_mm':float('nan')})


def test_broad_open_and_curved_paths_are_not_filled():
    e=dict(type='LWPOLYLINE',closed=False,points_mm=[[0,0,0],[4000,0,0],[4000,4000,0]])
    assert outline_polygon(e)[0] is None
    e.update(closed=True,curved=True,points_mm=[[0,0,0],[4000,0,0],[4000,200,0],[0,200,0]])
    assert outline_polygon(e)[0] is None


def test_polygon_ifc_has_true_l_shape_volume_and_demo_evidence(architectural_file,tmp_path):
    run=run_batch([architectural_file],tmp_path/'runs')
    summary=json.loads((run/'manifest.json').read_text())['cases'][0]
    folder=run/'cases/architecture'
    assert summary['status']=='completed' and summary['ifc_count']==1 and summary['validation_passed']
    assert summary['modeling_profile']=='architectural_demo'
    meshes=json.loads((folder/'meshes.json').read_text())
    assert meshes[0]['volume_m3']==pytest.approx(1.56*3,rel=1e-5)
    model=ifcopenshell.open(str(folder/'model.ifc'))
    props=get_psets(model.by_type('IfcWall')[0])['Pset_AutoModelEvidence']
    assert props['ModelingBasis']=='architectural_demo'
    assert any(a['value']==3000 and a['verified'] is False for a in json.loads(props['AssumptionsJSON']))
    assert summary['geometry_numeric_evidence_ratio']==pytest.approx(5/7)


def test_rotated_frames_and_open_l_walls_keep_their_source_geometry(architectural_file):
    import math
    from ezdxf.math import Matrix44
    doc=ezdxf.readfile(architectural_file)
    for e in doc.modelspace():e.transform(Matrix44.z_rotate(math.radians(23)))
    doc.saveas(architectural_file)
    drawing=parse_dxf(architectural_file)
    components,metadata=build_architectural_demo(drawing,'rotated')
    assert len(components)==1 and metadata['selected_region']['label']=='首层平面图'
    assert Polygon(components[0]['footprint_mm']).area==pytest.approx(1560000,rel=1e-4)


def test_polygon_hole_is_kept_and_cannot_host_a_door_in_void(tmp_path):
    drawing=dict(source_file='ring.dxf',unit_scale_to_mm=1,entities=[])
    for i,points in enumerate([[(0,0),(5000,0),(5000,200),(0,200)],[(0,4800),(5000,4800),(5000,5000),(0,5000)],[(0,200),(200,200),(200,4800),(0,4800)],[(4800,200),(5000,200),(5000,4800),(4800,4800)]]):
        drawing['entities'].append(dict(uid=str(i),entity_id=str(i),type='LWPOLYLINE',closed=True,layer='WALL',points_mm=[[*p,0] for p in points]))
    components,metadata=build_architectural_demo(drawing,'ring')
    assert len(components)==1 and len(components[0]['footprint_holes_mm'])==1
    from bim_automodel.ifc_export import export_ifc
    from bim_automodel.validation import create_ids,validate_ifc
    export_ifc(components,tmp_path/'ring.ifc','ring',modeling_metadata=metadata)
    create_ids(tmp_path/'minimum.ids')
    assert validate_ifc(tmp_path/'ring.ifc',tmp_path,tmp_path/'minimum.ids')['passed']
    assert json.loads((tmp_path/'meshes.json').read_text())[0]['volume_m3']==pytest.approx((25-4.6*4.6)*3)
    door=deepcopy(components[0]);door.update(component_id='door',category='door',footprint_mm=[[1000,1000],[2000,1000],[2000,1200],[1000,1200]],footprint_holes_mm=[],height_mm=2100)
    bind_topology([components[0],door])
    assert door['geometry_status']=='unresolved' and door['host_id'] is None


def test_demo_can_be_disabled_and_ui_exposes_parameters(architectural_file,tmp_path):
    disabled=run_batch([architectural_file],tmp_path/'disabled',demo_options={'enabled':False})
    assert json.loads((disabled/'manifest.json').read_text())['cases'][0]['ifc_count']==0
    run=run_batch([architectural_file],tmp_path/'runs')
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(run);ui.run()
    assert not ui.exception and ui.title[0].value=='简化演示模型已生成'
    assert any('演示参数' in i.value for i in ui.info)
    assert next(s for s in ui.selectbox if s.label=='选择建模图幅').value=='plan_1'
    assert next(n for n in ui.number_input if n.label=='演示墙高（mm）').value==3000

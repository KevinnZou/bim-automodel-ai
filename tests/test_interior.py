"""Space topology tests use hand-constructed geometry, not predicted references."""
from copy import deepcopy
import json
import math

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
from ifcopenshell.util.element import get_psets
import pytest
from shapely.geometry import Polygon
from shapely.ops import unary_union
from streamlit.testing.v1 import AppTest

from bim_automodel.interior import detect_interiors,clip_storey_meshes,plan_figure,polygon_of
from bim_automodel.pipeline import ROOT,run_batch


def rectangle(cid,x,y,w,h,category='wall',height=3000,sid='L1'):
    return dict(component_id=cid,category=category,geometry_status='resolved',storey_id=sid,
        label=cid,footprint_mm=[[x,y],[x+w,y],[x+w,y+h],[x,y+h]],
        x_mm=x,y_mm=y,length_mm=w,width_mm=h,height_mm=height,z_mm=0,rotation_deg=0,
        source_entity_ids=[cid],dimension_evidence=[])


def ring(prefix,x,y,size,sid='L1'):
    return [rectangle(prefix+'b',x,y,size,200,sid=sid),rectangle(prefix+'t',x,y+size-200,size,200,sid=sid),
            rectangle(prefix+'l',x,y+200,200,size-400,sid=sid),rectangle(prefix+'r',x+size-200,y+200,200,size-400,sid=sid)]


def drawing(texts=()):
    return dict(source_file='controlled.dxf',entities=[dict(entity_id=str(i),uid=str(i),layer='房间名称',type='TEXT',text=text,
        storey_id=sid,points_mm=[[x,y,0]]) for i,(text,x,y,sid) in enumerate(texts)])


def test_isolated_column_is_a_hole_and_nested_enclosures_are_not_duplicated():
    cs=ring('outer',0,0,10000)+ring('inner',2000,2000,3000)+[rectangle('column',7000,7000,600,600,'column')]
    layout=detect_interiors(cs,drawing())
    spaces=layout['spaces']
    assert len(spaces)==2
    # 9.6m square net exterior minus the inner wall ring and isolated column.
    wall_area=unary_union([polygon_of(c) for c in cs]).area
    assert sum(s['area_m2'] for s in spaces)==pytest.approx((100_000_000-wall_area)/1e6)
    assert polygon_of(spaces[0]).intersection(polygon_of(spaces[1])).area==0
    assert any(s['footprint_holes_mm'] for s in spaces)


def test_gaps_are_not_sealed_and_low_partitions_do_not_invent_rooms():
    closed=ring('outer',0,0,10000)
    low=rectangle('low',4900,200,200,9600,height=1800)
    assert len(detect_interiors(closed+[low],drawing())['spaces'])==1
    # A real 100mm gap in a source enclosure must remain open.
    closed[0]=rectangle('bottom',100,0,9900,200)
    closed[2]=rectangle('left',0,200,200,9600)
    # Bottom and left overlap 100mm; create a gap across the whole wall instead.
    closed[0]=rectangle('bottom',300,0,9700,200)
    assert not detect_interiors(closed,drawing())['spaces']


def test_shared_labels_do_not_create_partitions_and_voids_are_excluded():
    cs=ring('floor',0,0,10000)+ring('void',12000,0,5000)
    layout=detect_interiors(cs,drawing([('大厅',1000,1000,'L1'),('等候区',6000,6000,'L1'),('上空',13000,1000,'L1')]))
    assert len(layout['spaces'])==1 and layout['spaces'][0]['name']=='大厅'
    assert layout['spaces'][0]['source_names']==['大厅','等候区']
    assert 'MULTIPLE_SOURCE_LABELS_SHARED_ENCLOSURE' in layout['spaces'][0]['warnings']
    assert len(layout['excluded_regions'])==1


def test_rooms_labels_and_passages_do_not_leak_between_storeys():
    cs=ring('a',0,0,6000,'L1')+ring('b',0,0,6000,'L2')
    layout=detect_interiors(cs,drawing([('办公室',1000,1000,'L1'),('会议室',1000,1000,'L2')]))
    assert [(s['storey_id'],s['name']) for s in layout['spaces']]==[('L1','办公室'),('L2','会议室')]


@pytest.fixture(scope='module')
def interior_run(tmp_path_factory):
    return run_batch([ROOT/'data/interior_dev/基础内部布局.dxf'],output_root=tmp_path_factory.mktemp('interior_runs'))


def test_seven_room_demo_has_actual_ifc_spaces_boundaries_areas_and_door_graph(interior_run):
    case=json.loads((interior_run/'manifest.json').read_text())['cases'][0]
    folder=interior_run/'cases'/case['case_id']
    assert case['status']=='completed' and case['ifc_count']==16 and case['validation_passed']
    layout=json.loads((folder/'interior.json').read_text())
    assert layout['summary']['space_count']==7 and layout['summary']['named_space_count']==7
    assert layout['summary']['door_connection_counts']=={'two_spaces':6,'one_side':2}
    assert all(d['category']!='window' for d in json.loads((folder/'predictions.json').read_text()) if d['component_id'] in {x['door_id'] for x in layout['door_connections']})
    # Independent geometry: corridor inside x=200..17800, y=4000..6000,
    # with a 600mm square column; source outlines are not invented slabs.
    corridor=next(s for s in layout['spaces'] if s['name']=='走廊')
    assert corridor['area_m2']==pytest.approx(17.6*2-.6*.6)
    assert len(corridor['door_ids'])==6 and corridor['height_verified'] is False
    assert corridor['height_basis']=='adjacent_wall_demo_parameter_not_clear_height'
    model=ifcopenshell.open(str(folder/'model.ifc'))
    assert len(model.by_type('IfcSpace'))==7 and not model.by_type('IfcSlab')
    assert model.by_type('IfcRelSpaceBoundary')
    settings=ifcopenshell.geom.settings();settings.set(settings.USE_WORLD_COORDS,True)
    for s in layout['spaces']:
        entity=model.by_guid(s['ifc_guid']);shape=ifcopenshell.geom.create_shape(settings,entity)
        assert ifcopenshell.util.shape.get_volume(shape.geometry)==pytest.approx(s['area_m2']*3)
        psets=get_psets(entity)
        assert psets['Pset_AutoModelSpace']['HeightVerified'] is False
        assert psets['Qto_SpaceBaseQuantities']['NetFloorArea']==s['area_m2']
        assert entity.Decomposes[0].RelatingObject.is_a('IfcBuildingStorey')
    report=json.loads((folder/'validation.json').read_text())
    assert report['space_count']==7 and report['space_geometry_error_count']==0 and report['schema_issue_count']==0


def test_rotated_local_host_section_works_for_polygon_hosts():
    # Two rooms separated by a vertical wall. A polygon host's bounding box
    # describes the entire building, not the wall thickness near this door.
    cs=ring('outer',0,0,10000)+[rectangle('partition',4900,200,200,9600)]
    union=unary_union([polygon_of(c) for c in cs])
    host=rectangle('host',0,0,10000,10000)
    host.update(footprint_mm=list(union.exterior.coords)[:-1],footprint_holes_mm=[list(r.coords)[:-1] for r in union.interiors])
    door=rectangle('door',4900,4000,200,900,'door',2100);door['host_id']='host'
    layout=detect_interiors([host,door],drawing())
    assert len(layout['spaces'])==2
    assert layout['door_connections'][0]['status']=='two_spaces'


def test_display_clipping_preserves_original_geometry_and_plan_can_locate_room(interior_run):
    case=json.loads((interior_run/'manifest.json').read_text())['cases'][0];folder=interior_run/'cases'/case['case_id']
    components=json.loads((folder/'predictions.json').read_text());meshes=json.loads((folder/'meshes.json').read_text())
    original=deepcopy(meshes);sid=components[0]['storey_id']
    clipped=clip_storey_meshes(meshes,components,sid,1400)
    assert clipped and max(v[2] for m in clipped for v in m['vertices_m'])<=1.4+1e-9
    assert meshes==original and max(v[2] for m in meshes for v in m['vertices_m'])==3
    layout=json.loads((folder/'interior.json').read_text());space=layout['spaces'][0]
    full=plan_figure(layout,components,sid);focus=plan_figure(layout,components,sid,selected_space=space['space_id'])
    assert focus.layout.xaxis.range[1]-focus.layout.xaxis.range[0]<full.layout.xaxis.range[1]-full.layout.xaxis.range[0]


def test_interior_ui_switches_rooms_and_exports_without_rebuilding(interior_run):
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(interior_run);ui.run()
    assert not ui.exception
    assert any(t.label=='内部布局' for t in ui.tabs)
    rooms=next(s for s in ui.selectbox if s.label=='定位空间')
    rooms.select(rooms.options[1]).run()
    assert not ui.exception
    assert any(b.label=='下载空间清单 CSV' for b in ui.get('download_button'))
    assert next(sl for sl in ui.slider if sl.label=='剖切高度（mm）').value==1400

"""Extended source geometry, honest completion and IFC round-trip regressions."""
from copy import deepcopy
import json
import math
from pathlib import Path
import ezdxf
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
from ifcopenshell.util.element import get_psets
import numpy as np
import pytest
from shapely.geometry import Polygon,box
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.cad import parse_dxf
from bim_automodel.extended_building import detect_extended_components,make_component,cut_slab_stair_voids
from bim_automodel.interior import polygon_of
from bim_automodel.furniture import detect_furniture
from bim_automodel.tianzheng_extra import decode_stair,decode_block,recover_extra_objects,restore_block_inserts
from bim_automodel.evaluation import match,metrics,measured_value


@pytest.fixture(scope='module')
def extended_run(tmp_path_factory):
    run=run_batch([ROOT/'data/building_dev/基础完整建筑.dxf'],output_root=tmp_path_factory.mktemp('extended'),classroom=True,mode='expanded_rules')
    case=json.loads((run/'manifest.json').read_text())['cases'][0]
    folder=run/'cases'/case['case_id']
    return case,folder,json.loads((folder/'predictions.json').read_text())


def shape(model,c):
    settings=ifcopenshell.geom.settings();settings.set(settings.USE_WORLD_COORDS,True)
    return ifcopenshell.geom.create_shape(settings,model.by_guid(c['ifc_guid']))


def test_ten_classes_and_curved_furniture_survive_ifc_roundtrip(extended_run):
    case,folder,cs=extended_run
    assert case['status']=='completed' and case['validation_passed'] and not case['fallback_events'] and not case['export_errors']
    assert set(case['categories'])=={'wall','column','beam','slab','door','window','roof','stair','railing','curtain_wall'}
    assert case['ifc_count']==20 and case['categories']['slab']==1 # Roof must not duplicate a coincident schedule slab.
    v=json.loads((folder/'validation.json').read_text());assert v['schema_issue_count']==v['geometry_error_count']==0
    assert v['ids_applicable_components']==v['ids_passed_components']==20
    model=ifcopenshell.open(str(folder/'model.ifc'))
    assert len(model.by_type('IfcRoof'))==2 and len(model.by_type('IfcStair'))==1 and len(model.by_type('IfcRailing'))==3
    furniture=json.loads((folder/'furniture.json').read_text())
    table=furniture['items'][0];p=polygon_of(table)
    assert furniture['summary']['count']==1 and not furniture['unsupported'] and table['furniture_kind']=='table'
    assert p.area==pytest.approx(math.pi*600*450,rel=.003)
    assert p.centroid.x==pytest.approx(5000,abs=1) and p.centroid.y==pytest.approx(3600,abs=1)
    assert len(model.by_type('IfcFurniture'))==1 and table['height_verified'] is False
    completion=json.loads((folder/'building_completion.json').read_text())
    assert any(c['category']=='slab' and c['layer']=='A-ROOF' for c in completion['superseded_components'])


def test_roof_void_stair_steps_and_rail_slope_are_actual_geometry(extended_run):
    _,folder,cs=extended_run;model=ifcopenshell.open(str(folder/'model.ifc'))
    stair=next(c for c in cs if c['category']=='stair');flat=next(c for c in cs if c['category']=='roof' and not c.get('mesh_vertices_mm'))
    assert polygon_of(flat).intersection(polygon_of(stair)).area<1
    assert flat['z_mm']+flat['height_mm']==stair['z_mm']+stair['height_mm']
    assert flat['extended_metadata']['stair_void_component_ids']==[stair['component_id']]
    assert len(stair['geometry_parts'])==21 and stair['extended_metadata']['riser_count']==20
    assert max(p['z_mm']+p['height_mm'] for p in stair['geometry_parts'])==3000
    volume=ifcopenshell.util.shape.get_volume(shape(model,stair).geometry)
    assert 0<volume<polygon_of(stair).area/1e6*3/3 # Separate treads, never a solid bounding block.
    assert ifcopenshell.util.shape.get_volume(shape(model,flat).geometry)==pytest.approx((27-13.5)*.15)
    rail=next(c for c in cs if c['category']=='railing' and c['modeling_basis'].startswith('assumed_'))
    vertices=np.array(shape(model,rail).geometry.verts).reshape(-1,3)
    assert np.ptp(vertices[:,2])>2.5
    props=get_psets(model.by_guid(rail['ifc_guid']))['Pset_AutoModelEvidence']
    assert props['Inferred'] is True and props['Verified'] is False


def test_pitched_roof_retains_source_plane_and_solid_volume(extended_run):
    _,folder,cs=extended_run;model=ifcopenshell.open(str(folder/'model.ifc'))
    c=next(c for c in cs if c['category']=='roof' and c.get('mesh_vertices_mm'))
    geometry=shape(model,c).geometry;vertices=np.array(geometry.verts).reshape(-1,3)
    assert vertices[:,2].min()==pytest.approx(2.85) and vertices[:,2].max()==pytest.approx(4)
    assert ifcopenshell.util.shape.get_volume(geometry)==pytest.approx(2.4)
    assert model.by_guid(c['ifc_guid']).PredefinedType=='SHED_ROOF'


def entity(poly,ident,layer):
    return dict(uid=ident,entity_id=ident,type='LWPOLYLINE',closed=True,layer=layer,source_file='source.dxf',block_path=[],points_mm=[[x,y,0.] for x,y in poly.exterior.coords[:-1]])


def test_inferred_floor_voids_and_beams_only_connect_neighboring_columns():
    level=dict(label='L0',elevation_mm=0.,alignment={'translation_mm':[0,0]})
    polygons=[box(0,0,6000,200),box(0,4300,6000,4500),box(0,200,200,4300),box(5800,200,6000,4300)]
    entities=[entity(p,str(i),'WALL') for i,p in enumerate(polygons)]
    components=[make_component(p,'wall',level,[e],'case','source_wall',0,3000) for p,e in zip(polygons,entities)]
    for i,x in enumerate([1000,3000,5000]):
        p=box(x-150,850,x+150,1150);e=entity(p,'col'+str(i),'COLUMN');entities.append(e)
        column=make_component(p,'wall',level,[e],'case','source_column',0,3000);column['category']='column';components.append(column)
    entities.append(entity(box(300,1500,4800,4200),'stair','STAIR'))
    out=detect_extended_components(components,dict(entities=entities),dict(excluded_regions=[]),dict(profile='source_architectural',storeys=[level]),'case')
    beams=[c for c in out['components'] if c['category']=='beam'];assert len(beams)==2
    assert all(polygon_of(c).area==pytest.approx(2000*250) for c in beams)
    assert all(measured_value(c,'length_mm') is None and measured_value(c,'height_mm') is None for c in beams)
    stair=next(c for c in out['components'] if c['category']=='stair')
    slab=next(c for c in out['components'] if c['category']=='slab')
    assert polygon_of(slab).area==6000*4500 and not slab['footprint_holes_mm'] # Ground supports the first flight.
    assert all(polygon_of(c).intersection(polygon_of(stair)).area<1 for c in out['components'] if c['category']=='roof')
    assert out['summary']['inferred_count']>0


def test_native_stair_raw_records_have_bounded_fields_and_reject_truncation():
    payload=json.loads((ROOT/'tests/fixtures/extended-source-objects.json').read_text())
    records,_=recover_extra_objects(payload,'source.dwg',1,set())
    assert len(records)==9 and all(e['native_stair']['verified'] is False for e in records)
    first=next(e for e in records if e['entity_id']=='288')['native_stair']
    assert first['insert_mm']==pytest.approx([2011695.1996,1315608.82165,0],abs=.001)
    assert first['rotation_deg']==pytest.approx(90) and first['flight_width_mm']==1650
    assert first['riser_mm']==150 and first['tread_mm']==300
    with pytest.raises((ValueError,IndexError)):decode_stair('06000000000000')
    assert not recover_extra_objects(payload,'source.dwg',1,{e['entity_id'] for e in records})[0]


def test_custom_block_restores_reflected_and_nested_source_transforms(tmp_path):
    payload=json.loads((ROOT/'tests/fixtures/extended-source-objects.json').read_text())
    kinds={c['number']:c['dxfname'] for c in payload['CLASSES']}
    objs=[o for o in payload['OBJECTS'] if kinds.get(o.get('type'))=='TCH_BLOCK_INSERT']
    mirrored=next(o for o in objs if o['handle'][-1]==0x869);nested=next(o for o in objs if o['handle'][-1]==0x7cd)
    assert decode_block(mirrored['unknown_bits'])['yscale']==-1
    assert decode_block(nested['unknown_bits'])['xscale']==pytest.approx(.24)
    # Source block headers supply definition and owner; converted definitions
    # retain the line while proprietary insertion transforms were previously lost.
    heads=[o for o in payload['OBJECTS'] if o.get('object')=='BLOCK_HEADER']
    parent=dict(object='BLOCK_HEADER',handle=[0,2,99999],name='Parent',entities=[[4,2,0x7cd,0x7cd]])
    raw=dict(CLASSES=payload['CLASSES'],OBJECTS=[*objs,*heads,parent])
    doc=ezdxf.new();doc.units=4
    for h in heads:doc.blocks.new(h['name']).add_line((0,0),(1000,0))
    doc.blocks.new('Parent');doc.modelspace().add_blockref('Parent',(10000,20000))
    doc.saveas(tmp_path/'source.dxf');drawing=dict(entities=[],warnings=[])
    result=restore_block_inserts(raw,drawing,tmp_path,'source.dwg')
    assert result['restored_count']==2 and not result['skipped']
    mirrored_lines=[e for e in drawing['entities'] if e['type']=='LINE' and '869' in e['block_path']]
    assert len(mirrored_lines)==1
    a,b=mirrored_lines[0]['points_mm']
    assert a==pytest.approx([2034295.273677,1231067.798497,0],abs=.001)
    assert b==pytest.approx([2034295.273677,1232067.798497,0],abs=.001)
    child=next(e for e in drawing['entities'] if e['type']=='LINE' and '7CD' in e['block_path'])
    a,b=child['points_mm'];assert a==pytest.approx([10354.637874559,22062.42998866,0],abs=.001)
    assert b[0]-a[0]==pytest.approx(-240) and child['custom_block_evidence']


def test_hatch_holes_and_nonuniform_reflected_curves_preserve_world_geometry(tmp_path):
    doc=ezdxf.new();doc.units=4
    h=doc.modelspace().add_hatch(dxfattribs={'layer':'ROOF'})
    h.paths.add_polyline_path([(0,0),(6000,0),(6000,4000),(0,4000)],is_closed=True,flags=1)
    h.paths.add_polyline_path([(1000,1000),(2000,1000),(2000,2000),(1000,2000)],is_closed=True,flags=0)
    block=doc.blocks.new('TABLE');block.add_circle((100,50),200)
    doc.modelspace().add_blockref('TABLE',(5000,6000),dxfattribs={'xscale':-2,'yscale':3})
    path=tmp_path/'curves.dxf';doc.saveas(path);drawing=parse_dxf(path,recover_errors=True)
    hatch=next(e for e in drawing['entities'] if e.get('footprint_holes_mm'))
    assert Polygon([p[:2] for p in hatch['points_mm']],hatch['footprint_holes_mm']).area==23e6
    curve=next(e for e in drawing['entities'] if e['block_path'] and e['type'] in ('CIRCLE','ELLIPSE'))
    pts=np.array(curve['curve_points_mm'])
    assert pts[:,0].min()==pytest.approx(4400,abs=2) and pts[:,0].max()==pytest.approx(5200,abs=2)
    assert pts[:,1].min()==pytest.approx(5550,abs=2) and pts[:,1].max()==pytest.approx(6750,abs=2)


def test_nested_closed_curve_is_retained_as_detail_not_an_unsupported_symbol(tmp_path):
    doc=ezdxf.new();doc.units=4
    m=doc.modelspace();m.add_lwpolyline([(0,0),(1500,0),(1500,1000),(0,1000)],close=True,dxfattribs={'layer':'FURNITURE'})
    inner=m.add_ellipse((750,500),major_axis=(400,0),ratio=.5,dxfattribs={'layer':'FURNITURE'})
    path=tmp_path/'nested.dxf';doc.saveas(path)
    f=detect_furniture(parse_dxf(path,recover_errors=True),[],dict(spaces=[]))
    assert len(f['items'])==1 and not f['unsupported']
    assert inner.dxf.handle in f['items'][0]['source_entity_ids'] and len(f['items'][0]['symbol_lines_mm'])==2


def test_extended_matching_includes_new_classes_and_excludes_assumed_dimensions():
    rows=[dict(case_id='case',storey_id='L0',category=c,footprint_mm=[[0,0],[1000,0],[1000,1000],[0,1000]],length_mm=1000,width_mm=1000,height_mm=3000,z_mm=0) for c in ['roof','stair','railing','curtain_wall']]
    pred=deepcopy(rows);pred[0]['modeling_basis']='inferred_roof_cap_from_top_enclosure'
    assert len(match(pred,rows)[0])==4
    result,*_=metrics(pred,rows);roof=next(r for r in result if r['category']=='roof')
    assert roof['f1']==1 and roof['height_mm_coverage']==0 and roof['length_mm_mae'] is None


def test_completion_failure_keeps_core_model(tmp_path,monkeypatch):
    import bim_automodel.extended_building as extended
    def fail(*args,**kwargs):raise RuntimeError('injected extension failure')
    monkeypatch.setattr(extended,'detect_extended_components',fail)
    run=run_batch([ROOT/'data/course_dev/course_01_lines/case.yaml'],output_root=tmp_path,classroom=True)
    case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['status']=='completed' and case['validation_passed'] and case['ifc_count']==13
    assert any(e['stage']=='extended_building' for e in case['fallback_events'])


def test_inferred_roof_reusing_wall_evidence_never_replaces_that_wall(tmp_path,monkeypatch):
    import bim_automodel.extended_building as extended
    def complete(components,*args,**kwargs):
        wall=next(c for c in components if c['category']=='wall');roof=deepcopy(wall)
        roof.update(component_id='inferred-roof',candidate_uid='inferred-roof',category='roof',z_mm=3000.,height_mm=150.,
            modeling_basis='inferred_roof_cap_from_top_enclosure',modeling_assumptions=[],extended_metadata={'verified':False})
        return dict(components=[roof],summary=dict(count=1,inferred_count=1),rejected=[])
    monkeypatch.setattr(extended,'detect_extended_components',complete)
    run=run_batch([ROOT/'data/course_dev/course_01_lines/case.yaml'],output_root=tmp_path,classroom=True)
    case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['validation_passed'] and case['ifc_count']==14 and case['categories']['wall']==4
    folder=run/'cases'/case['case_id']
    assert not json.loads((folder/'building_completion.json').read_text())['superseded_components']


def test_upper_slab_keeps_source_outline_and_cuts_arriving_stair_ground_stays_intact(tmp_path):
    from bim_automodel.ifc_export import export_ifc
    from bim_automodel.validation import create_ids,validate_ifc
    level=dict(label='L0',elevation_mm=0.)
    p=box(0,0,6000,4500);e=entity(p,'floor','SLAB')
    ground=make_component(p,'slab',level,[e],'case','source_slab',-150,150)
    upper=deepcopy(ground);upper.update(component_id='upper',z_mm=2850.,storey_id='L1',storey_elevation_mm=3000.)
    sp=box(500,500,4500,3000);stair=make_component(sp,'stair',level,[entity(sp,'stairs','STAIR')],'case','source_stair',0,3000)
    cs,changes=cut_slab_stair_voids([ground,upper,stair]);a,b,s=cs
    assert a['footprint_mm']==ground['footprint_mm'] and not a['footprint_holes_mm']
    assert polygon_of(b).intersection(sp).area<1 and polygon_of(b).area==17e6
    assert b['extended_metadata']['source_slab_footprint_mm']==upper['footprint_mm']
    assert changes[0]['component_id']=='upper' and changes[0]['status']=='cut'
    assert export_ifc(cs,tmp_path/'model.ifc','case')==3
    model=ifcopenshell.open(str(tmp_path/'model.ifc'))
    assert ifcopenshell.util.shape.get_volume(shape(model,b).geometry)==pytest.approx(17*.15)
    create_ids(tmp_path/'minimum.ids');assert validate_ifc(tmp_path/'model.ifc',tmp_path,tmp_path/'minimum.ids')['passed']


def test_native_result_page_accepts_extended_objects_without_opening_flag(extended_run,tmp_path):
    import shutil
    from streamlit.testing.v1 import AppTest
    _,folder,_=extended_run;run=tmp_path/'native-ui';shutil.copytree(folder.parent.parent,run)
    path=run/'manifest.json';manifest=json.loads(path.read_text());manifest['cases'][0]['modeling_profile']='source_architectural';path.write_text(json.dumps(manifest,ensure_ascii=False))
    app=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    app.session_state['page']='result';app.session_state['active_run']=str(run);app.run()
    assert not app.exception
    assert any('推导或模板补全' in c.value for c in app.caption)
    assert any(b.proto.label=='下载 IFC 模型' and not b.proto.disabled for b in app.get('download_button'))
    assert {'屋顶','楼梯','栏杆','幕墙'} <= {c.label.split('  ·')[0] for c in app.checkbox}

from copy import deepcopy
import json
from pathlib import Path
import ezdxf
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
from ifcopenshell.util.element import get_psets
from jsonschema import ValidationError
import pytest
from streamlit.testing.v1 import AppTest

from bim_automodel.cad import parse_dxf
from bim_automodel.furniture import detect_furniture,review_furniture,polygon_of
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.interior import clip_storey_meshes


@pytest.fixture(scope='module')
def batch(tmp_path_factory):
    return run_batch([ROOT/'data/furniture_dev/基础桌椅布置.dxf'],output_root=tmp_path_factory.mktemp('furniture'))


def artifacts(batch):
    case=json.loads((batch/'manifest.json').read_text())['cases'][0];folder=batch/'cases'/case['case_id']
    return case,folder,json.loads((folder/'furniture.json').read_text())


def test_nested_symbols_are_not_counted_again_as_parent_assemblies(batch):
    case,folder,f=artifacts(batch)
    assert case['status']=='completed' and case['validation_passed']
    assert f['summary']['types']=={'table':7,'chair':12,'cabinet':3,'sofa':1,'unknown':1}
    assert f['summary']['count']==24 and f['summary']['associated_space_count']==24
    assert case['ifc_count']==16 and case['interior_summary']['space_count']==7
    assert len({i['component_id'] for i in f['items']})==24
    assert all(i['height_verified'] is False and i['modeling_assumptions'] for i in f['items'])
    assert all(i['source_entity_paths'] and i['source_entity_ids'] for i in f['items'])
    round_table=next(i for i in f['items'] if i['source_name']=='ROUND_TABLE')
    assert polygon_of(round_table).area==pytest.approx(3.14159*500**2,rel=.002)
    assert len(round_table['geometry_parts'])>=2  # Tabletop and a real support.


def test_ifc_furniture_has_valid_solids_separate_properties_and_room_containment(batch):
    case,folder,f=artifacts(batch);model=ifcopenshell.open(str(folder/'model.ifc'))
    assert len(model.by_type('IfcFurniture'))==24
    settings=ifcopenshell.geom.settings();settings.set(settings.USE_WORLD_COORDS,True)
    for item in f['items']:
        obj=model.by_guid(item['ifc_guid']);props=get_psets(obj)['Pset_AutoModelFurniture']
        assert props['HeightVerified'] is False and props['SourceEntities']
        assert obj.ContainedInStructure[0].RelatingStructure.is_a('IfcSpace')
        geometry=ifcopenshell.geom.create_shape(settings,obj).geometry
        assert ifcopenshell.util.shape.get_volume(geometry)>0
    desk=next(i for i in f['items'] if i['source_name']=='DESK_1200')
    shape=ifcopenshell.geom.create_shape(settings,model.by_guid(desk['ifc_guid']))
    # 60mm tabletop and four 60mm-square legs, not a solid cuboid.
    assert ifcopenshell.util.shape.get_volume(shape.geometry)==pytest.approx(1.2*.6*.06+4*.06*.06*.69)
    report=json.loads((folder/'validation.json').read_text())
    assert report['passed'] and report['furniture_mesh_count']==24 and report['mesh_count']==16
    assert report['schema_issue_count']==0 and report['geometry_error_count']==0
    assert report['ids_applicable_components']==16


def test_reflected_arc_center_and_samples_are_world_coordinates_with_correct_units(tmp_path):
    doc=ezdxf.new();doc.units=5 # centimetres
    b=doc.blocks.new('CHAIR');b.add_arc((20,10),10,0,180)
    doc.modelspace().add_blockref('CHAIR',(300,200),dxfattribs={'xscale':-1})
    path=tmp_path/'mirror.dxf';doc.saveas(path)
    data=parse_dxf(path);arc=next(e for e in data['entities'] if e['type']=='ARC')
    assert arc['points_mm'][0]==pytest.approx([2800,2100,0])
    assert min(p[0] for p in arc['curve_points_mm'])==pytest.approx(2700)
    assert max(p[0] for p in arc['curve_points_mm'])==pytest.approx(2900)
    assert min(p[1] for p in arc['curve_points_mm'])==pytest.approx(2100)
    assert max(p[1] for p in arc['curve_points_mm'])==pytest.approx(2200)


def test_open_lines_and_annotation_blocks_do_not_become_furniture(tmp_path):
    doc=ezdxf.new();doc.units=4
    for l in ['FURNITURE','DIM']:doc.layers.new(l)
    m=doc.modelspace();m.add_line((0,0),(1500,0),dxfattribs={'layer':'FURNITURE'});m.add_line((1500,0),(1500,800),dxfattribs={'layer':'FURNITURE'})
    b=doc.blocks.new('TABLE');b.add_lwpolyline([(0,0),(1000,0),(1000,600),(0,600)],close=True)
    m.add_blockref('TABLE',(2000,2000),dxfattribs={'layer':'DIM'})
    path=tmp_path/'negative.dxf';doc.saveas(path)
    assert not detect_furniture(parse_dxf(path),[],{'spaces':[]})['items']


@pytest.mark.parametrize('attack',['geometry','source_type','foreign_id'])
def test_semantic_review_cannot_change_source_geometry_or_contradict_named_types(batch,tmp_path,monkeypatch,attack):
    from bim_automodel import llm
    _,_,f=artifacts(batch);before=deepcopy(f);monkeypatch.setenv('LLM_API_KEY','test-value');monkeypatch.setenv('LLM_MODEL','test-model')
    def request(prompt,context,image_path,settings,accept,stage):
        payload={'groups':[dict(group_id=g['group_id'],kind=g['source_type'],confidence=.9,evidence_entity_ids=g['evidence_entity_ids'][:1],reason='source') for g in context['groups']]}
        if attack=='geometry':payload['groups'][0]['height_mm']=9999
        elif attack=='source_type':payload['groups'][0]['kind']='cabinet'
        else:payload['groups'][0]['evidence_entity_ids']=['not-in-source']
        accept(payload)
        return []
    monkeypatch.setattr(llm,'request_json',request)
    with pytest.raises((ValueError,ValidationError)):review_furniture(f,tmp_path,True)
    assert f==before


@pytest.mark.parametrize('confidence,adopt',[(.7,True),(.69,False)])
def test_inferred_type_changes_only_template_height_not_source_footprint(batch,tmp_path,monkeypatch,confidence,adopt):
    from bim_automodel import llm
    _,_,f=artifacts(batch);before={i['component_id']:deepcopy(i) for i in f['items']}
    monkeypatch.setenv('LLM_API_KEY','test-value');monkeypatch.setenv('LLM_MODEL','test-model')
    def request(prompt,context,image_path,settings,accept,stage):
        payload={'groups':[dict(group_id=g['group_id'],kind=g['source_type'] if g['source_type']!='unknown' else 'cabinet',
            confidence=confidence,evidence_entity_ids=g['evidence_entity_ids'][:1],reason='source-supported test inference') for g in context['groups']]};accept(payload)
        return [dict(status='success',response=payload)]
    monkeypatch.setattr(llm,'request_json',request);review_furniture(f,tmp_path,True)
    for i in f['items']:
        old=before[i['component_id']]
        assert (i['footprint_mm'],i['x_mm'],i['y_mm'],i['length_mm'],i['width_mm'])==(old['footprint_mm'],old['x_mm'],old['y_mm'],old['length_mm'],old['width_mm'])
        assert i['height_verified'] is False
    assert f['summary']['types']['cabinet']==(4 if adopt else 3)
    assert f['summary']['unclassified_count']==(0 if adopt else 1)
    inferred=[i for i in f['items'] if i['type_basis'].startswith('llm')]
    assert len(inferred)==int(adopt)
    assert all('FURNITURE_TYPE_INFERRED_REQUIRES_REVIEW' in i['warnings'] for i in inferred)


def test_ui_and_floor_cutaway_include_furniture_and_can_hide_it(batch):
    case,folder,f=artifacts(batch);components=json.loads((folder/'predictions.json').read_text());meshes=json.loads((folder/'meshes.json').read_text())
    clipped=clip_storey_meshes(meshes,[*components,*f['items']],components[0]['storey_id'],1400)
    assert sum(m['category']=='furniture' for m in clipped)==24
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(batch);ui.run()
    assert not ui.exception and any(t.label=='识别清单' for t in ui.tabs)
    assert next(m for m in ui.metric if m.label=='家具与洁具').value=='24'
    next(r for r in ui.radio if r.label=='清单内容').set_value('家具与洁具').run()
    assert not ui.exception and any(b.label=='下载家具清单 CSV' for b in ui.get('download_button'))
    checkbox=next(c for c in ui.checkbox if c.label.startswith('家具'))
    checkbox.uncheck().run()
    assert not ui.exception

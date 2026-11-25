from copy import deepcopy
import json
import math
from pathlib import Path

import ezdxf
import ifcopenshell
from ifcopenshell.util.element import get_psets
import pytest
from jsonschema import ValidationError
from streamlit.testing.v1 import AppTest
from shapely.affinity import rotate,translate
from shapely.geometry import Polygon

from bim_automodel.cad import parse_dxf
from bim_automodel.furniture import detect_furniture
from bim_automodel.inspection import object_catalog,source_figure,model_focus_figure
from bim_automodel.interior import clip_storey_meshes
from bim_automodel.model_query import DEFAULT,ask_model,execute_plan,local_plan,validate_plan
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.recognition import rectangle
from bim_automodel.symbol_library import apply_library
from bim_automodel.ifc_export import export_ifc


@pytest.fixture(scope='module')
def batch(tmp_path_factory):
    return run_batch([ROOT/'data/furniture_dev/基础桌椅布置.dxf'],output_root=tmp_path_factory.mktemp('workbench'))


def result_data(batch):
    case=json.loads((batch/'manifest.json').read_text())['cases'][0];folder=batch/'cases'/case['case_id']
    load=lambda name:json.loads((folder/name).read_text())
    layout=load('interior.json');components=load('predictions.json');furniture=load('furniture.json')
    return folder,layout,components,furniture,object_catalog(components,layout,furniture)


@pytest.mark.parametrize('rotation,mirror',[(0,1),(37,1),(123,-1)])
def test_anonymous_detailed_profiles_match_under_rotation_and_mirroring(tmp_path,rotation,mirror):
    doc=ezdxf.new();doc.units=4;doc.layers.new('FURNITURE');b=doc.blocks.new('anonymous')
    b.add_lwpolyline([(0,0),(500,0),(500,500),(0,500)],close=True);b.add_arc((250,420),250,0,180)
    doc.modelspace().add_blockref('anonymous',(10000,20000),dxfattribs={'layer':'FURNITURE','rotation':rotation,'xscale':mirror})
    path=tmp_path/'anonymous.dxf';doc.saveas(path);f=detect_furniture(parse_dxf(path),[],{'spaces':[]})
    assert len(f['items'])==1 and f['items'][0]['furniture_kind']=='chair'
    item=f['items'][0];assert item['type_basis']=='symbol_library_inference_requires_review' and item['height_verified'] is False
    assert item['library_evidence']['rule']=='detailed_symbol_profile' and item['source_entity_paths']
    export_ifc([],tmp_path/'model.ifc','anonymous',furniture=f)
    model=ifcopenshell.open(str(tmp_path/'model.ifc'));props=get_psets(model.by_type('IfcFurniture')[0])['Pset_AutoModelFurniture']
    assert json.loads(props['LibraryEvidenceJSON'])['rule']=='detailed_symbol_profile' and props['HeightVerified'] is False


def test_plain_shapes_and_wrong_size_do_not_become_confirmed_furniture(tmp_path):
    doc=ezdxf.new();doc.units=4;doc.layers.new('FURNITURE');m=doc.modelspace()
    m.add_circle((0,0),500,dxfattribs={'layer':'FURNITURE'})
    m.add_lwpolyline([(2000,0),(3200,0),(3200,600),(2000,600)],close=True,dxfattribs={'layer':'FURNITURE'})
    b=doc.blocks.new('anonymous');b.add_lwpolyline([(0,0),(500,0),(500,500),(0,500)],close=True);b.add_arc((250,420),250,0,180)
    m.add_blockref('anonymous',(5000,0),dxfattribs={'layer':'FURNITURE','xscale':2,'yscale':2})
    path=tmp_path/'negative.dxf';doc.saveas(path);f=detect_furniture(parse_dxf(path),[],{'spaces':[]})
    assert f['summary']['unclassified_count']==3 and not f['symbol_library']['decisions']


def ring_result(count=2,partial=False):
    items=[]
    def item(poly,lines,cid,frame=None):
        x,y,xmax,ymax=poly.bounds
        return dict(component_id=cid,category='furniture',furniture_kind='unknown',type_basis='unclassified_source_symbol',
            source_file='controlled.dxf',source_entity_ids=[cid],source_entity_paths=[cid],storey_id='L1',space_id='room',space_name='活动室',
            footprint_mm=list(map(list,poly.exterior.coords))[:-1],symbol_lines_mm=lines,template_frame=frame or rectangle([[x,y,0] for x,y in list(poly.minimum_rotated_rectangle.exterior.coords)[:-1]]),
            length_mm=xmax-x,width_mm=ymax-y,x_mm=x,y_mm=y,z_mm=0,height_mm=750,warnings=['FURNITURE_TYPE_UNCERTAIN'])
    for n in range(count):
        cx=n*6000;circle=Polygon([(cx+1000*math.cos(i*math.pi/36),1000*math.sin(i*math.pi/36)) for i in range(72)])
        items.append(item(circle,[list(circle.exterior.coords)],f't{n}'))
        for j in range(8):
            angle=(j*(15 if partial else 45))*math.pi/180;x=cx+1250*math.cos(angle);y=1250*math.sin(angle)
            poly=Polygon([(x-180,y-180),(x+180,y-180),(x+180,y+180),(x-180,y+180)])
            # Detailed seat strokes, so a bare ring of square decorations is rejected.
            lines=[list(poly.exterior.coords),[(x-170,y+100),(x+170,y+100)],[(x-100,y-160),(x-100,y+160)],[(x+100,y-160),(x+100,y+160)],[(x-150,y),(x+150,y)],[(x,y-150),(x,y+150)]]
            items.append(item(poly,lines,f's{n}-{j}'))
    return dict(items=items)


@pytest.mark.parametrize('count,partial,expected',[(2,False,18),(1,False,0),(2,True,0)])
def test_repeated_seating_rule_requires_repetition_and_full_ring_and_preserves_xy(count,partial,expected):
    result=ring_result(count,partial);before=deepcopy(result);log=apply_library(result)
    assert len(log['decisions'])==expected
    for old,new in zip(before['items'],result['items']):
        assert all(old[k]==new[k] for k in ('footprint_mm','x_mm','y_mm','length_mm','width_mm','symbol_lines_mm'))


def test_room_count_and_followup_use_archived_data_and_do_not_change_it(batch,tmp_path,monkeypatch):
    folder,layout,components,furniture,catalog=result_data(batch);before=deepcopy(catalog)
    def forbidden(*args,**kwargs):raise AssertionError('No cloud opt-in')
    monkeypatch.setattr('bim_automodel.llm.requests.post',forbidden)
    log=ask_model('办公室有多少家具？',catalog,layout,tmp_path,False)
    assert log['status']=='completed' and log['result']['candidate_count']==4 # desk, 2 chairs, cabinet
    assert len(log['plan']['space_ids'])==1 and log['mode']=='local' and not log['calls']
    follow=ask_model('其中待确认的有哪些？',catalog,layout,tmp_path,False,log['plan'])
    assert follow['plan']['space_ids']==log['plan']['space_ids'] and follow['plan']['category']=='furniture'
    assert follow['result']['candidate_count']==0 and catalog==before
    assert len(list((tmp_path/'queries').glob('*/query.json')))==2


@pytest.mark.parametrize('question',['九层有多少椅子？','厨房有多少椅子？','不存在的会议大厅面积是多少？'])
def test_missing_room_or_floor_cannot_turn_into_a_global_count(batch,tmp_path,question):
    folder,layout,components,furniture,catalog=result_data(batch);log=ask_model(question,catalog,layout,tmp_path)
    assert log['status']=='needs_clarification' and not log['result']['object_ids']


@pytest.mark.parametrize('attack',['extra_dimensions','foreign_room','broaden_scope','wrong_category','wrong_furniture_type'])
def test_query_plans_reject_invented_geometry_ids_or_broadened_room_scope(batch,attack):
    folder,layout,components,furniture,catalog=result_data(batch);baseline=local_plan('办公室有多少椅子？',catalog);plan=deepcopy(baseline)
    if attack=='extra_dimensions':plan['height_mm']=8000
    elif attack=='foreign_room':plan['space_ids']=['foreign']
    elif attack=='wrong_category':plan.update(category='wall',furniture_kinds=[])
    elif attack=='wrong_furniture_type':plan['furniture_kinds']=['cabinet']
    else:plan['space_ids']=[]
    with pytest.raises((ValueError,ValidationError)):validate_plan(plan,catalog,'办公室有多少椅子？',baseline)


def test_duplicate_room_names_keep_both_floors_without_silent_choice(batch):
    folder,layout,components,furniture,catalog=result_data(batch);room=next(c for c in catalog.values() if c['category']=='space' and c['label']=='办公室')
    other=dict(room,component_id='second-office',storey_id='二层平面图');catalog['second-office']=other
    plan=local_plan('办公室面积是多少？',catalog);result=execute_plan(plan,catalog,layout)
    assert set(plan['space_ids'])=={room['component_id'],'second-office'} and result['candidate_count']==2
    assert f'{room["area_m2"]*2:.2f}' in result['answer']


def test_source_link_uses_full_block_paths_and_inverts_floor_alignment():
    item=dict(component_id='c',category='furniture',label='椅',storey_id='二层',source_file='a.dxf',source_entity_ids=['E'],source_entity_paths=['B/E'],
        footprint_mm=[[10000,0],[10500,0],[10500,500],[10000,500]])
    drawing=dict(source_file='a.dxf',entities=[dict(uid='B/E',entity_id='E',type='LWPOLYLINE',closed=True,source_file='a.dxf',points_mm=[[0,0],[500,0],[500,500],[0,500]]),
        dict(uid='C/E',entity_id='E',type='LWPOLYLINE',closed=True,source_file='a.dxf',points_mm=[[600,0],[1100,0],[1100,500],[600,500]]),
        dict(uid='B/E',entity_id='E',type='LINE',source_file='other.dxf',points_mm=[[0,0],[100,100]])])
    metadata=dict(storeys=[dict(label='二层',alignment=dict(translation_mm=[10000,0]))])
    fig,evidence=source_figure(drawing,item,metadata)
    assert evidence['matched_source_paths']==['B/E'] and evidence['translation_mm']==[10000,0]
    trace=next(t for t in fig.data if t.name=='选中对象的源图元');assert max(x for x in trace.x if x is not None)==.5


def test_local_model_focus_clips_xy_without_modifying_exported_meshes(batch):
    folder,layout,components,furniture,catalog=result_data(batch);meshes=json.loads((folder/'meshes.json').read_text());before=deepcopy(meshes)
    item=furniture['items'][0];bounds=[item['x_mm']-200,item['y_mm']-200,item['x_mm']+1600,item['y_mm']+1000]
    clipped=clip_storey_meshes(meshes,list(catalog.values()),item['storey_id'],1400,bounds)
    assert clipped and all(bounds[0]/1000-1e-9<=v[0]<=bounds[2]/1000+1e-9 and bounds[1]/1000-1e-9<=v[1]<=bounds[3]/1000+1e-9 for m in clipped for v in m['vertices_m'])
    fig=model_focus_figure(meshes,catalog,item);assert any(t.name=='当前选中' for t in fig.data) and meshes==before


def test_workbench_ui_queries_and_focuses_an_actual_room(batch):
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90);ui.session_state['page']='result';ui.session_state['active_run']=str(batch);ui.run()
    assert not ui.exception and any(t.label=='查模与定位' for t in ui.tabs)
    next(t for t in ui.text_input if t.label=='向模型提问').input('办公室有多少把椅子？')
    next(b for b in ui.button if b.label=='查询并定位').click().run()
    assert not ui.exception and any('找到 2 个对象' in m.value for m in ui.markdown)
    selected=next(s for s in ui.selectbox if s.label=='定位对象');assert '办公室' in selected.options[selected.index]
    restored=AppTest.from_file(ROOT/'app/main.py',default_timeout=90);restored.session_state['page']='result';restored.session_state['active_run']=str(batch);restored.run()
    assert not restored.exception and any('找到 2 个对象' in m.value for m in restored.markdown)


@pytest.mark.parametrize('invalid',[False,True])
def test_text_model_call_is_logged_and_invalid_plan_falls_back_without_mutation(batch,tmp_path,monkeypatch,invalid):
    folder,layout,components,furniture,catalog=result_data(batch);before=deepcopy(catalog);question='办公室有多少把椅子？';payload=local_plan(question,catalog)
    if invalid:payload['space_ids']=[]
    monkeypatch.setenv('LLM_API_KEY','test-secret-for-query');monkeypatch.setenv('LLM_MODEL','deepseek-flash');monkeypatch.setenv('LLM_BASE_URL','https://api.deepseek.com')
    calls=[]
    class Response:
        status_code=200;headers={}
        def raise_for_status(self):pass
        def json(self):return {'id':'test-query','usage':{'prompt_tokens':10,'completion_tokens':10},'choices':[{'message':{'content':json.dumps(payload)},'finish_reason':'stop'}]}
    def post(endpoint,**kwargs):
        content=kwargs['json']['messages'][1]['content'];assert len(content)==1 and content[0]['type']=='text';calls.append(kwargs['json']);return Response()
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    log=ask_model(question,catalog,layout,tmp_path,True)
    assert len(calls)==(2 if invalid else 1) and log['result']['candidate_count']==2 and catalog==before
    assert log['mode']==('local' if invalid else 'deepseek_intent_local_calculation')
    assert bool(log['fallback']) is invalid and all('test-secret-for-query' not in p.read_text() for p in (tmp_path/'queries').rglob('*.json'))

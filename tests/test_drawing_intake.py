"""Early visual decisions must affect real IFCs without inventing source geometry."""
from copy import deepcopy
import json

import ezdxf
import ifcopenshell
import pytest
from jsonschema import ValidationError

from bim_automodel import drawing_intake as intake
from bim_automodel.llm_config import ModelConfig, model_scope
from bim_automodel.pipeline import run_batch


def source_drawing():
    entities = []
    for uid, layer, points in [('a', 'G01', [[0,0,0],[4000,0,0],[4000,200,0],[0,200,0]]),
                               ('b', 'G01', [[1000,1000,0],[1800,1000,0],[1800,1600,0],[1000,1600,0]])]:
        entities.append(dict(uid=uid, entity_id=uid, source_file='test.dxf', layer=layer, type='LWPOLYLINE',
                             closed=True, points_mm=points, status='parsed'))
    return dict(source_file='test.dxf', dataset_kind='unverified', entities=entities)


def decision(gid, rows, role='wall', **changes):
    return dict(group_id=gid, role=role, confidence=.95, evidence_uids=[rows[0]['uid']], reason='源图轮廓证据', **changes)


def test_mixed_layer_entity_decisions_remain_separate_and_do_not_change_geometry():
    drawing = source_drawing(); original = deepcopy(drawing)
    groups = intake.source_groups(drawing); gid, rows = next(iter(groups.items()))
    wall = decision(gid, rows, scope='entities')
    furniture = decision(gid, rows[1:], role='furniture', scope='entities')
    result = intake.apply_plan(dict(summary='混合图层', concerns=[], groups=[wall, furniture]), groups)
    assert len(result['applied'])==2
    assert drawing['entities'][0]['intake_hint']['role']=='wall'
    assert drawing['entities'][1]['intake_hint']['role']=='furniture'
    assert [{k:v for k,v in e.items() if k!='intake_hint'} for e in drawing['entities']]==original['entities']
    from bim_automodel.architectural import build_architectural_demo
    components, _ = build_architectural_demo(drawing, 'test')
    assert len(components)==1 and components[0]['category']=='wall'
    assert components[0]['length_mm']==4000 and components[0]['width_mm']==200


def test_reference_preflight_reports_group_region_and_object_errors_together():
    drawing=source_drawing();before=deepcopy(drawing);groups=intake.source_groups(drawing)
    gid,rows=next(iter(groups.items()))
    payload=dict(groups=[{**decision(gid,rows),'evidence_uids':['bad-group-uid']}],
                 regions=[dict(region_id='p1',evidence_uids=['bare-title'],building_ref='p1')],
                 objects=[dict(object_id='O1',source_uids=['bad-object-uid'])])
    with pytest.raises(ValueError) as error:
        intake.check_source_references(payload,drawing,groups,[dict(region_id='p1',title_uid='a')],[])
    message=str(error.value)
    assert all(s in message for s in ['bad-group-uid','bare-title','title_uid=a','bad-object-uid'])
    assert drawing==before


@pytest.mark.parametrize('bad',['evidence','group','overlap','dimension','confidence'])
def test_invalid_decision_rejects_entire_plan_without_partial_application(bad):
    drawing=source_drawing(); before=deepcopy(drawing); groups=intake.source_groups(drawing)
    gid,rows=next(iter(groups.items())); good=decision(gid, rows, scope='entities')
    invalid=decision(gid, rows[1:], role='furniture', scope='entities')
    if bad=='evidence':invalid['evidence_uids']=['invented-source-id']
    if bad=='group':invalid['group_id']='invented-group'
    if bad=='overlap':invalid['evidence_uids']=good['evidence_uids']
    if bad=='dimension':invalid['height_mm']=10000
    if bad=='confidence':invalid['confidence']=float('nan')
    with pytest.raises((ValueError,ValidationError)):
        intake.apply_plan(dict(summary='test',concerns=[],groups=[good,invalid]),groups)
    assert drawing==before


def test_known_native_and_named_layers_are_locked_and_low_confidence_is_not_applied():
    drawing=source_drawing()
    drawing['entities']+=[{**deepcopy(drawing['entities'][0]),'uid':'native','entity_id':'native',
                          'layer':'G02','native_component':{'category':'column'}},
                         {**deepcopy(drawing['entities'][0]),'uid':'named','entity_id':'named','layer':'WALL'}]
    groups=intake.source_groups(drawing)
    decisions=[decision(gid,rows,role='furniture') for gid,rows in groups.items()]
    next(item for item in decisions if item['evidence_uids']==['a'])['confidence']=.6
    log=intake.apply_plan(dict(summary='test',concerns=[],groups=decisions),groups)
    assert not log['applied'] and len(log['skipped'])==3
    assert all('intake_hint' not in e for e in drawing['entities'])


@pytest.mark.parametrize('consent,configured',[(False,True),(True,False)])
def test_no_request_without_consent_and_personal_credentials(consent,configured,tmp_path,monkeypatch):
    monkeypatch.setattr('bim_automodel.llm.requests.post',lambda *a,**k:pytest.fail('Must not call cloud'))
    with model_scope(ModelConfig(api_key='test' if configured else '')):
        log=intake.analyze_drawing(source_drawing(),tmp_path,allow_cloud=consent)
    assert log['status']=='not_run' and not log['calls']


def neutral_file(tmp_path):
    doc=ezdxf.new();doc.units=4;model=doc.modelspace()
    for points in [[(0,0),(6000,0),(6000,200),(0,200)],[(0,4800),(6000,4800),(6000,5000),(0,5000)],
                   [(0,200),(200,200),(200,4800),(0,4800)],[(5800,200),(6000,200),(6000,4800),(5800,4800)]]:
        model.add_lwpolyline(points,close=True,dxfattribs={'layer':'G01'})
    model.add_lwpolyline([(1500,1500),(2300,1500),(2300,2100),(1500,2100)],close=True,dxfattribs={'layer':'G02'})
    path=tmp_path/'neutral.dxf';doc.saveas(path);return path


def disable_later_cloud(monkeypatch):
    monkeypatch.setattr('bim_automodel.architectural_ai.review_architecture',lambda *a,**k:dict(status='not_run',calls=[]))
    monkeypatch.setattr('bim_automodel.understanding.understand',lambda *a,**k:dict(status='not_run',calls=[]))
    monkeypatch.setattr('bim_automodel.llm.enrich',lambda *a,**k:dict(status='not_run',calls=[]))
    monkeypatch.setattr('bim_automodel.furniture.review_furniture',lambda *a,**k:dict(status='not_run',calls=[]))


def test_visual_intake_runs_before_recognition_and_changes_exported_ifc(tmp_path,monkeypatch):
    disable_later_cloud(monkeypatch)
    source=neutral_file(tmp_path); requests=[]
    class Response:
        status_code=200;headers={}
        def __init__(self,message):self.message=message
        def raise_for_status(self):pass
        def json(self):return dict(choices=[dict(message=self.message,finish_reason='stop')])
    def post(endpoint,**kw):
        body=deepcopy(kw['json']);requests.append(body)
        assert body['thinking']=={'type':'enabled'} and body['reasoning_effort']=='high'
        context=json.loads(body['messages'][1]['content'][0]['text'])
        assert body['messages'][1]['content'][1]['image_url']['url'].startswith('data:image/png;base64,')
        groups=[g for g in context['source_groups'] if g['layer'] in ('G01','G02')]
        if len(requests)==1:
            return Response(dict(content=None,reasoning_content='private reasoning is request-memory only',
                tool_calls=[dict(id='view1',type='function',function=dict(name='view_source_group',
                    arguments=json.dumps(dict(group_id=groups[0]['group_id']))))]))
        assert body['messages'][2]['reasoning_content']=='private reasoning is request-memory only'
        assert any(m['role']=='tool' for m in body['messages'])
        plan=dict(regions=[],objects=[],summary='G01 为墙，G02 为室内符号。',concerns=['高度未标注，需使用演示参数。'],groups=[
            dict(group_id=g['group_id'],role='wall' if g['layer']=='G01' else 'furniture',scope='group',
                 confidence=.95,evidence_uids=[g['samples'][0]['uid']],reason='已查看对应源图轮廓') for g in groups])
        return Response(dict(content=json.dumps(plan)))
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    from bim_automodel import architectural
    original=architectural.build_architectural_demo
    def checked(drawing,*args,**kw):
        assert len(requests)==2 and any(e.get('intake_hint') for e in drawing['entities'])
        return original(drawing,*args,**kw)
    monkeypatch.setattr(architectural,'build_architectural_demo',checked)
    with model_scope(ModelConfig(api_key='test-private-key')):
        run=run_batch([source],output_root=tmp_path/'runs',classroom=True,mode='fusion',allow_cloud=True)
    case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['status']=='completed' and case['validation_passed'] and not case['reference_only']
    folder=run/'cases'/case['case_id'];model=ifcopenshell.open(str(folder/'model.ifc'))
    assert len(model.by_type('IfcWall'))==1 and len(model.by_type('IfcFurnishingElement'))==1
    predictions=json.loads((folder/'predictions.json').read_text());wall=next(c for c in predictions if c['category']=='wall')
    assert wall['length_mm']==6000 and wall['width_mm']==5000 and len(wall['footprint_holes_mm'])==1
    assert 'AI_SOURCE_ROLE_REQUIRES_REVIEW' in wall['warnings'] and wall['intake_semantic_evidence']
    log=json.loads((folder/'intake_log.json').read_text())
    assert log['status']=='success' and len(log['applied'])==2 and log['tool_call_count']==1
    assert 'private reasoning' not in (folder/'intake_log.json').read_text() and 'test-private-key' not in (folder/'llm_log.json').read_text()
    assert json.loads((folder/'llm_log.json').read_text())['stages']['drawing_intake']=='success'


def test_intake_timeout_retains_valid_local_model_and_export(tmp_path,monkeypatch):
    import requests
    disable_later_cloud(monkeypatch)
    source=neutral_file(tmp_path)
    # A known wall must remain exportable even if the model is unavailable.
    doc=ezdxf.readfile(source)
    for e in doc.modelspace():
        if e.dxf.layer=='G01':e.dxf.layer='WALL'
    doc.saveas(source)
    def timeout(*a,**k):raise requests.Timeout('injected timeout')
    monkeypatch.setattr('bim_automodel.llm.requests.post',timeout)
    with model_scope(ModelConfig(api_key='test-private-key')):
        run=run_batch([source],output_root=tmp_path/'runs',classroom=True,mode='fusion',allow_cloud=True)
    case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['status']=='completed' and case['validation_passed']
    folder=run/'cases'/case['case_id']
    assert len(ifcopenshell.open(str(folder/'model.ifc')).by_type('IfcWall'))==1
    log=json.loads((folder/'llm_log.json').read_text());assert log['status']=='failed_or_partial'
    assert log['calls'][0]['error_type']=='Timeout'


def test_block_view_uses_transformed_children_instead_of_insert_anchor(tmp_path):
    drawing=source_drawing()
    insert=dict(uid='block',entity_id='block',source_file='test.dxf',layer='0',type='INSERT',
                block_name='anonymous',points_mm=[[-50000,3000,0]],block_path=[])
    child={**drawing['entities'][0],'uid':'block/child','entity_id':'child','block_path':['block'],
           'points_mm':[[10000,20000,0],[12000,20000,0],[12000,20500,0],[10000,20500,0]]}
    drawing['entities']=[insert,child];groups=intake.source_groups(drawing)
    gid=next(gid for gid,rows in groups.items() if rows[0]['type']=='INSERT')
    result,image=intake.IntakeTools(drawing,groups,tmp_path/'views').execute('view_source_group',dict(group_id=gid))
    assert image.is_file() and result['bounds_mm']==[9000,19000,13000,21500]


def test_invalid_model_json_is_corrected_before_any_source_is_changed(tmp_path,monkeypatch):
    drawing=source_drawing(); bodies=[]
    class Response:
        status_code=200;headers={}
        def __init__(self,payload):self.payload=payload
        def raise_for_status(self):pass
        def json(self):return dict(choices=[dict(message=dict(content=json.dumps(self.payload)),finish_reason='stop')])
    def post(endpoint,**kw):
        bodies.append(deepcopy(kw['json']))
        assert all('intake_hint' not in e for e in drawing['entities'])
        context=json.loads(kw['json']['messages'][1]['content'][0]['text']);group=context['source_groups'][0]
        row=dict(group_id=group['group_id'] if len(bodies)>1 else 'invented',role='wall',scope='entities',
                 evidence_uids=[group['samples'][0]['uid']],confidence=.9,reason='源图轮廓')
        return Response(dict(summary='test',concerns=[],groups=[row]))
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    with model_scope(ModelConfig(api_key='test-private-key')):
        log=intake.analyze_drawing(drawing,tmp_path,allow_cloud=True,settings={'max_attempts':2,'max_tool_rounds':0})
    assert log['status']=='success' and len(log['calls'])==2
    assert log['calls'][0]['status']=='failed' and log['calls'][1]['status']=='success'
    assert len(log['applied'])==1 and drawing['entities'][0]['intake_hint']['role']=='wall'
    assert 'intake_hint' not in drawing['entities'][1]


def test_cross_group_evidence_feedback_identifies_the_bad_reference():
    drawing=source_drawing()
    drawing['entities'][1]['type']='POLYLINE'
    groups=intake.source_groups(drawing)
    (gid,rows),(other,other_rows)=list(groups.items())
    payload=dict(summary='test',concerns=[],groups=[decision(gid,rows)])
    payload['groups'][0]['evidence_uids']=[other_rows[0]['uid']]
    import pytest
    with pytest.raises(ValueError) as error:intake.apply_plan(payload,groups)
    assert gid in str(error.value) and other_rows[0]['uid'] in str(error.value)
    assert 'valid examples' in str(error.value)
    assert not any(e.get('intake_hint') for e in drawing['entities'])

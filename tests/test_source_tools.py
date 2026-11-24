from copy import deepcopy
import json,math
import pytest
from bim_automodel.llm import ROOT,request_json
from bim_automodel.candidates import parallel_wall_pairs
from bim_automodel.ingestion import import_case
from bim_automodel.understanding import candidate_pool,validate_plan
from bim_automodel.source_tools import SourceTools
from bim_automodel.recognition import recognize


def line(eid,points,source='plan.dxf',layer='A'):
    return dict(entity_id=eid,uid=eid,type='LINE',points_mm=points,source_file=source,layer=layer)


@pytest.mark.parametrize('angle',[0,23,89,137])
def test_rotated_reversed_pairs_preserve_source_dimensions(angle):
    a=math.radians(angle)
    def pt(x,y):return [12000+x*math.cos(a)-y*math.sin(a),-3000+x*math.sin(a)+y*math.cos(a),0]
    drawing=dict(source_file='plan.dxf',entities=[line('a',[pt(0,0),pt(6000,0)]),line('b',[pt(6000,200),pt(0,200)])])
    before=deepcopy(drawing);pairs=parallel_wall_pairs(drawing)
    assert len(pairs)==1 and pairs[0]['evidence_entity_ids']==['a','b']
    p=pairs[0]['points_mm']
    assert math.dist(p[0],p[1])==pytest.approx(6000)
    assert math.dist(p[1],p[2])==pytest.approx(200)
    assert drawing==before


@pytest.mark.parametrize('change',['gap','ambiguous','sheet','layer','elevation','short','skew'])
def test_unsafe_wall_pairs_are_rejected(change):
    records=[line('a',[[0,0,0],[6000,0,0]]),line('b',[[0,200,0],[6000,200,0]])]
    if change=='gap':records[1]['points_mm'][0][0]=20
    if change=='ambiguous':records.append(line('c',[[0,400,0],[6000,400,0]]))
    if change=='sheet':records[1]['source_file']='other.dxf'
    if change=='layer':records[1]['layer']='other'
    if change=='elevation':records[1]['points_mm'][1][2]=1
    if change=='short':records[0]['points_mm'][1][0]=records[1]['points_mm'][1][0]=400
    if change=='skew':records[1]['points_mm'][1][1]+=1
    assert not parallel_wall_pairs(dict(source_file='plan.dxf',entities=records))


def fixture(tmp_path):
    drawing=import_case(ROOT/'data/tool_dev/tool_01_parallel_mixed/case.yaml',tmp_path/'input')
    pool=candidate_pool(drawing)
    return drawing,pool,SourceTools(drawing,pool,tmp_path)


def test_tools_use_original_evidence_and_local_view_only(tmp_path):
    from PIL import Image
    drawing,pool,tools=fixture(tmp_path);before=deepcopy(drawing)
    pair=next(p for p in pool if p['candidate_uid'].startswith('parallel-'))
    assert len(pool)==14
    result,_=tools.execute('search_text',dict(query='W1'))
    assert result['total_matches']>=2
    result,_=tools.execute('inspect_candidate',dict(candidate_uid=pair['candidate_uid']))
    assert any(e['text']=='W1' for e in result['nearby_text'])
    assert all(e.get('text')!='编号' for e in result['nearby_text'])
    result,image=tools.execute('view_region',dict(candidate_uid=pair['candidate_uid']))
    assert result['source_file']=='plan.dxf' and Image.open(image).size==(1400,1000)
    assert drawing==before
    with pytest.raises(ValueError):tools.execute('exec',dict(code='anything'))
    with pytest.raises(Exception):tools.execute('view_region',dict(candidate_uid=pair['candidate_uid'],output_path='/tmp/injected'))
    with pytest.raises(Exception):tools.execute('inspect_candidate',dict(candidate_uid='not-real'))


def test_pair_without_source_height_stays_unresolved(tmp_path):
    drawing,pool,tools=fixture(tmp_path)
    predictions=recognize(drawing,'test',mode='expanded_rules')
    pair=next(p for p in predictions if p['candidate_uid'].startswith('parallel-'))
    assert pair['geometry_status']=='unresolved' and pair['height_mm'] is None
    assert all(e['entity_ids'] for e in pair['dimension_evidence'])


def test_tool_exchange_returns_result_image_and_final_plan(monkeypatch,tmp_path):
    drawing,pool,tools=fixture(tmp_path);pair=pool[0]
    monkeypatch.setenv('LLM_API_KEY','test-only-key');monkeypatch.setenv('LLM_MODEL','deepseek-flash')
    monkeypatch.setenv('LLM_BASE_URL','https://api.deepseek.com')
    plan={'candidates':[dict(candidate_uid=p['candidate_uid'],decision='uncertain',category='unknown',label_entity_id=None,
        confidence=.2,evidence_entity_ids=p['source_entity_ids'],reason='Insufficient evidence') for p in pool]}
    calls=[]
    class Response:
        status_code=200;headers={}
        def raise_for_status(self):pass
        def json(self):
            if len(calls)==1:
                return {'choices':[{'finish_reason':'tool_calls','message':{'content':None,'tool_calls':[
                    dict(id='tool-1',type='function',function=dict(name='view_region',arguments=json.dumps(dict(candidate_uid=pair['candidate_uid']))))]}}],
                    'usage':{'prompt_tokens':10,'completion_tokens':10}}
            return {'choices':[{'message':{'content':json.dumps(plan)}}],'usage':{'prompt_tokens':20,'completion_tokens':20}}
    def post(endpoint,**kw):
        calls.append(1)
        if len(calls)==2:
            assert any(m['role']=='tool' for m in kw['json']['messages'])
            assert kw['json']['messages'][-1]['content'][1]['type']=='image_url'
        return Response()
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    image=tmp_path/'preview.png';image.write_bytes(b'fixture')
    log=request_json('Return source plan',{},image,{},lambda p:validate_plan(p,pool,drawing),'drawing_understanding',source_tools=tools)
    assert [c['status'] for c in log]==['tool_calls','success']
    assert log[0]['tool_events'][0]['name']=='view_region'
    assert sum(c['usage']['prompt_tokens'] for c in log)==30
    assert 'test-only-key' not in json.dumps(log)


def test_tool_budget_and_unknown_tool_errors_are_returned(monkeypatch,tmp_path):
    _,_,tools=fixture(tmp_path)
    monkeypatch.setenv('LLM_API_KEY','test-only-key');monkeypatch.setenv('LLM_MODEL','test-model')
    calls=[]
    class Response:
        status_code=200;headers={}
        def raise_for_status(self):pass
        def json(self):
            message=({'content':None,'tool_calls':[dict(id='bad',type='function',function=dict(name='arbitrary_code',arguments='{}'))]}
                if len(calls)==1 else {'content':'{}'})
            return {'choices':[{'message':message}]}
    def post(endpoint,**kw):
        calls.append(1)
        if len(calls)==2:
            assert 'tools' not in kw['json']
            assert any(m['role']=='tool' and 'Unknown read-only source tool' in m['content'] for m in kw['json']['messages'])
        return Response()
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    image=tmp_path/'preview.png';image.write_bytes(b'fixture')
    log=request_json('JSON',{},image,{'max_tool_rounds':1},lambda p:None,'drawing_understanding',source_tools=tools)
    assert len(calls)==2 and log[-1]['status']=='success'
    assert log[0]['tool_events'][0]['status']=='failed'


def test_check_plan_cannot_accept_model_dimensions(tmp_path):
    drawing,pool,tools=fixture(tmp_path)
    plan={'candidates':[dict(candidate_uid=p['candidate_uid'],decision='uncertain',category='unknown',label_entity_id=None,
        confidence=.2,evidence_entity_ids=p['source_entity_ids'],reason='source') for p in pool]}
    before=deepcopy(drawing)
    result,_=tools.execute('check_plan',{'plan':plan})
    assert result['unresolved'] and drawing==before
    plan['candidates'][0]['height_mm']=3000
    with pytest.raises(Exception):tools.execute('check_plan',{'plan':plan})

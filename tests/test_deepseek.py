import json
from bim_automodel.cad import parse_dxf
from bim_automodel.recognition import recognize
from bim_automodel.llm import ROOT,enrich


def test_deepseek_vision_json_and_numeric_fields_preserved(monkeypatch,tmp_path):
    monkeypatch.setenv('LLM_API_KEY','test-only-key')
    monkeypatch.setenv('LLM_MODEL','deepseek-flash')
    monkeypatch.setenv('LLM_BASE_URL','https://api.deepseek.com')
    drawing=parse_dxf(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf')
    components=recognize(drawing,'test')
    before=[(c['length_mm'],c['width_mm'],c['height_mm']) for c in components]
    payload={'candidates':[{'candidate_uid':c['candidate_uid'],'category':c['category'],'confidence':.8,
                          'evidence_entity_ids':c['source_entity_ids'],'reason':'source evidence'} for c in components]}
    class Response:
        status_code=200
        headers={}
        def raise_for_status(self):pass
        def json(self):return {'id':'test-response','choices':[{'message':{'content':json.dumps(payload)},'finish_reason':'stop'}]}
    def post(endpoint,**kw):
        assert endpoint=='https://api.deepseek.com/chat/completions'
        assert kw['json']['thinking']=={'type':'disabled'}
        assert kw['json']['max_tokens']==6144
        assert kw['json']['response_format']=={'type':'json_object'}
        assert kw['json']['messages'][1]['content'][1]['type']=='image_url'
        return Response()
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    image=tmp_path/'preview.png';image.write_bytes(b'test-image')
    log=enrich(components,drawing,image,tmp_path/'log.json',allow_cloud=True)
    assert log['status']=='success'
    assert before==[(c['length_mm'],c['width_mm'],c['height_mm']) for c in components]
    assert 'test-only-key' not in (tmp_path/'log.json').read_text()


def test_auth_failure_has_hint_and_does_not_retry(monkeypatch,tmp_path):
    import requests
    monkeypatch.setenv('LLM_API_KEY','test-only-key')
    monkeypatch.setenv('LLM_MODEL','deepseek-flash')
    monkeypatch.setenv('LLM_BASE_URL','https://api.deepseek.com')
    drawing=parse_dxf(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf')
    components=recognize(drawing,'test')
    calls=[]
    class Response:
        status_code=401
        def raise_for_status(self):raise requests.HTTPError('untrusted body test-only-key')
    def post(*a,**kw):calls.append(1);return Response()
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    image=tmp_path/'preview.png';image.write_bytes(b'test-image')
    log=enrich(components,drawing,image,tmp_path/'log.json',allow_cloud=True)
    assert len(calls)==1
    assert log['status']=='failed_or_partial'
    assert 'Authentication' in log['calls'][0]['failure_hint']
    assert 'test-only-key' not in (tmp_path/'log.json').read_text()


def test_invalid_source_association_gets_specific_feedback(monkeypatch,tmp_path):
    from bim_automodel.llm import request_json
    monkeypatch.setenv('LLM_API_KEY','test-only-key');monkeypatch.setenv('LLM_MODEL','test-model')
    calls=[]
    class Response:
        status_code=200;headers={}
        def raise_for_status(self):pass
        def json(self):return {'choices':[{'message':{'content':'{"candidate":"bad-id"}'}}]}
    def post(endpoint,**kw):
        if calls:assert any('Unknown candidate identifier' in m['content'] for m in kw['json']['messages'] if isinstance(m['content'],str))
        calls.append(1);return Response()
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    def accept(payload):raise ValueError('Unknown candidate identifier test-only-key')
    image=tmp_path/'image.png';image.write_bytes(b'preview')
    log=request_json('Return JSON',{},image,{'max_attempts':2},accept,'drawing_understanding')
    assert len(calls)==2 and len(log)==2
    assert log[0]['rejected_response']=={'candidate':'bad-id'}
    assert 'test-only-key' not in json.dumps(log)


def test_json_retry_receives_previous_answer_and_preserves_private_reasoning_only_in_memory(monkeypatch):
    from copy import deepcopy
    from bim_automodel.llm import request_json
    from bim_automodel.llm_config import ModelConfig,model_scope
    requests=[];accepted=[]
    class Response:
        status_code=200;headers={}
        def __init__(self,payload):self.payload=payload
        def raise_for_status(self):pass
        def json(self):return {'choices':[{'message':{'content':json.dumps(self.payload),'reasoning_content':'private-retry-thought'},'finish_reason':'stop'}]}
    def post(endpoint,**kw):
        body=deepcopy(kw['json']);requests.append(body)
        if len(requests)==1:return Response(dict(region='p1',uid='wrong',retained='valid-choice'))
        previous=body['messages'][-2];feedback=body['messages'][-1]
        assert previous['role']=='assistant' and json.loads(previous['content'])['retained']=='valid-choice'
        assert previous['reasoning_content']=='private-retry-thought'
        assert 'wrong' in previous['content'] and 'real/title' in feedback['content']
        return Response(dict(region='p1',uid='real/title',retained='valid-choice'))
    def accept(payload):
        if payload['uid']!='real/title':raise ValueError('region p1 must copy title_uid=real/title')
        accepted.append(payload)
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    with model_scope(ModelConfig('test-only-key')):
        calls=request_json('Return JSON',{},None,{'thinking_enabled':True,'max_attempts':2},accept,'drawing_intake')
    assert [c['status'] for c in calls]==['failed','success']
    assert accepted==[dict(region='p1',uid='real/title',retained='valid-choice')]
    assert 'private-retry-thought' not in json.dumps(calls)

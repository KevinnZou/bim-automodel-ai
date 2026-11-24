from copy import deepcopy
import json,math
import pytest
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.ingestion import import_case
from bim_automodel.understanding import candidate_pool,validate_plan,understand
from bim_automodel.recognition import recognize,bind_topology
from bim_automodel.evaluation import load_reference,metrics


def known_test_plan(drawing,pool):
    """Mock model decisions from explicit fixture expectations; never production code."""
    truth=load_reference(ROOT/'data/ai_dev/ai_02_label_furniture/reference.json')
    labels={e['text']:e for e in drawing['entities'] if e.get('source_file')=='plan.dxf' and e.get('text') in {t['component_id'] for t in truth}}
    rows=[]
    for p in pool:
        matching=[t for t in truth if all(abs(sum(v[i] for v in t['footprint_mm'])/4-p['center_mm'][i])<.01 for i in (0,1))
                  and abs(t['length_mm']*t['width_mm']-p['length_mm']*p['width_mm'])<.01]
        if matching:
            t=matching[0];e=labels[t['component_id']]
            row=dict(candidate_uid=p['candidate_uid'],decision='include',category=t['category'],label_entity_id=e['entity_id'],confidence=.9,evidence_entity_ids=[*p['source_entity_ids'],e['entity_id']],reason='Mocked source association')
        else:row=dict(candidate_uid=p['candidate_uid'],decision='ignore',category='unknown',label_entity_id=None,confidence=.9,evidence_entity_ids=p['source_entity_ids'],reason='Mocked non-building geometry')
        rows.append(row)
    return {'candidates':rows}


@pytest.mark.parametrize('name',['ai_01_neutral_lines','ai_02_label_furniture','ai_03_conflict_layer'])
def test_validated_source_association_recovers_geometry(tmp_path,name):
    drawing=import_case(ROOT/'data/ai_dev'/name/'case.yaml',tmp_path/'input')
    before=deepcopy(drawing['entities']);pool=candidate_pool(drawing)
    plan=known_test_plan(drawing,pool);validate_plan(plan,pool,drawing)
    drawing['understanding_plan']=plan
    predicted=recognize(drawing,name,mode='fusion');bind_topology(predicted)
    assert len(predicted)==13
    assert all(c['geometry_status']=='resolved' for c in predicted),[(c['label'],c['warnings']) for c in predicted]
    assert drawing['entities']==before
    rows,*_=metrics(predicted,load_reference(ROOT/'data/ai_dev'/name/'reference.json'))
    assert rows[-1]['f1']==1
    assert rows[-1]['height_mm_mae']==0
    if 'furniture' in name:assert len(drawing['excluded_candidates'])==1


def test_model_cannot_add_coordinates_or_foreign_entities(tmp_path):
    drawing=import_case(ROOT/'data/ai_dev/ai_01_neutral_lines/case.yaml',tmp_path/'input')
    pool=candidate_pool(drawing);plan=known_test_plan(drawing,pool)
    bad=deepcopy(plan);bad['candidates'][0]['height_mm']=9999
    with pytest.raises(Exception):validate_plan(bad,pool,drawing)
    bad=deepcopy(plan);bad['candidates'][0]['evidence_entity_ids'].append('not-in-drawing')
    with pytest.raises(ValueError):validate_plan(bad,pool,drawing)
    bad=deepcopy(plan);bad['candidates'].pop()
    with pytest.raises(ValueError):validate_plan(bad,pool,drawing)
    bad=deepcopy(plan);bad['candidates'][0]['label_entity_id']=next(e['entity_id'] for e in drawing['entities'] if e.get('source_file')=='schedule.dxf' and e.get('text')=='C1')
    bad['candidates'][0]['evidence_entity_ids'].append(bad['candidates'][0]['label_entity_id'])
    with pytest.raises(ValueError):validate_plan(bad,pool,drawing)


def test_no_opt_in_never_calls_model(monkeypatch,tmp_path):
    monkeypatch.setattr('bim_automodel.understanding.request_json',lambda *a,**kw:pytest.fail('Must not call model'))
    log=understand({},tmp_path,allow_cloud=False)
    assert log['status']=='not_run' and not log['calls']


def test_expanded_rules_uses_same_pool_without_model(tmp_path):
    drawing=import_case(ROOT/'data/ai_dev/ai_01_neutral_lines/case.yaml',tmp_path/'input')
    predicted=recognize(drawing,'test',mode='expanded_rules')
    assert {p['candidate_uid'] for p in predicted}=={p['candidate_uid'] for p in candidate_pool(drawing)}
    assert len(predicted)==13 and all(p['geometry_status']=='resolved' for p in predicted)


def test_inventory_limit_never_silently_truncates_or_calls_model(monkeypatch,tmp_path):
    monkeypatch.setenv('LLM_API_KEY','test-only-key');monkeypatch.setenv('LLM_MODEL','test-model')
    monkeypatch.setattr('bim_automodel.understanding.request_json',lambda *a,**kw:pytest.fail('Bounded inventory must not be sent'))
    drawing=import_case(ROOT/'data/ai_dev/ai_01_neutral_lines/case.yaml',tmp_path/'input')
    log=understand(drawing,tmp_path,allow_cloud=True,settings={'understanding_max_candidates':1})
    assert log['status']=='skipped_limit' and not log['calls']


def test_failed_interpretation_preserves_original_drawing(monkeypatch,tmp_path):
    monkeypatch.setenv('LLM_API_KEY','test-only-key');monkeypatch.setenv('LLM_MODEL','test-model')
    monkeypatch.setattr('bim_automodel.understanding.request_json',lambda *a,**kw:[{'status':'failed','stage':'drawing_understanding'}])
    drawing=import_case(ROOT/'data/ai_dev/ai_01_neutral_lines/case.yaml',tmp_path/'input')
    before=deepcopy(drawing)
    log=understand(drawing,tmp_path,allow_cloud=True)
    assert log['status']=='failed' and drawing==before


@pytest.mark.parametrize('regressive',[False,True])
def test_one_feedback_pass_and_conservative_plan_selection(monkeypatch,tmp_path,regressive):
    monkeypatch.setenv('LLM_API_KEY','test-only-key');monkeypatch.setenv('LLM_MODEL','test-model')
    drawing=import_case(ROOT/'data/ai_dev/ai_02_label_furniture/case.yaml',tmp_path/'input')
    expected=known_test_plan(drawing,candidate_pool(drawing));initial=deepcopy(expected)
    label=next(e['entity_id'] for e in drawing['entities'] if e.get('source_file')=='plan.dxf' and e.get('text')=='C3')
    pending=next(r for r in initial['candidates'] if r['label_entity_id']==label)
    pending.update(decision='uncertain',label_entity_id=None,confidence=.2)
    revised=deepcopy(expected)
    if regressive:
        for row in revised['candidates']:
            if row['category']=='wall':row['decision']='ignore'
    stages=[]
    def request(prompt,context,image,settings,accept,stage,**kwargs):
        stages.append(stage);plan=initial if len(stages)==1 else revised
        accept(plan)
        return [{'stage':stage,'status':'success','response':plan}]
    monkeypatch.setattr('bim_automodel.understanding.request_json',request)
    log=understand(drawing,tmp_path,allow_cloud=True)
    assert stages==['drawing_understanding','drawing_understanding_repair']
    assert log['repair']['accepted'] is (not regressive)
    assert log['repair']['resolved_before']==12
    assert drawing['understanding_plan']==(initial if regressive else revised)


def test_semantic_review_cannot_undo_explicit_source_category(tmp_path):
    from bim_automodel.llm import apply_semantics,SourceCategoryConflict
    drawing=import_case(ROOT/'data/ai_dev/ai_03_conflict_layer/case.yaml',tmp_path/'input')
    drawing['understanding_plan']=known_test_plan(drawing,candidate_pool(drawing))
    predicted=recognize(drawing,'test',mode='fusion');original=deepcopy(predicted)
    payload={'candidates':[dict(candidate_uid=c['candidate_uid'],category=c['category'],confidence=.9,
        evidence_entity_ids=c['source_entity_ids'],reason='source evidence') for c in predicted]}
    next(p for p in payload['candidates'] if p['candidate_uid']==next(c['candidate_uid'] for c in predicted if c['label']=='B1'))['category']='column'
    with pytest.raises(SourceCategoryConflict):apply_semantics(predicted,payload,{e['entity_id'] for e in drawing['entities']})
    assert predicted==original


def test_ignored_furniture_can_cite_descriptive_text_without_becoming_component_label(tmp_path):
    drawing=import_case(ROOT/'data/ai_dev/ai_02_label_furniture/case.yaml',tmp_path/'input')
    pool=candidate_pool(drawing);plan=known_test_plan(drawing,pool)
    note=next(e for e in drawing['entities'] if e.get('text')=='FURNITURE / DESK')
    ignored=next(r for r in plan['candidates'] if r['decision']=='ignore')
    ignored['label_entity_id']=note['entity_id'];ignored['evidence_entity_ids'].append(note['entity_id'])
    validate_plan(plan,pool,drawing)
    drawing['understanding_plan']=plan
    predicted=recognize(drawing,'test',mode='fusion')
    assert len(predicted)==13 and all(p['label']!='FURNITURE / DESK' for p in predicted)
    assert len(drawing['excluded_candidates'])==1

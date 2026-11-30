"""Real-format regression samples plus geometry/topology invariants."""
from copy import deepcopy
import json
from pathlib import Path
import math
import ifcopenshell
import pytest
from shapely.geometry import Polygon
from bim_automodel.tianzheng import recover_objects
from bim_automodel.architectural import build_architectural_demo,column_translation
from bim_automodel.recognition import bind_topology
from bim_automodel.ifc_export import export_ifc
from bim_automodel.validation import create_ids,validate_ifc,mesh_figure
from bim_automodel.evaluation import metrics
from bim_automodel.costs import estimate_usage


@pytest.fixture
def source_payload():
    return json.loads((Path(__file__).parent/'fixtures/tch_ac1024_subset.json').read_text())


def test_original_custom_source_fields_are_recovered_without_schedule(source_payload):
    entities,report=recover_objects(source_payload,'source.dwg')
    assert report['recovered_class_counts']=={'TCH_WALL':1,'TCH_OPENING':2,'TCH_COLUMN':1,'TCH_TEXT':1}
    assert report['experimental'] and not report['independently_verified']
    column=next(e for e in entities if e['custom_class']=='TCH_COLUMN')['native_component']
    assert sorted([column['length_mm'],column['width_mm']])==pytest.approx([600,600])
    assert column['height_mm']==3000
    text=next(e for e in entities if e['type']=='TEXT')
    assert text['text']=='大厅'
    opening=[e for e in entities if e['custom_class']=='TCH_OPENING']
    assert {e['native_component']['category'] for e in opening}=={'door','window'}
    assert all(e['custom_payload_sha256'] and e.get('field_offsets') for e in opening)
    scaled,_=recover_objects(source_payload,'source.dwg',10.)
    scaled_col=next(e for e in scaled if e['custom_class']=='TCH_COLUMN')['native_component']
    assert scaled_col['height_mm']==30000


def test_unknown_layout_and_nested_source_are_inventory_not_guessed(source_payload):
    wall=next(e for e in source_payload['OBJECTS'] if e.get('type')==526)
    wall['unknown_bits']='07000000000000'+wall['unknown_bits'][14:]
    column=next(e for e in source_payload['OBJECTS'] if e.get('type')==525)
    column['entmode']=0
    entities,report=recover_objects(source_payload,'source.dwg')
    assert not any(e['custom_class'] in ('TCH_WALL','TCH_COLUMN') for e in entities)
    assert report['unrecovered_count']==2
    assert all(o['reason'] for o in report['objects'] if o['status']=='unsupported')


def test_native_window_cuts_whole_wall_while_frame_keeps_original_depth(source_payload,tmp_path):
    # The source door is on another wall, so use the co-located wall/window and column.
    source_payload['OBJECTS']=[o for o in source_payload['OBJECTS'] if o.get('handle',[])[-1]!=262]
    entities,_=recover_objects(source_payload,'source.dwg')
    drawing=dict(source_file='source.dwg',entities=entities,unit_scale_to_mm=1.,dataset_kind='user_supplied_unverified')
    components,metadata=build_architectural_demo(drawing,'native')
    edges=bind_topology(components)
    window=next(c for c in components if c['category']=='window')
    assert window['width_mm']==100 and window['host_id']
    assert Polygon(window['opening_geometry']['footprint_mm']).area==pytest.approx(1500*200.2,rel=1e-6)
    assert export_ifc(components,tmp_path/'model.ifc','native',edges,modeling_metadata=metadata)==3
    create_ids(tmp_path/'minimum.ids')
    check=validate_ifc(tmp_path/'model.ifc',tmp_path,tmp_path/'minimum.ids')
    assert check['passed']
    meshes=json.loads((tmp_path/'meshes.json').read_text())
    assert next(m for m in meshes if m['category']=='wall')['volume_m3']==pytest.approx(17.2*.2*3-1.5*.2*2.4,rel=1e-5)
    assert next(m for m in meshes if m['category']=='window')['volume_m3']==pytest.approx(1.5*.1*2.4,rel=1e-5)
    model=ifcopenshell.open(str(tmp_path/'model.ifc'))
    assert len(model.by_type('IfcRelVoidsElement'))==len(model.by_type('IfcRelFillsElement'))==1
    assert len(mesh_figure(meshes+meshes).data)==3


def column(x,y,identity):
    return dict(category='column',footprint_mm=[[x,y],[x+400,y],[x+400,y+400],[x,y+400]],source_entity_ids=[identity])


def test_floor_alignment_requires_unique_noncollinear_source_support():
    centers=[(0,0),(4000,0),(0,7200),(17000,15000)]
    a=[column(x,y,f'a{i}') for i,(x,y) in enumerate(centers)]
    b=[column(x+1250,y-42000,f'b{i}') for i,(x,y) in enumerate(centers)]
    alignment=column_translation(a,b)
    assert alignment['translation_mm']==pytest.approx([-1250,42000])
    assert alignment['matched_columns']==4 and alignment['max_residual_mm']<1e-6
    line=[column(i*4000,0,str(i)) for i in range(4)]
    assert column_translation(line,line) is None
    assert column_translation(a,[column(0,0,'x'),column(6000,0,'y'),column(0,17000,'z')]) is None


def test_assumed_dimensions_do_not_improve_reported_dimension_accuracy():
    source=dict(category='wall',case_id='x',storey_id='L1',component_id='x',footprint_mm=[[0,0],[4000,0],[4000,200],[0,200]],length_mm=4000,width_mm=200,height_mm=3000,z_mm=0)
    pred={**source,'dimension_evidence':[{'field':'height_mm','source_type':'DEMO_PARAMETER'}]}
    rows,*_=metrics([pred],[source])
    overall=rows[-1]
    assert overall['f1']==1 and overall['height_mm_mae'] is None and overall['height_mm_coverage']==0
    assert overall['information_extraction_accuracy']==pytest.approx(.75)


def test_cost_range_uses_cache_tokens_and_labels_invoice_uncertainty(monkeypatch):
    monkeypatch.delenv('LLM_INPUT_USD_PER_MILLION',raising=False);monkeypatch.delenv('LLM_OUTPUT_USD_PER_MILLION',raising=False)
    result=estimate_usage({'prompt_tokens':1000,'prompt_cache_hit_tokens':900,'prompt_cache_miss_tokens':100,'completion_tokens':100},'deepseek-flash','https://api.deepseek.com/chat/completions')
    assert result['estimated_usd_low']==pytest.approx((900*.003+100*.15+100*.6)/1e6)
    assert result['estimated_usd']==pytest.approx(result['estimated_usd_low']*2)
    assert result['cost_basis']=='published_rate_upper_bound_not_invoice'
    assert estimate_usage(None,'deepseek-flash','https://api.deepseek.com')['estimated_usd'] is None


def test_three_native_plans_align_in_ifc_and_keep_height_assumption_separate(source_payload,tmp_path):
    from bim_automodel.recognition import rectangle
    sample=next(e for e in recover_objects(source_payload,'source.dwg')[0] if e.get('custom_class')=='TCH_COLUMN')
    entities=[]
    for floor in range(3):
        dy=-40000*floor
        entities.extend([
            dict(uid=f'frame{floor}',entity_id=f'frame{floor}',type='LWPOLYLINE',layer='S_TTLB_SYMB',closed=True,
                points_mm=[[0,dy,0],[30000,dy,0],[30000,dy+24000,0],[0,dy+24000,0]]),
            dict(uid=f'title{floor}',entity_id=f'title{floor}',type='TEXT',layer='TEXT',text=f'{floor+1}层平面图',points_mm=[[20000,dy+20000,0]])])
        for i,(x,y) in enumerate([(1000,1000),(6000,1000),(1000,8500),(17000,16000)]):
            points=[[x,y+dy,0],[x+600,y+dy,0],[x+600,y+dy+600,0],[x,y+dy+600,0]]
            entity=deepcopy(sample);entity.update(uid=f'{floor}/{i}',entity_id=f'C{floor}_{i}',points_mm=points)
            entity['native_component']={**rectangle(points),'height_mm':3000,'z_mm':0,'category':'column'}
            entities.append(entity)
    drawing=dict(source_file='source.dwg',entities=entities,unit_scale_to_mm=1.,dataset_kind='user_supplied_unverified')
    components,metadata=build_architectural_demo(drawing,'levels',{'storey_height_mm':4200})
    assert len(components)==12 and metadata['selected_region']['region_id']=='building'
    assert sorted({c['z_mm'] for c in components})==[0,4200,8400]
    assert all(c['height_mm']==3000 for c in components)
    assert all(any(e['source_type']=='DEMO_PARAMETER' for e in c['dimension_evidence'] if e['field']=='z_mm') for c in components if c['z_mm'])
    export_ifc(components,tmp_path/'model.ifc','levels',modeling_metadata=metadata)
    model=ifcopenshell.open(str(tmp_path/'model.ifc'))
    assert sorted(s.Elevation for s in model.by_type('IfcBuildingStorey'))==[0,4.2,8.4]


def test_group_ai_can_exclude_source_furniture_but_cannot_supply_geometry(source_payload,tmp_path,monkeypatch):
    from PIL import Image
    from bim_automodel import architectural_ai
    entities,_=recover_objects(source_payload,'source.dwg')
    sample=deepcopy(next(e for e in entities if e.get('custom_class')=='TCH_WALL'))
    sample.update(uid='tch/FURN',entity_id='FURN',layer='家具');entities.append(sample)
    drawing=dict(source_file='source.dwg',entities=entities,unit_scale_to_mm=1.,dataset_kind='user_supplied_unverified')
    components,meta=build_architectural_demo(drawing,'native');drawing['architectural_demo']=meta
    assert not any(c['layer']=='家具' for c in components)
    assert any(e['source_entity_path']=='tch/FURN' for e in meta['rejected_source_entities'])
    # Exercise AI exclusion validation independently of the earlier deterministic screen.
    furniture=deepcopy(next(c for c in components if c['category']=='wall'))
    furniture.update(component_id='furniture',candidate_uid='tch/FURN',source_entity_ids=['FURN'],layer='家具')
    components.append(furniture)
    baseline={c['candidate_uid']:deepcopy(c['footprint_mm']) for c in components}
    Image.new('RGB',(100,100)).save(tmp_path/'plan.png')
    monkeypatch.setenv('LLM_API_KEY','test');monkeypatch.setenv('LLM_MODEL','test-model')
    proposals=[]
    def request(prompt,context,image,settings,accept,stage,tools):
        assert context['output_schema']==architectural_ai.SCHEMA
        assert all(g['can_ignore']==(g['layer']=='家具') for g in context['groups'])
        payload={'groups':[dict(group_id=g['group_id'],decision='ignore' if g['layer']=='家具' else 'include',
            category=g['source_category'],confidence=.9,evidence_entity_ids=g['source_entity_ids'][:1],reason='source layer and type') for g in context['groups']], 'issues':[]}
        accept(payload);proposals.append(payload)
        return [dict(status='success',response=payload)]
    monkeypatch.setattr(architectural_ai,'request_json',request)
    log=architectural_ai.review_architecture(components,drawing,tmp_path,True)
    assert log['status']=='success' and not any(c['layer']=='家具' for c in components)
    assert drawing['excluded_candidates'][0]['candidate_uid']=='tch/FURN'
    assert all(c['footprint_mm']==baseline[c['candidate_uid']] for c in components)
    assert not log['geometry_from_llm']
    bad=deepcopy(proposals[0]);bad['groups'][0]['height_mm']=9999
    from jsonschema import validate,ValidationError
    with pytest.raises(ValidationError):validate(bad,architectural_ai.SCHEMA)


def test_split_collinear_wall_and_unclassified_source_opening_have_real_voids(source_payload,tmp_path):
    from bim_automodel.recognition import rectangle
    entities,_=recover_objects(source_payload,'source.dwg')
    drawing=dict(source_file='source.dwg',entities=entities,unit_scale_to_mm=1.,dataset_kind='user_supplied_unverified')
    base,_=build_architectural_demo(drawing,'native')
    template=next(c for c in base if c['category']=='wall')
    def component(identity,category,x,y,l,w,h):
        p=[[x,y,0],[x+l,y,0],[x+l,y+w,0],[x,y+w,0]]
        return {**deepcopy(template),**rectangle(p),'component_id':identity,'candidate_uid':identity,
            'label':identity,'category':category,'source_entity_ids':[identity],'source_entity_paths':[identity],
            'height_mm':h,'z_mm':0,'storey_id':'L1','geometry_status':'resolved','is_untyped_opening':False}
    wall1=component('a','wall',0,0,2500,200,3000)
    wall2=component('b','wall',2500,0,2500,200,3000)
    window=component('w','window',1450,50,2100,100,2400)
    unknown=component('u','unknown',500,50,900,100,2100);unknown['is_untyped_opening']=True
    items=[wall1,wall2,window,unknown];edges=bind_topology(items)
    assert len(items)==3
    wall=next(c for c in items if c['category']=='wall')
    assert wall['source_entity_ids']==['a','b'] and wall['length_mm']==pytest.approx(5000)
    assert unknown['geometry_status']=='unclassified_opening' and unknown['host_id']
    assert window['host_id']==wall['component_id']
    repeated=bind_topology(items)
    assert repeated==edges
    assert unknown['geometry_status']=='unclassified_opening' and unknown['host_id']==wall['component_id']
    assert export_ifc(items,tmp_path/'model.ifc','voids',edges)==3
    create_ids(tmp_path/'minimum.ids')
    check=validate_ifc(tmp_path/'model.ifc',tmp_path,tmp_path/'minimum.ids')
    assert check['passed'] and len(check['unclassified_openings'])==1
    meshes=json.loads((tmp_path/'meshes.json').read_text())
    assert next(m for m in meshes if m['category']=='wall')['volume_m3']==pytest.approx(5*.2*3-2.1*.2*2.4-.9*.2*2.1,rel=1e-5)
    model=ifcopenshell.open(str(tmp_path/'model.ifc'))
    assert len(model.by_type('IfcOpeningElement'))==2 and len(model.by_type('IfcWindow'))==1 and not model.by_type('IfcDoor')


def test_human_timer_records_actual_duration_and_leaves_unreported_counts_empty(tmp_path,monkeypatch):
    from datetime import datetime,timedelta
    from zoneinfo import ZoneInfo
    from bim_automodel import human
    start=datetime(2026,11,25,10,0,tzinfo=ZoneInfo('Asia/Shanghai'))
    monkeypatch.setattr(human,'now',lambda:start)
    session=human.start_session(tmp_path,'case','test operator','synthetic timer verification',100.)
    monkeypatch.setattr(human,'now',lambda:start+timedelta(minutes=30))
    result=human.stop_session(tmp_path,session['session_id'])
    assert result['elapsed_minutes']==30 and result['estimated_labor_cost_cny']==50
    assert result['correct_components'] is result['incorrect_components'] is None
    with pytest.raises(ValueError,match='already stopped'):human.stop_session(tmp_path,session['session_id'])

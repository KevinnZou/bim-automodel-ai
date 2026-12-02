from copy import deepcopy
import json
from pathlib import Path
import ifcopenshell
import pytest
from PIL import Image
from shapely.geometry import box
from bim_automodel import architectural_ai,drawing_intake
from bim_automodel.extended_building import make_component
from bim_automodel.furniture import detect_furniture,review_furniture
from bim_automodel.ifc_export import export_ifc
from bim_automodel.llm_config import ModelConfig,model_scope
from bim_automodel.plan_semantics import apply_decisions,group_registered_plans


def entity(uid,points,layer='G',kind='LWPOLYLINE',closed=True):
    return dict(uid=uid,entity_id=uid,type=kind,layer=layer,points_mm=[[*p,0.] for p in points],
                source_file='test.dxf',status='parsed',closed=closed,block_path=[])


def test_visually_inspected_weak_layer_correction_affects_recognition_only():
    a=entity('a',[(0,0),(600,0),(600,300),(0,300)],'WALL')
    b=entity('b',[(1000,0),(1600,0),(1600,300),(1000,300)],'WALL')
    original=deepcopy([a,b]);drawing=dict(source_file='test.dxf',entities=[a,b]);groups=drawing_intake.source_groups(drawing)
    gid=next(iter(groups));item=dict(group_id=gid,role='furniture',scope='entities',confidence=.96,evidence_uids=['a'],reason='已查看源图桌面与座椅细节')
    payload=dict(summary='test',concerns=[],groups=[item])
    assert not drawing_intake.apply_plan(payload,groups,True,set())['applied']
    assert drawing_intake.apply_plan(payload,groups,True,{'a'})['applied']
    from bim_automodel.architectural import entity_architectural_category
    assert entity_architectural_category(a) is None and entity_architectural_category(b)=='wall'
    assert [{k:v for k,v in e.items() if k!='intake_hint'} for e in [a,b]]==original


def test_ai_opening_classification_changes_actual_ifc_without_new_dimensions(tmp_path,monkeypatch):
    e=entity('opening',[(0,0),(900,0),(900,150),(0,150)],'WINDOW')
    e.update(native_component=dict(category='unknown',footprint_mm=[p[:2] for p in e['points_mm']]),custom_class='TCH_OPENING',source_family='opaque')
    c=make_component(box(0,0,900,150),'unknown',dict(label='L1',elevation_mm=0),[e],'test','source_custom_object',0,2100)
    c.update(candidate_uid=e['uid'],is_untyped_opening=True,source_schedule_category=None)
    drawing=dict(source_file='test.dxf',dataset_kind='user_supplied_unverified',entities=[e],architectural_demo=dict(selected_region={'region_id':'p1'}))
    Image.new('RGB',(100,100),'white').save(tmp_path/'plan.png');before=deepcopy(c)
    def request(prompt,context,image,settings,accept,stage,tools):
        assert isinstance(image,list) and len(image)==2
        g=context['groups'][0];assert g['category_policy']=='untyped_opening'
        payload=dict(groups=[dict(group_id=g['group_id'],decision='include',category='door',confidence=.95,evidence_entity_ids=['opening'],reason='源图门扇开向')],issues=[])
        accept(payload);return [dict(status='success',response=payload)]
    monkeypatch.setattr(architectural_ai,'request_json',request)
    with model_scope(ModelConfig('test')):log=architectural_ai.review_architecture([c],drawing,tmp_path,True,dict(deep_recognition=True,source_tools=False))
    assert c['category']=='door' and not c['is_untyped_opening']
    assert c['semantic_confidence']==.95
    for field in ('footprint_mm','x_mm','y_mm','z_mm','height_mm','length_mm','width_mm'):assert c[field]==before[field]
    assert len(log['adopted_category_changes'])==1
    wall_source=entity('wall',[(0,0),(3000,0),(3000,200),(0,200)],'WALL')
    wall=make_component(box(0,0,3000,200),'wall',dict(label='L1',elevation_mm=0),[wall_source],'test','source_wall',0,3000)
    from bim_automodel.recognition import bind_topology
    items=[wall,c];topology=bind_topology(items)
    export_ifc(items,tmp_path/'model.ifc','test',topology)
    model=ifcopenshell.open(str(tmp_path/'model.ifc'));assert len(model.by_type('IfcDoor'))==1


def furniture_source():
    rows=[entity('outer',[(0,0),(1800,0),(1800,2000),(0,2000)]),
          entity('pillow',[(100,1500),(1700,1500),(1700,1900),(100,1900)]),
          entity('blanket',[(0,700),(1800,700)],kind='LINE',closed=False)]
    return dict(source_file='test.dxf',dataset_kind='user_supplied_unverified',entities=rows)


def furniture_metadata():return dict(storeys=[dict(label='L1',elevation_mm=0,alignment={'translation_mm':[0,0]})])


def test_ai_source_membership_recovers_missing_furniture_from_neutral_layer():
    drawing=furniture_source();meta=furniture_metadata();interior=dict(spaces=[])
    assert not detect_furniture(drawing,[],interior,meta)['items']
    drawing['intake_objects']=[dict(object_id='O1',role='furniture',kind='bed',source_uids=['outer','pillow','blanket'],confidence=.95,reason='床体与枕头源线条')]
    result=detect_furniture(drawing,[],interior,meta)
    assert len(result['items'])==1
    c=result['items'][0];assert c['furniture_kind']=='bed' and c['ai_source_object']['object_id']=='O1'
    assert c['length_mm']*c['width_mm']==pytest.approx(1800*2000)
    assert set(c['source_entity_paths'])=={'outer','pillow','blanket'}
    # An open outer wire is never completed by model-provided coordinates.
    drawing['entities'][0].update(type='LINE',closed=False,points_mm=[[0,0,0],[1800,0,0]])
    assert not detect_furniture(drawing,[],interior,meta)['items']


def test_furniture_vision_can_correct_weak_guess_and_preserves_footprint(tmp_path,monkeypatch):
    drawing=furniture_source();drawing['intake_objects']=[dict(object_id='O1',role='furniture',kind='unknown',source_uids=['outer','pillow','blanket'],confidence=.95,reason='源图家具')]
    result=detect_furniture(drawing,[],dict(spaces=[]),furniture_metadata());c=result['items'][0]
    c.update(furniture_kind='chair',type_basis='symbol_library_inference_requires_review');before=deepcopy(c['footprint_mm'])
    def request(prompt,context,image,settings,accept,stage):
        assert isinstance(image,list) and image[0].name=='furniture-batch-001.png'
        assert Image.open(image[0]).size[0]>=1000
        g=context['groups'][0];assert not g['source_type_locked']
        p=dict(groups=[dict(group_id=g['group_id'],kind='bed',confidence=.96,evidence_entity_ids=g['evidence_entity_ids'][:1],reason='源图枕头与床体')])
        accept(p);return [dict(status='success',response=p)]
    monkeypatch.setattr('bim_automodel.llm.request_json',request)
    with model_scope(ModelConfig('test')):log=review_furniture(result,tmp_path,True,dict(deep_recognition=True,furniture_require_detail=True))
    assert c['furniture_kind']=='bed' and c['footprint_mm']==before and log['adopted_type_changes'][0]['before']=='chair'
    assert c['semantic_confidence']==.96
    export_ifc([],tmp_path/'model.ifc','test',furniture=result)
    assert ifcopenshell.open(str(tmp_path/'model.ifc')).by_type('IfcFurniture')[0].PredefinedType=='BED'


def test_ai_building_floor_grouping_requires_local_registration_and_exports_storeys(tmp_path):
    regions=[dict(region_id=f'p{i}',label=f'{"一" if i==1 else "二"}层平面图',source_title=f'{"一" if i==1 else "二"}层平面图',title_uid=f't{i}',bounds=[(i-1)*10000,0,(i-1)*10000+7000,7000]) for i in (1,2)]
    texts=[dict(uid='t1',entity_id='t1',text='一层平面图'),dict(uid='t2',entity_id='t2',text='二层平面图'),dict(uid='H',entity_id='H',text='测试办公楼')]
    decisions=[dict(region_id=f'p{i}',kind='floor',building_ref='H',floor_order=i,confidence=.95,evidence_uids=[f't{i}','H'],reason='同栋楼层标题') for i in (1,2)]
    drawing=dict(source_file='test.dxf',entities=texts)
    applied,rejected=apply_decisions(drawing,decisions,regions,[texts[-1]])
    assert len(applied)==2 and not rejected;drawing['ai_plan_decisions']=applied
    components=[];levels=[]
    for i in (1,2):
        level=dict(label=f'L{i}',region_id=f'p{i}',elevation_mm=0,alignment={'translation_mm':[0,0]});levels.append(level)
        for j,(x,y) in enumerate([(0,0),(6000,0),(0,6000)]):
            x+=(i-1)*10000;e=entity(f'c{i}{j}',[(x,y),(x+300,y),(x+300,y+300),(x,y+300)])
            components.append(make_component(box(x,y,x+300,y+300),'column',level,[e],'test','source_columns',0,3000))
    meta=dict(storeys=levels,available_regions=regions,all_independent_plans=True)
    bad=deepcopy(components);bad[-1]['footprint_mm'][0][0]+=2000
    before=deepcopy(bad);assert not group_registered_plans(bad,deepcopy(meta),drawing,{}) and bad==before
    assert group_registered_plans(components,meta,drawing,{})
    assert components[3]['x_mm']==pytest.approx(0) and components[3]['z_mm']==3000
    export_ifc(components,tmp_path/'model.ifc','test',modeling_metadata=meta)
    model=ifcopenshell.open(str(tmp_path/'model.ifc'))
    assert len(model.by_type('IfcBuilding'))==1 and len(model.by_type('IfcBuildingStorey'))==2


def test_plan_decisions_cannot_invent_dimensions_or_conflict_with_floor_titles():
    d=dict(source_file='t',entities=[dict(uid='t1')]);regions=[dict(region_id='p1',source_title='一层平面图',title_uid='t1')]
    proposal=dict(region_id='p1',kind='floor',building_ref='p1',floor_order=2,confidence=.99,evidence_uids=['t1'],reason='test')
    accepted,rejected=apply_decisions(d,[proposal],regions,[]);assert not accepted and rejected
    proposal['height_mm']=4000
    with pytest.raises(Exception):apply_decisions(d,[proposal],regions,[])


def test_independent_region_refs_do_not_override_registered_native_floor_geometry(monkeypatch):
    from bim_automodel import architectural
    rows=[]
    regions=[]
    for i in (1,2):
        shift=(i-1)*10000;poly=box(shift-100,-100,shift+7000,7000)
        regions.append(dict(region_id=f'p{i}',label=f'{"一" if i==1 else "二"}层平面图',bounds=list(poly.bounds),boundary_mm=list(map(list,poly.exterior.coords)),frame_entity_ids=[],title_entity_id=None,
            ai_plan_decision=dict(kind='floor',building_ref=f'p{i}',floor_order=i)))
        for j,(x,y) in enumerate([(0,0),(6000,0),(0,6000)]):
            x+=shift;e=entity(f'c{i}{j}',[(x,y),(x+300,y),(x+300,y+300),(x,y+300)],'COLUMN')
            e.update(custom_class='TCH_COLUMN',custom_layout='test',adapter_version='test',field_offsets={},source_family='column',
                native_component=dict(category='column',footprint_kind='polygon',footprint_mm=[p[:2] for p in e['points_mm']],footprint_holes_mm=[],x_mm=x,y_mm=y,z_mm=0.,length_mm=300.,width_mm=300.,height_mm=3000.,rotation_deg=0.))
            rows.append(e)
    monkeypatch.setattr(architectural,'plan_regions',lambda _:deepcopy(regions))
    drawing=dict(source_file='test.dxf',entities=rows,unit_scale_to_mm=1.)
    components,meta=architectural.build_native_architecture(drawing,'test',{},architectural.DEFAULTS)
    assert len(components)==6 and len(meta['storeys'])==2
    assert components[3]['z_mm']==3000 and components[3]['x_mm']==pytest.approx(0)


def test_deep_region_schema_preserves_source_titles_and_proposes_all_shared_anchors():
    from bim_automodel.plan_semantics import inventory
    drawing=dict(source_file='test.dxf',entities=[entity('wall',[(0,0),(7000,0),(7000,200),(0,200)],'WALL')])
    regions,headings=inventory(drawing)
    assert set(regions[0]['allowed_building_refs'])=={r['region_id'] for r in regions}
    proposal=dict(region_id='p1',kind='section',building_ref=None,floor_order=None,confidence=.99,evidence_uids=['t1'],reason='wrong')
    accepted,rejected=apply_decisions(dict(entities=[dict(uid='t1')]),[proposal],[dict(region_id='p1',source_title='二层平面图',title_uid='t1')],[])
    assert not accepted and rejected[0]['rejection']=='EXPLICIT_FLOOR_TITLE_ROLE_CONFLICT'


def test_source_object_plan_drives_real_beam_ifc_from_neutral_linework(tmp_path,monkeypatch):
    import ezdxf
    from bim_automodel.pipeline import run_batch
    doc=ezdxf.new();doc.units=4;m=doc.modelspace()
    for a,b in [((0,0),(6000,0)),((6000,0),(6000,250)),((6000,250),(0,250)),((0,250),(0,0))]:m.add_line(a,b)
    path=tmp_path/'neutral_beam.dxf';doc.saveas(path)
    monkeypatch.setattr('bim_automodel.architectural_ai.review_architecture',lambda *a,**k:dict(status='not_run',calls=[]))
    monkeypatch.setattr('bim_automodel.furniture.review_furniture',lambda *a,**k:dict(status='not_run',calls=[]))
    def request(prompt,context,image,settings,accept,stage,source_tools=None):
        assert stage=='drawing_intake'
        g=next(g for g in context['source_groups'] if g['type']=='LINE')
        p=dict(summary='源线围合梁截面平面',concerns=['高度采用本地演示参数'],regions=[],groups=[],objects=[dict(object_id='B1',role='beam',kind='unknown',confidence=.95,source_uids=[e['uid'] for e in g['samples']],reason='四条实际源线构成窄长闭合轮廓')])
        accept(p);return [dict(status='success',response=p)]
    monkeypatch.setattr('bim_automodel.llm.request_json',request)
    with model_scope(ModelConfig('test')):run=run_batch([path],output_root=tmp_path/'runs',classroom=True,mode='fusion',allow_cloud=True)
    report=json.loads((run/'manifest.json').read_text());c=report['cases'][0]
    assert c['status']=='completed' and c['validation_passed'] and not c['reference_only']
    model=ifcopenshell.open(str(run/'cases'/c['case_id']/'model.ifc'))
    assert len(model.by_type('IfcBeam'))==1
    predictions=json.loads((run/'cases'/c['case_id']/'predictions.json').read_text())
    beam=next(p for p in predictions if p['category']=='beam')
    assert beam['length_mm']==6000 and beam['width_mm']==250 and beam['height_mm']==500


@pytest.mark.parametrize('assembly',[False,True])
@pytest.mark.parametrize('retained_kind',['unknown','chair'])
def test_tiny_source_fragments_cannot_become_full_beds(tmp_path,monkeypatch,assembly,retained_kind):
    drawing=furniture_source()
    for e in drawing['entities']:
        e['points_mm']=[[v*.2 for v in p] for p in e['points_mm']]
    drawing['intake_objects']=[dict(object_id='tiny',role='furniture',kind='bed' if assembly else 'unknown',source_uids=['outer','pillow','blanket'],confidence=.98,reason='Small glyph looks like a bed')]
    result=detect_furniture(drawing,[],dict(spaces=[]),furniture_metadata());c=result['items'][0];before=deepcopy(c['footprint_mm'])
    assert c['furniture_kind']=='unknown'
    assert c['semantic_confidence'] is None
    prior_score=.72 if retained_kind=='chair' else None
    c.update(furniture_kind=retained_kind,semantic_confidence=prior_score)
    def request(prompt,context,image,settings,accept,stage):
        g=context['groups'][0];p=dict(groups=[dict(group_id=g['group_id'],kind='bed',confidence=.99,evidence_entity_ids=g['evidence_entity_ids'][:1],reason='Visible pillow-like line')]);accept(p);return [dict(status='success',response=p)]
    monkeypatch.setattr('bim_automodel.llm.request_json',request)
    with model_scope(ModelConfig('test')):log=review_furniture(result,tmp_path,True,dict(deep_recognition=True,furniture_require_detail=True))
    assert c['furniture_kind']==retained_kind and c['footprint_mm']==before
    assert c['semantic_confidence']==prior_score and c['semantic_review']['confidence']==.99
    assert log['adoption_rejections'][0]['reason']=='SOURCE_SIZE_INCOMPATIBLE_WITH_TYPE'
    export_ifc([],tmp_path/'tiny.ifc','test',furniture=result)
    assert all(e.PredefinedType!='BED' for e in ifcopenshell.open(str(tmp_path/'tiny.ifc')).by_type('IfcFurniture'))


@pytest.mark.parametrize('decision,category,score',[('include','door',.6),('uncertain','door',.99),('include','unknown',.99)])
def test_unadopted_architecture_proposal_cannot_score_retained_category(tmp_path,monkeypatch,decision,category,score):
    e=entity('opening',[(0,0),(900,0),(900,150),(0,150)],'WINDOW')
    c=make_component(box(0,0,900,150),'unknown',dict(label='L1',elevation_mm=0),[e],'test','source_custom_object',0,2100)
    c.update(candidate_uid=e['uid'],is_untyped_opening=True,source_schedule_category=None)
    drawing=dict(source_file='test.dxf',dataset_kind='user_supplied_unverified',entities=[e],architectural_demo=dict(selected_region={'region_id':'p1'}))
    Image.new('RGB',(100,100),'white').save(tmp_path/'plan.png')
    def request(prompt,context,image,settings,accept,stage,tools):
        p=dict(groups=[dict(group_id=context['groups'][0]['group_id'],decision=decision,category=category,confidence=score,evidence_entity_ids=['opening'],reason='uncertain opening')],issues=[])
        accept(p);return [dict(status='success',response=p)]
    monkeypatch.setattr(architectural_ai,'request_json',request)
    with model_scope(ModelConfig('test')):architectural_ai.review_architecture([c],drawing,tmp_path,True,dict(deep_recognition=True,source_tools=False))
    assert c['category']=='unknown' and c['semantic_confidence'] is None
    assert c['confidence_basis']=='source_or_explicit_completion_requires_review'
    assert c['semantic_review']['confidence']==score


def test_bad_plan_uid_feedback_identifies_the_region_and_real_title():
    proposal=dict(region_id='p1',kind='floor',building_ref='p1',floor_order=1,confidence=.95,evidence_uids=['wrong-handle'],reason='test')
    with pytest.raises(ValueError) as error:
        apply_decisions(dict(entities=[dict(uid='block/title')]),[proposal],
                        [dict(region_id='p1',title_uid='block/title')],[])
    message=str(error.value)
    assert 'p1' in message and 'wrong-handle' in message and 'block/title' in message

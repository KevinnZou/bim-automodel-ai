"""Read-only query plans: LLM interprets intent; Python selects and computes.

No free-form model answer is used as a count, area, dimension or location.
"""
from .llm_config import model_config
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import uuid

from dotenv import load_dotenv
from jsonschema import validate
from .common import dump_json
from .inspection import LABELS
from .interior import polygon_of

ROOT=Path(__file__).resolve().parents[2]
PROMPT=ROOT/'prompts/model-query-v1.txt'
KINDS=dict(table='桌',chair='椅',cabinet='柜',sofa='沙发',unknown='待确认家具')
DEFAULT=dict(operation='list',category='all',furniture_kinds=[],storey_id=None,space_ids=[],object_ids=[],uncertain_only=False,inferred_only=False,name_contains=None)
SCHEMA={'type':'object','additionalProperties':False,'required':list(DEFAULT),'properties':{
    'operation':{'enum':['count','list','locate','area','summary','unsupported']},'category':{'enum':['all','building',*LABELS]},
    'furniture_kinds':{'type':'array','uniqueItems':True,'items':{'enum':list(KINDS)}},
    'storey_id':{'type':['string','null']},'space_ids':{'type':'array','uniqueItems':True,'items':{'type':'string'}},
    'object_ids':{'type':'array','uniqueItems':True,'items':{'type':'string'},'maxItems':200},
    'uncertain_only':{'type':'boolean'},'inferred_only':{'type':'boolean'},'name_contains':{'type':['string','null']}}}


def compact(s):return re.sub(r'\s+','',s).casefold()


def floor_number(text):
    if '首层' in text or '首楼' in text:return 1
    match=re.search(r'(?:第)?([一二三四五六七八九十\d]+)(?:层|楼|F)',text,re.I)
    if not match:return None
    value=match[1]
    if value.isdigit():return int(value)
    return {'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10}.get(value)


def local_plan(question,catalog,previous=None):
    if not question.strip() or len(question)>500:raise ValueError('问题应为 1–500 个字符。')
    q=compact(question);plan=dict(DEFAULT);plan.update({k:[] for k in ('furniture_kinds','space_ids','object_ids')})
    if previous and re.match(r'^(其中|这些|它们|再查|那其中)',q):
        plan.update({k:previous[k] for k in ('category','furniture_kinds','storey_id','space_ids','object_ids')})
    if re.search(r'删除|改动|修改|移动|挪动|新增|生成|布置方案|优化布局|执行|运行代码|造价|规范|承重|建筑面积|体积',q):return {**plan,'operation':'unsupported'}
    explicit=floor_number(q);levels=list(dict.fromkeys(c['storey_id'] for c in catalog.values()))
    exact=[sid for sid in levels if compact(sid) in q]
    if exact:plan['storey_id']=max(exact,key=len)
    elif explicit is not None:
        matches=[sid for sid in levels if floor_number(sid)==explicit]
        if len(matches)!=1:raise ValueError(f'当前结果没有可唯一对应的第 {explicit} 层，请从已有楼层中选择。')
        plan['storey_id']=matches[0]
    spaces=[c for c in catalog.values() if c['category']=='space']
    matched=[s for s in spaces if any(compact(name) in q for name in [s['label'],*s.get('source_names',[])] if len(name)>=2)
        and (not plan['storey_id'] or s['storey_id']==plan['storey_id'])]
    # Prefer the longest explicitly named room, e.g. 多功能厅 over a shorter alias.
    if matched:plan['space_ids']=[s['component_id'] for s in matched]
    plan['uncertain_only']=bool(re.search(r'待确认|不确定|未确认|待核对|类型不明',q))
    plan['inferred_only']=bool(re.search(r'推断|猜测|需核对|待核对',q))
    if re.search(r'需核对|待核对',q):plan['uncertain_only']=True
    kinds={'table':r'桌|desk|table','chair':r'椅|chair|seat','cabinet':r'柜|cabinet','sofa':r'沙发|sofa'}
    selected=[kind for kind,pattern in kinds.items() if re.search(pattern,q)]
    if selected:plan.update(category='furniture',furniture_kinds=selected)
    elif '家具' in q:plan.update(category='furniture',furniture_kinds=[])
    elif '建筑构件' in q:plan['category']='building'
    else:
        patterns={'wall':r'墙|wall','column':r'柱|column','beam':r'梁|beam','slab':r'楼板|slab','door':r'门(?!厅)|door','window':r'窗|window','space':r'房间|空间|面积|room'}
        # Remove source room names before classifying 门厅 / 柱... room labels.
        remainder=q
        for s in matched:
            for name in [s['label'],*s.get('source_names',[])]:remainder=remainder.replace(compact(name),'')
        categories=[category for category,pattern in patterns.items() if re.search(pattern,remainder)]
        if len(categories)==1:plan['category']=categories[0]
        elif len(categories)>1:plan['operation']='unsupported';return plan
    identities=[c['component_id'] for c in catalog.values() if compact(c['component_id']) in q or (c['category']!='space' and len(c['label'])>=3 and compact(c['label']) in q)]
    if identities:plan['object_ids']=identities
    if '面积' in q:
        if selected:return {**plan,'operation':'unsupported'}
        plan.update(category='space',operation='area')
    elif re.search(r'概况|概览|汇总|总结',q):plan['operation']='summary'
    elif re.search(r'多少|几把|几张|几个|几间|几樘|几扇|数量|统计|count',q):plan['operation']='count'
    elif re.search(r'定位|在哪|哪里|位置|查看|尺寸|高度|多高|多长|多宽|locate',q):plan['operation']='locate'
    elif re.search(r'哪些|列出|待确认|不确定|未确认|待核对|推断',q):plan['operation']='list'
    elif not (matched or identities):plan['operation']='unsupported'
    if matched and plan['category']=='all':plan['category']='space'
    if not matched and re.search(r'(?:厨房|卫生间|[\u4e00-\u9fff]{1,8}(?:室|厅))',q):
        # A missing room must not silently turn into a whole-building count.
        raise ValueError('问题中的房间名称未匹配到当前空间，请使用空间清单中的名称。')
    return plan


def validate_plan(plan,catalog,question,baseline=None):
    validate(plan,SCHEMA)
    spaces={key:c for key,c in catalog.items() if c['category']=='space'};levels={c['storey_id'] for c in catalog.values()}
    if plan['storey_id'] is not None and plan['storey_id'] not in levels:raise ValueError('Unknown storey')
    if not set(plan['space_ids'])<=spaces.keys() or not set(plan['object_ids'])<=catalog.keys():raise ValueError('Invented object or room')
    if plan['furniture_kinds'] and plan['category']!='furniture':raise ValueError('Furniture type filter requires furniture category')
    if plan['operation']=='area' and plan['category']!='space':raise ValueError('Only source-derived net room area is supported')
    if plan['name_contains'] and compact(plan['name_contains']) not in compact(question):raise ValueError('Name filter must come from the question')
    if baseline:
        if baseline['storey_id'] and plan['storey_id']!=baseline['storey_id']:raise ValueError('Explicit floor cannot be broadened or changed')
        if baseline['space_ids'] and set(plan['space_ids'])!=set(baseline['space_ids']):raise ValueError('Explicit room scope cannot be broadened or changed')
        if baseline['object_ids'] and set(plan['object_ids'])!=set(baseline['object_ids']):raise ValueError('Explicit object scope cannot be changed')
        if baseline['category']!='all' and baseline['operation']!='unsupported' and plan['category']!=baseline['category']:raise ValueError('Explicit category cannot be changed')
        if baseline['furniture_kinds'] and set(plan['furniture_kinds'])!=set(baseline['furniture_kinds']):raise ValueError('Explicit furniture types cannot be changed')
    if baseline:
        for field in ('storey_id','space_ids','object_ids'):
            if baseline[field] and plan[field]!=baseline[field]:raise ValueError('Explicit source scope must not be changed')
        if baseline['operation']=='unsupported' and re.search(r'删除|修改|移动|新增|生成|执行|造价|规范|承重|建筑面积|体积',question):
            if plan['operation']!='unsupported':raise ValueError('Read-only query cannot perform this request')


def room_memberships(catalog,layout):
    result={key:set() for key in catalog};spaces=[c for c in catalog.values() if c['category']=='space']
    for s in spaces:
        sid=s['component_id'];result[sid].add(sid)
        for cid in s.get('boundary_component_ids',[]):
            if cid in result:result[cid].add(sid)
        for cid in s.get('door_ids',[]):
            if cid in result:result[cid].add(sid)
    for c in catalog.values():
        if c.get('space_id') in result:result[c['component_id']].add(c['space_id'])
        elif c['category'] not in ('wall','door','space') and c.get('footprint_mm'):
            poly=polygon_of(c)
            for s in spaces:
                if s['storey_id']==c['storey_id'] and polygon_of(s).buffer(2).intersection(poly).area>poly.area*.5:result[c['component_id']].add(s['component_id'])
    return result


def execute_plan(plan,catalog,layout=None):
    validate(plan,SCHEMA)
    if plan['operation']=='unsupported':return dict(answer='当前支持查询数量、房间净面积、尺寸和位置，以及定位待确认对象。修改模型、自动布置和规范审查尚未开放。',object_ids=[],scope='当前识别结果',counts={})
    membership=room_memberships(catalog,layout or {});items=[]
    for cid,c in catalog.items():
        category=plan['category']
        if category=='building' and c['category'] in ('space','furniture'):continue
        if category not in ('all','building') and c['category']!=category:continue
        if plan['furniture_kinds'] and c.get('furniture_kind') not in plan['furniture_kinds']:continue
        if plan['storey_id'] and c['storey_id']!=plan['storey_id']:continue
        if plan['space_ids'] and not membership[cid].intersection(plan['space_ids']):continue
        if plan['object_ids'] and cid not in plan['object_ids']:continue
        if plan['name_contains'] and compact(plan['name_contains']) not in compact(c['label']+' '+c.get('source_name','')):continue
        unknown=c.get('furniture_kind')=='unknown' or c['category']=='unknown' or c.get('geometry_status')!='resolved'
        inferred='inference' in c.get('type_basis','')
        if (plan['uncertain_only'] or plan['inferred_only']) and not ((plan['uncertain_only'] and unknown) or (plan['inferred_only'] and inferred)):continue
        items.append(c)
    scope=' / '.join([*( [plan['storey_id']] if plan['storey_id'] else []),*[f'{catalog[key]["label"]}（{catalog[key]["storey_id"]}）' for key in plan['space_ids']]]) or '整份识别结果'
    counts=dict(Counter(KINDS.get(c.get('furniture_kind'),LABELS[c['category']]) for c in items));modeled=sum(bool(c.get('ifc_guid')) for c in items)
    if plan['operation']=='area':answer=f'{scope}：{len(items)} 个闭合空间，净平面面积合计 {sum(c["area_m2"] for c in items):.2f} m²。该值不等同于建筑面积。'
    else:answer=f'{scope}：找到 {len(items)} 个对象，其中 {modeled} 个已写入 IFC。'+('分类：'+'、'.join(f'{key} {value}' for key,value in counts.items())+'。' if counts else '当前结果没有匹配项；这不代表原图一定不存在。')
    furniture=[c for c in items if c['category']=='furniture']
    if furniture:
        source=sum(c['type_basis']=='source_name' for c in furniture);inferred=sum('inference' in c['type_basis'] for c in furniture);unknown=sum(c['furniture_kind']=='unknown' for c in furniture)
        answer+=f' 家具类型依据：原图名称 {source}、推断 {inferred}、待确认 {unknown}；高度与细部造型为演示模板。'
    if plan['operation']=='locate' and len(items)==1:
        item=items[0];values=[f'{label} {item[field]:g} mm' for field,label in [('length_mm','平面长'),('width_mm','平面宽'),('height_mm','高度')] if isinstance(item.get(field),(int,float))]
        answer+=' '+item['label']+'：'+'，'.join(values)+'。'
        if item.get('height_verified') is False or any(e.get('source_type')=='DEMO_PARAMETER' and e.get('field')=='height_mm' for e in item.get('dimension_evidence',[])):answer+=' 高度为未核实的演示值。'
    focus=plan['space_ids'][0] if plan['space_ids'] else (items[0]['component_id'] if items else None)
    return dict(answer=answer,object_ids=[c['component_id'] for c in items],focus_id=focus,scope=scope,counts=counts,
        modeled_count=modeled,candidate_count=len(items),calculation='deterministic_local_result_query')


def ask_model(question,catalog,layout,out,allow_cloud=False,previous=None,settings=None):
    from .llm import request_json
    load_dotenv(ROOT/'.env',override=False);query_id=datetime.now().strftime('%Y%m%d_%H%M%S_')+uuid.uuid4().hex[:8]
    out=Path(out)/'queries'/query_id;out.mkdir(parents=True);prompt=PROMPT.read_text(encoding='utf-8');calls=[];fallback=None
    log=dict(query_id=query_id,question=question,mode='local',model=None,calls=calls,read_only=True,
        prompt_version='model-query-v1',prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),cache_used=False,
        implementation_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        result_files_sha256={name:hashlib.sha256((out.parent.parent/name).read_bytes()).hexdigest() for name in ('predictions.json','furniture.json','interior.json') if (out.parent.parent/name).is_file()})
    try:
        baseline=local_plan(question,catalog,previous);plan=baseline
        context=dict(question=question,previous_plan=previous,storeys=list(dict.fromkeys(c['storey_id'] for c in catalog.values())),
            spaces=[dict(space_id=c['component_id'],name=c['label'],source_names=c.get('source_names',[]),storey_id=c['storey_id']) for c in catalog.values() if c['category']=='space'],
            explicitly_matched_objects=[dict(object_id=key,label=catalog[key]['label']) for key in baseline['object_ids']],local_parse=baseline)
        dump_json(out/'context.json',context);(out/'prompt.txt').write_text(prompt,encoding='utf-8')
        if allow_cloud and model_config().api_key and model_config().model:
            calls=request_json(prompt,context,None,settings or dict(max_attempts=2,timeout_seconds=30),
                lambda payload:validate_plan(payload,catalog,question,baseline),'model_query')
            log.update(calls=calls,model=model_config().model)
            if calls and calls[-1]['status']=='success':plan=calls[-1]['response'];log['mode']='deepseek_intent_local_calculation'
            else:fallback='智能理解未完成，已使用本地查询规则。'
        elif allow_cloud:fallback='未配置模型，已使用本地查询规则。'
        validate_plan(plan,catalog,question,baseline);result=execute_plan(plan,catalog,layout)
        log.update(status='completed',plan=plan,result=result,fallback=fallback)
    except ValueError as exc:
        # Scope ambiguity is surfaced, never broadened to the entire building.
        log.update(status='needs_clarification',plan=None,result=dict(answer=str(exc),object_ids=[],counts={}),fallback=None)
    dump_json(out/'query.json',log)
    return log

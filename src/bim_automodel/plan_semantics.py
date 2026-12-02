"""AI chooses source plan relationships; local registration computes every transform."""
from collections import Counter,defaultdict
from copy import deepcopy
import re
import math
from shapely.geometry import Polygon
from jsonschema import validate

REGION_SCHEMA={'type':'array','maxItems':80,'items':{'type':'object','additionalProperties':False,
    'required':['region_id','kind','building_ref','floor_order','confidence','evidence_uids','reason'],
    'properties':{'region_id':{'type':'string'},'kind':{'enum':['floor','roof','elevation','section','detail','unknown']},
        'building_ref':{'type':['string','null']},'floor_order':{'type':['integer','null'],'minimum':-10,'maximum':100},
        'confidence':{'type':'number','minimum':0,'maximum':1},
        'evidence_uids':{'type':'array','minItems':1,'maxItems':12,'items':{'type':'string'}},'reason':{'type':'string','maxLength':600}}}}


def inventory(drawing):
    from .architectural import plan_regions
    # Build candidates without applying a previous AI decision.
    regions=plan_regions({k:v for k,v in drawing.items() if k!='ai_plan_decisions'})
    headings=[e for e in drawing['entities'] if e.get('text') and re.fullmatch(r'.{0,40}(?:别墅|住宅楼|办公楼|教学楼|宿舍楼|公寓楼|号楼|栋|building|villa)',e['text'].strip(),re.I)]
    by_id={e['entity_id']:e for e in drawing['entities']}
    items=[]
    for r in regions:
        title=by_id.get(r.get('title_entity_id'),{})
        items.append({**r,'title_uid':title.get('uid'),'source_title':title.get('text'),
                      'allowed_building_refs':[*[item['region_id'] for item in regions],*[h['uid'] for h in headings]]})
    return items,[dict(uid=e['uid'],text=e['text'],points_mm=e.get('points_mm',[])[:1]) for e in headings]


def apply_decisions(drawing,decisions,regions,headings):
    validate(decisions,REGION_SCHEMA)
    known={r['region_id']:r for r in regions};uids={e['uid'] for e in drawing['entities']}
    refs=set(known)|{h['uid'] for h in headings};seen=set();accepted=[];rejected=[]
    from .vertical_annotations import floor_key
    for d in decisions:
        if not math.isfinite(d['confidence']):raise ValueError('Plan confidence must be finite')
        rid=d['region_id']
        if rid not in known or rid in seen:raise ValueError('Unknown/duplicate plan region')
        seen.add(rid)
        invalid=set(d['evidence_uids'])-uids
        if invalid:
            raise ValueError(f'Plan {rid} cites unknown source UID(s): {sorted(invalid)[:5]}. '
                             f'Copy full source UIDs, not region IDs or bare handles. '
                             f'This region title_uid={known[rid].get("title_uid")}; '
                             'use only existing source UIDs from the supplied inventory or source tools.')
        if d['building_ref'] is not None and d['building_ref'] not in refs:raise ValueError('Use an existing region ID or source heading UID for building_ref')
        title=known[rid].get('title_uid')
        if title and title not in d['evidence_uids']:raise ValueError(f'Plan {rid} must cite its own title_uid {title}')
        key=floor_key(known[rid].get('source_title') or '')
        if isinstance(key,int) and d['kind'] not in ('floor','unknown'):
            rejected.append({**d,'rejection':'EXPLICIT_FLOOR_TITLE_ROLE_CONFLICT'});continue
        if key=='roof' and d['kind']=='floor':
            rejected.append({**d,'rejection':'EXPLICIT_ROOF_TITLE_ROLE_CONFLICT'});continue
        if d['kind']=='floor' and isinstance(key,int) and d['floor_order'] is not None and key!=d['floor_order']:
            rejected.append({**d,'rejection':'EXPLICIT_SOURCE_FLOOR_ORDER_CONFLICT'});continue
        if d['confidence']<.8 or d['kind']=='unknown':rejected.append({**d,'rejection':'UNCERTAIN_PLAN_ROLE'});continue
        accepted.append(d)
    return accepted,rejected


def decorate(regions,drawing):
    decisions={d['region_id']:d for d in drawing.get('ai_plan_decisions',[])}
    for r in regions:
        if r['region_id'] in decisions:r['ai_plan_decision']=decisions[r['region_id']]
    return regions


def eligible_floor(region):
    d=region.get('ai_plan_decision')
    if d:return d['kind']=='floor'
    return not re.search('屋顶|roof|立面图|剖面图',region['label'],re.I)


def group_registered_plans(components,metadata,drawing,options):
    """Atomic placement: AI grouping is used only with source geometry registration."""
    decisions={d['region_id']:d for d in drawing.get('ai_plan_decisions',[]) if d['kind']=='floor' and d['building_ref'] is not None and d['floor_order'] is not None}
    levels=metadata.get('storeys',[])
    if not levels or not all(l.get('region_id') in decisions for l in levels):return False
    grouped=defaultdict(list)
    for level in levels:grouped[decisions[level['region_id']]['building_ref']].append(level)
    if not any(len(ls)>1 for ls in grouped.values()):return False
    from .architectural import column_translation
    from .building_groups import wall_translation
    from .vertical_annotations import floor_key
    by_uid={e['uid']:e for e in drawing['entities']};regions={r['region_id']:r for r in metadata['available_regions']}
    staged=[]
    for ref,ls in grouped.items():
        ls=sorted(ls,key=lambda l:decisions[l['region_id']]['floor_order'])
        ranks=[decisions[l['region_id']]['floor_order'] for l in ls]
        if len(set(ranks))!=len(ranks):return False
        reference=[c for c in components if c['storey_id']==ls[0]['label']]
        aligns=[dict(translation_mm=[0.,0.],reference_plan=True,verified=False)]
        for l in ls[1:]:
            target=[c for c in components if c['storey_id']==l['label']]
            a=column_translation(reference,target) or wall_translation(reference,target)
            if a is None:
                metadata.setdefault('ai_plan_rejections',[]).append(dict(building_ref=ref,region_id=l['region_id'],reason='SOURCE_GEOMETRY_CANNOT_REGISTER_AI_GROUP'))
                return False
            aligns.append(a)
        staged.append((ref,ls,ranks,aligns))
    buildings=[]
    for index,(ref,ls,ranks,aligns) in enumerate(staged,1):
        name=by_uid.get(ref,{}).get('text') or f'建筑 {index}'
        name=name.strip()[:80];bid=f'ai_building_{index}';base=0.;sids=[]
        for i,(level,rank,align) in enumerate(zip(ls,ranks,aligns)):
            old=level['label'];items=[c for c in components if c['storey_id']==old];label=f'{name} · {rank}层';sids.append(label)
            counts=Counter(round(c['height_mm'],1) for c in items if c['category']=='wall' and c.get('height_mm',0)>=2200)
            dominant=counts.most_common(1)[0] if counts else (3000.,0)
            span=float(options.get('storey_height_mm',dominant[0] if dominant[1]>=max(2,sum(counts.values())*.6) else 3000.))
            dx,dy=align['translation_mm'];decision=decisions[level['region_id']]
            for c in items:
                c.update(source_footprint_mm=deepcopy(c['footprint_mm']),source_z_mm=c['z_mm'],storey_id=label,building_id=bid,storey_elevation_mm=base)
                c['footprint_mm']=[[x+dx,y+dy] for x,y in c['footprint_mm']]
                c['footprint_holes_mm']=[[[x+dx,y+dy] for x,y in ring] for ring in c.get('footprint_holes_mm',[])]
                c['x_mm']+=dx;c['y_mm']+=dy;c['z_mm']+=base
                c.setdefault('warnings',[]).append('AI_PLAN_GROUPING_REQUIRES_REVIEW')
                c.setdefault('modeling_assumptions',[]).append(dict(parameter='ai_plan_grouping',value=decision,verified=False))
                for e in c.get('dimension_evidence',[]):
                    if e['field'] in ('x_mm','y_mm','z_mm'):
                        e.update(value=c[e['field']],source_type='DEMO_PARAMETER' if e['field']=='z_mm' and base else 'DERIVED')
                        e['calculation']+='; AI selected source plan relationship; translation computed from repeated source geometry; floor elevation assumed.'
                        if e['source_type']=='DEMO_PARAMETER':e['entity_ids']=[]
            region=regions[level['region_id']];inferred=floor_key(region.get('original_title',region['label']))!=rank
            level.update(label=label,building_id=bid,elevation_mm=base,height_mm=span,alignment=align,independent_plan=False,
                         ai_plan_decision=decision,original_title=region.get('original_title',region['label']),floor_order_inferred=inferred,elevation_verified=False)
            region['model_storey_id']=label
            if i+1<len(ranks):base+=(ranks[i+1]-rank)*span
        scopes=[regions[l['region_id']] for l in ls];bounds=[r['bounds'] for r in scopes if r.get('bounds')]
        buildings.append(dict(region_id=bid,label=name,model_storey_ids=sids,source_region_ids=[l['region_id'] for l in ls],
            heading_entity_id=by_uid.get(ref,{}).get('entity_id'),bounds=[min(b[0] for b in bounds),min(b[1] for b in bounds),max(b[2] for b in bounds),max(b[3] for b in bounds)] if bounds else None,
            floor_order_inferred=any(l['floor_order_inferred'] for l in ls),ai_semantic_group=True))
    metadata.update(buildings=buildings,independent_buildings=True,ai_grouping_applied=True,
                    note='AI selected source building/floor groups; local repeated geometry computed translations. Heights and inferred floor ranks remain unverified.')
    return True

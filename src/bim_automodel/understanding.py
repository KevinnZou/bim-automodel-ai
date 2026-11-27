"""Model proposes source-entity relationships before deterministic recognition.

No reference data, generated coordinates or model-supplied dimensions are accepted.
"""
from __future__ import annotations
from .llm_config import model_config
from collections import Counter
from copy import deepcopy
from pathlib import Path
import hashlib,math,re
from dotenv import load_dotenv
from jsonschema import validate
from .common import CATEGORIES,dump_json
from .candidates import derived_candidates
from .recognition import rectangle,recognize,bind_topology,SCHEDULE
from .schedules import extract_tables
from .preview import render_plan
from .llm import ROOT,request_json

PROMPT=ROOT/'prompts/drawing-understanding-v2.txt'
SCHEMA={'type':'object','additionalProperties':False,'required':['candidates'],'properties':{
    'candidates':{'type':'array','items':{'type':'object','additionalProperties':False,
        'required':['candidate_uid','decision','category','label_entity_id','confidence','evidence_entity_ids','reason'],
        'properties':{'candidate_uid':{'type':'string'},'decision':{'enum':['include','ignore','uncertain']},
            'category':{'enum':[*CATEGORIES,'unknown']},'label_entity_id':{'type':['string','null']},
            'confidence':{'type':'number','minimum':0,'maximum':1},'reason':{'type':'string'},
            'evidence_entity_ids':{'type':'array','minItems':1,'items':{'type':'string'}}}}}}}


def candidate_pool(drawing):
    result=[]
    for entity in [*drawing['entities'],*derived_candidates(drawing,include_unknown=True)]:
        if entity['type'] not in ('LWPOLYLINE','POLYLINE') or not entity.get('closed') or entity.get('curved') or entity.get('status')=='parse_error':continue
        geometry=rectangle(entity.get('points_mm',[]))
        if not geometry:continue
        points=geometry['footprint_mm']
        result.append(dict(candidate_uid=entity['uid'],preview_tag=f'P{len(result)+1:03}',
            source_file=entity.get('source_file',drawing['source_file']),layer=entity['layer'],
            source_entity_ids=entity.get('evidence_entity_ids') or [*entity.get('block_path',[]),entity['entity_id']],
            derivation=entity.get('derivation','Source closed polyline'),
            center_mm=[sum(p[i] for p in points)/4 for i in (0,1)],**geometry))
    return result


def validate_plan(payload,pool,drawing):
    validate(payload,SCHEMA)
    lookup={p['candidate_uid']:p for p in pool}
    entities={e['entity_id']:e for e in drawing['entities']};seen=set()
    for row in payload['candidates']:
        uid=row['candidate_uid']
        if uid not in lookup or uid in seen:raise ValueError('Unknown or duplicate geometry candidate')
        seen.add(uid)
        if not set(row['evidence_entity_ids'])<=entities.keys():raise ValueError('Unknown source evidence')
        label_id=row['label_entity_id']
        if label_id is not None:
            if label_id not in entities or label_id not in row['evidence_entity_ids']:raise ValueError('Label must cite an existing text entity')
            e=entities[label_id];candidate=lookup[uid]
            if not e.get('text'):raise ValueError('Association must reference source text')
            if row['decision']=='include' and not re.fullmatch(r'[A-Za-z][\w-]{0,30}',e.get('text','').strip()):
                raise ValueError('Not a source component label for candidate '+uid)
            if e.get('source_file',drawing['source_file'])!=candidate['source_file']:raise ValueError('Label cannot bind across sheets')
            if not e.get('points_mm'):raise ValueError('Label has no source position')
            reach=max(2000,1.5*max(candidate['length_mm'],candidate['width_mm']))
            if math.dist(e['points_mm'][0][:2],candidate['center_mm'])>reach:raise ValueError('Source label is outside candidate scope')
    if seen!=lookup.keys():raise ValueError('Model omitted geometry proposals')


def schedule_context(drawing):
    rows=extract_tables(drawing['entities'])
    output=[{k:r.get(k) for k in ('label','category','length_mm','width_mm','height_mm','z_mm','host_label','semantic_evidence','field_entities','display_text')} for r in rows]
    for e in drawing['entities']:
        match=SCHEDULE.match(e.get('text','').strip())
        if match:
            label,category,length,width,height,z,unit,host=match.groups();factor={'mm':1,'cm':10,'m':1000}[unit.lower()]
            output.append(dict(label=label,category=category.lower(),host_label=host,semantic_evidence=[e['entity_id']],display_text=e['text'],
                **{k:None if v.upper()=='UNKNOWN' else float(v)*factor for k,v in zip(('length_mm','width_mm','height_mm','z_mm'),(length,width,height,z))}))
    return output


def local_diagnostics(plan,drawing):
    working=deepcopy(drawing);working['understanding_plan']=plan
    predicted=recognize(working,'diagnostic',mode='fusion')
    bind_topology(predicted)
    unresolved=[{k:c.get(k) for k in ('candidate_uid','label','category','warnings','length_mm','width_mm')} for c in predicted if c['geometry_status']!='resolved']
    return sum(c['geometry_status']=='resolved' for c in predicted),unresolved


def understand(drawing,out,allow_cloud=False,settings=None):
    out=Path(out);settings=settings or {}
    load_dotenv(ROOT/'.env',override=False)
    prompt=PROMPT.read_text(encoding='utf-8')
    log=dict(status='not_run',stage='drawing_understanding',model=model_config().model,calls=[],
        prompt_version='drawing-understanding-v2',prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
        geometry_from_llm=False,cache_used=False)
    if not allow_cloud:log['reason']='Cloud transmission not enabled.'
    elif not model_config().api_key or not model_config().model:log['reason']='Model credentials missing.'
    else:
        pool=candidate_pool(drawing)
        texts=[{k:e.get(k) for k in ('entity_id','text','points_mm','source_file','layer')} for e in drawing['entities'] if e.get('text')]
        # Fail visibly instead of silently hiding source sheets or exhausting API context.
        if len(pool)>int(settings.get('understanding_max_candidates',100)) or len(texts)>int(settings.get('understanding_max_texts',600)):
            log.update(status='skipped_limit',reason='Drawing inventory exceeds bounded interpretation limit; use smaller floor/region cases.',candidate_count=len(pool),text_count=len(texts))
        elif not pool:log['reason']='No supported closed source geometry; model cannot invent missing outlines.'
        else:
            context=dict(geometry_candidates=pool,positioned_source_text=texts,
                unit_assumptions=drawing.get('unit_assumptions',[]),
                parsed_source_schedules=schedule_context(drawing),
                layers=dict(Counter(e['layer'] for e in drawing['entities'])),
                coordinate_system='Source coordinates in millimetres after per-sheet transformations. Preview Pxxx labels identify proposals, not real CAD component labels.')
            dump_json(out/'understanding_context.json',context)
            dump_json(out/'candidate_pool.json',pool)
            preview=[dict(component_id=p['candidate_uid'],label=p['preview_tag'],category='unknown',footprint_mm=p['footprint_mm']) for p in pool]
            render_plan(drawing,preview,out/'understanding_preview.png')
            from .source_tools import SourceTools
            source_tools=SourceTools(drawing,pool,out) if settings.get('source_tools',True) else None
            log['calls']=request_json(prompt,context,out/'understanding_preview.png',settings,
                lambda payload:validate_plan(payload,pool,drawing),'drawing_understanding',source_tools=source_tools)
            if log['calls'][-1]['status']=='success':
                plan=log['calls'][-1]['response']
                resolved,diagnostics=local_diagnostics(plan,drawing)
                dump_json(out/'understanding_initial_plan.json',plan)
                if diagnostics and settings.get('repair_associations',True):
                    repair_context={**context,'previous_source_associations':plan,'local_check_diagnostics':diagnostics,
                        'task':'Review these unresolved source associations using the explicit source schedule rows. Correct label and category relations only when supported. Return a complete plan for all candidates. Do not invent dimensions. Keep unsupported geometry uncertain.'}
                    dump_json(out/'understanding_repair_context.json',repair_context)
                    calls=request_json(prompt,repair_context,out/'understanding_preview.png',settings,
                        lambda payload:validate_plan(payload,pool,drawing),'drawing_understanding_repair',source_tools=source_tools)
                    log['calls'].extend(calls)
                    if calls[-1]['status']=='success':
                        revised=calls[-1]['response'];new_resolved,new_diagnostics=local_diagnostics(revised,drawing)
                        accepted=new_resolved>=resolved
                        log['repair']=dict(accepted=accepted,resolved_before=resolved,resolved_after=new_resolved,
                            unresolved_before=diagnostics,unresolved_after=new_diagnostics)
                        if accepted:plan=revised
                    else:log['repair']=dict(accepted=False,reason='Repair request failed; initial validated plan retained.')
                drawing['understanding_plan']=plan
                log.update(status='success',candidate_count=len(pool),
                    decisions=dict(Counter(r['decision'] for r in plan['candidates'])))
                dump_json(out/'understanding_plan.json',plan)
            else:log.update(status='failed',reason='Invalid or unavailable model interpretation; original rules retained.')
    log['tool_call_count']=sum(len(c.get('tool_events',[])) for c in log['calls'])
    dump_json(out/'understanding_log.json',log)
    return log

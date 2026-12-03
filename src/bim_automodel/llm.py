"""Explicit opt-in Chat Completions compatible multimodal adapter.

Model output is whitelisted; no model-generated number enters geometry fields.
"""
from __future__ import annotations
import base64
import hashlib
import json
import time
from pathlib import Path
from urllib.parse import urlsplit
import requests
from dotenv import load_dotenv
from jsonschema import validate,ValidationError
from .common import CATEGORIES, dump_json
from .recognition import update_status
from .llm_config import model_config

ROOT = Path(__file__).resolve().parents[2]
PROMPT = ROOT / 'prompts' / 'semantic-v2.txt'
SCHEMA = {'type': 'object', 'required': ['candidates'], 'additionalProperties': False, 'properties': {
    'candidates': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False,
        'required': ['candidate_uid', 'category', 'confidence', 'evidence_entity_ids', 'reason'],
        'properties': {'candidate_uid': {'type': 'string'}, 'category': {'enum': [*CATEGORIES, 'unknown']},
            'confidence': {'type': 'number', 'minimum': 0, 'maximum': 1}, 'reason': {'type': 'string'},
            'evidence_entity_ids': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1}}}}}}


class SourceCategoryConflict(ValueError):
    pass


def request_json(prompt,context,image_path,settings,accept,stage,source_tools=None):
    """Bounded JSON request shared by drawing interpretation and semantic review.

    Caller must check opt-in and credentials first. `accept` validates before mutation.
    """
    config=model_config()
    key,model=config.api_key,config.model
    if not config.configured:
        return [dict(stage=stage,status='not_run',reason='Model credentials missing.')]
    endpoint=config.base_url.rstrip('/')+'/chat/completions'
    content=[{'type':'text','text':json.dumps(context,ensure_ascii=False)}]
    if image_path is not None:
        images=list(image_path) if isinstance(image_path,(list,tuple)) else [image_path]
        for path in images[:12]:
            encoded=base64.b64encode(Path(path).read_bytes()).decode()
            content.append({'type':'image_url','image_url':{'url':f'data:image/png;base64,{encoded}'}})
    body=dict(model=model,response_format={'type':'json_object'},messages=[
        {'role':'system','content':prompt},
        {'role':'user','content':content}])
    if urlsplit(endpoint).hostname=='api.deepseek.com':
        thinking=bool(settings.get('thinking_enabled',False))
        body.update(thinking={'type':'enabled' if thinking else 'disabled'},max_tokens=16384 if thinking else (8192 if stage=='drawing_understanding' else 6144))
        if thinking:body['reasoning_effort']='high'
    calls=[];failures=0;tool_rounds=0;tool_count=0
    max_attempts=min(max(int(settings.get('max_attempts',2)),1),3)
    max_rounds=min(max(int(settings.get('max_tool_rounds',4)),0),6)
    max_tools=min(max(int(settings.get('max_tool_calls',12)),0),24)
    while failures<max_attempts:
        remaining=settings.get('_deadline',float('inf'))-time.monotonic()
        if remaining<=0:break
        tools_enabled=source_tools is not None and tool_rounds<max_rounds and tool_count<max_tools
        if tools_enabled:
            body['tools']=source_tools.definitions
        elif 'tools' in body:
            body.pop('tools')
            body['messages'].append({'role':'user','content':'Tool budget reached. Return the complete final JSON association plan now using gathered source evidence. Keep unsupported items uncertain.'})
        t0=time.perf_counter();call=dict(stage=stage,attempt=len(calls)+1);payload=None;message=None
        try:
            response=requests.post(endpoint,headers={'Authorization':f'Bearer {key}'},json=body,
                timeout=(min(10,max(1,remaining)),min(float(settings.get('timeout_seconds',45)),max(1,remaining))))
            call['http_status']=response.status_code
            response.raise_for_status();raw=response.json()
            call['usage']=raw.get('usage');usage=call['usage'] or {}
            from .costs import estimate_usage
            call.update(estimate_usage(call['usage'],model,endpoint))
            call['request_id']=response.headers.get('x-request-id') or raw.get('id')
            call['finish_reason']=raw['choices'][0].get('finish_reason')
            if call['finish_reason']=='length':raise ValueError('Truncated model output')
            message=raw['choices'][0]['message']
            if message.get('tool_calls'):
                if not tools_enabled:raise ValueError('Model requested tools after budget was exhausted')
                requested=message['tool_calls']
                assistant={'role':'assistant','content':message.get('content'), 'tool_calls':requested}
                # DeepSeek requires this field on subsequent thinking+tool turns.
                # Keep it in request memory only; never write private reasoning to logs.
                if message.get('reasoning_content') is not None:assistant['reasoning_content']=message['reasoning_content']
                body['messages'].append(assistant)
                tool_rounds+=1;events=[];images=[]
                for tool in requested:
                    name=tool['function']['name'];args=None
                    try:
                        if tool_count>=max_tools:raise ValueError('Tool call budget reached')
                        tool_count+=1
                        args=json.loads(tool['function']['arguments'])
                        result,local_image=source_tools.execute(name,args)
                        if local_image:images.append(local_image)
                        event=dict(name=name,arguments=args,status='success',result=result)
                    except Exception as tool_error:
                        result={'error':str(tool_error).replace(key or '\0','[redacted]')[:500]}
                        event=dict(name=name,arguments=args,status='failed',result=result)
                    events.append(event)
                    body['messages'].append({'role':'tool','tool_call_id':tool['id'],'content':json.dumps(result,ensure_ascii=False)})
                if images:
                    body['messages'].append({'role':'user','content':[{'type':'text','text':'Local source views requested by your tools, in request order:'},
                        *[{'type':'image_url','image_url':{'url':'data:image/png;base64,'+base64.b64encode(Path(p).read_bytes()).decode()}} for p in images]]})
                call.update(status='tool_calls',tool_round=tool_rounds,tool_events=events)
            else:
                payload=json.loads(message['content'].replace(key,'[redacted]'))
                accept(payload)
                call.update(status='success',response=payload)
        except Exception as exc:
            failures+=1
            call.update(status='failed',error_type=type(exc).__name__)
            if isinstance(exc,requests.RequestException):
                call['error_message']=str(exc).replace(key or '\0','[redacted]')[:500]
                # A brief bounded retry delay handles transient edge/TLS failures.
                if failures<max_attempts and (call.get('http_status') is None or call.get('http_status',0)>=500):
                    time.sleep(max(0.,min(.5*2**(failures-1),settings.get('_deadline',float('inf'))-time.monotonic())))
            if isinstance(exc,(ValueError,ValidationError)) and not isinstance(exc,requests.RequestException):
                feedback=str(exc).replace(key or '\0','[redacted]')[:2000]
                call['validation_error']=feedback
                if payload is not None:
                    call['rejected_response']=json.loads(json.dumps(payload,ensure_ascii=False).replace(key or '\0','[redacted]'))
                # The API is stateless: without this message the next request
                # cannot see the answer it is being asked to repair. Private
                # reasoning stays in request memory, as on normal tool turns.
                if message and not message.get('tool_calls'):
                    previous={'role':'assistant','content':(message.get('content') or '').replace(key or '\0','[redacted]')}
                    if message.get('reasoning_content') is not None:previous['reasoning_content']=message['reasoning_content']
                    body['messages'].append(previous)
                body['messages'].append({'role':'user','content':'The previous JSON failed local validation: '+feedback+'. Repair the reported invalid references while retaining already valid decisions. Return the complete required JSON object. Do not invent missing entities or numeric geometry.'})
            if isinstance(exc,SourceCategoryConflict):
                call['failure_hint']='Proposed class contradicts the explicitly associated source schedule; existing predictions retained.'
                body['messages'].append({'role':'user','content':'Previous output contradicted an explicitly associated source schedule category. Use source_schedule_category and its source evidence in each candidate. Re-evaluate all candidates and return complete JSON, without changing geometry.'})
            code=call.get('http_status')
            if code in (400,401,402,403,404):
                call['failure_hint']={400:'Model or request format unsupported; verify image and JSON support.',
                    401:'Authentication rejected; check the locally configured API key.',402:'Account balance or payment required.',
                    403:'Account permission denied.',404:'Endpoint or model not found.'}[code]
        call['elapsed_seconds']=round(time.perf_counter()-t0,3)
        # Model/tool contents are untrusted and may echo a credential-shaped string.
        calls.append(json.loads(json.dumps(call,ensure_ascii=False).replace(key or '\0','[redacted]')))
        if call['status']=='success' or call.get('http_status') in (400,401,402,403,404):break
    return calls


def apply_semantics(components, payload, known_ids):
    validate(payload, SCHEMA)
    lookup = {c['candidate_uid']: c for c in components}
    seen = set()
    for item in payload['candidates']:
        uid = item['candidate_uid']
        if uid not in lookup or uid in seen:
            raise ValueError('Unknown or duplicate candidate ID')
        if not set(item['evidence_entity_ids']) <= set(known_ids):
            raise ValueError('Model cited unknown evidence IDs')
        source_category=lookup[uid].get('source_schedule_category')
        if source_category in CATEGORIES and item['category'] not in (source_category,'unknown'):
            raise SourceCategoryConflict('Model class contradicts associated source schedule')
        seen.add(uid)
    if seen != set(lookup):
        raise ValueError('Model omitted candidates')
    # Validate all results before applying any mutation.
    for item in payload['candidates']:
        c = lookup[item['candidate_uid']]
        c['category'] = item['category']
        c['semantic_confidence'] = item['confidence']
        c['confidence_basis'] = 'llm_self_report_not_calibrated'
        c['semantic_evidence'] = item['evidence_entity_ids']
        c['semantic_reason'] = item['reason']
        update_status(c)


def enrich(components, drawing, image_path, log_path, allow_cloud=False, settings=None):
    load_dotenv(ROOT / '.env', override=False)
    settings = settings or {}
    config=model_config()
    key, model = config.api_key, config.model
    prompt = PROMPT.read_text(encoding='utf-8')
    log = dict(status='not_run', prompt_version='semantic-v2', prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
               model=model, calls=[], cache_used=False, geometry_from_llm=False)
    if not allow_cloud:
        log['reason'] = 'Cloud transmission not enabled; local rule output retained.'
    elif not key or not model:
        log['reason'] = 'LLM_API_KEY or LLM_MODEL missing; local rule output retained.'
    elif not components:
        log['reason'] = 'No supported geometry candidates.'
    else:
        known = {r['entity_id'] for r in drawing['entities']}
        texts = [{'entity_id': r['entity_id'], 'text': r['text']} for r in drawing['entities'] if r.get('text')]
        batch_size = max(1,min(int(settings.get('max_candidates_per_request',20)),50))
        all_ok = True
        for start in range(0,len(components),batch_size):
            batch=components[start:start+batch_size]
            context={'candidates':[{k:c.get(k) for k in ('candidate_uid','label','category','source_entity_ids','layer',
                'length_mm','width_mm','height_mm','z_mm','source_schedule_category','source_schedule_category_evidence')} for c in batch],'drawing_text':texts,
                'unit_assumptions':drawing.get('unit_assumptions',[])}
            calls=request_json(prompt,context,image_path,settings,lambda payload:apply_semantics(batch,payload,known),'semantic_classification')
            for call in calls:call['batch']=start//batch_size
            log['calls'].extend(calls)
            all_ok &= bool(calls) and calls[-1]['status']=='success'
        log['status'] = 'success' if all_ok else 'failed_or_partial'
        if not all_ok:
            log['reason'] = 'Failed batches retain rule predictions; this is not a completed LLM experiment.'
    dump_json(log_path, log)
    return log

"""Explicit opt-in Chat Completions compatible multimodal adapter.

Model output is whitelisted; no model-generated number enters geometry fields.
"""
from __future__ import annotations
import base64
import hashlib
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit
import requests
from dotenv import load_dotenv
from jsonschema import validate
from .common import CATEGORIES, dump_json
from .recognition import update_status

ROOT = Path(__file__).resolve().parents[2]
PROMPT = ROOT / 'prompts' / 'semantic-v1.txt'
SCHEMA = {'type': 'object', 'required': ['candidates'], 'additionalProperties': False, 'properties': {
    'candidates': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False,
        'required': ['candidate_uid', 'category', 'confidence', 'evidence_entity_ids', 'reason'],
        'properties': {'candidate_uid': {'type': 'string'}, 'category': {'enum': [*CATEGORIES, 'unknown']},
            'confidence': {'type': 'number', 'minimum': 0, 'maximum': 1}, 'reason': {'type': 'string'},
            'evidence_entity_ids': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1}}}}}}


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
    key, model = os.getenv('LLM_API_KEY'), os.getenv('LLM_MODEL')
    prompt = PROMPT.read_text(encoding='utf-8')
    log = dict(status='not_run', prompt_version='semantic-v1', prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
               model=model, calls=[], cache_used=False, geometry_from_llm=False)
    if not allow_cloud:
        log['reason'] = 'Cloud transmission not enabled; local rule output retained.'
    elif not key or not model:
        log['reason'] = 'LLM_API_KEY or LLM_MODEL missing; local rule output retained.'
    elif not components:
        log['reason'] = 'No supported geometry candidates.'
    else:
        endpoint = os.getenv('LLM_BASE_URL', 'https://api.openai.com/v1').rstrip('/') + '/chat/completions'
        known = {r['entity_id'] for r in drawing['entities']}
        texts = [{'entity_id': r['entity_id'], 'text': r['text']} for r in drawing['entities'] if r.get('text')]
        encoded = base64.b64encode(Path(image_path).read_bytes()).decode()
        batch_size = int(settings.get('max_candidates_per_request', 20))
        batch_size = max(1, min(batch_size, 50))
        all_ok = True
        for start in range(0, len(components), batch_size):
            batch = components[start:start + batch_size]
            context = {'candidates': [{k: c[k] for k in ('candidate_uid', 'label', 'category', 'source_entity_ids', 'layer')} for c in batch], 'drawing_text': texts}
            body = dict(model=model, response_format={'type': 'json_object'}, messages=[
                {'role': 'system', 'content': prompt},
                {'role': 'user', 'content': [{'type': 'text', 'text': json.dumps(context, ensure_ascii=False)},
                    {'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{encoded}'}}]}])
            # Official DeepSeek defaults to thinking; short classification requests
            # use non-thinking mode and an explicit output budget for predictable demos.
            if urlsplit(endpoint).hostname == 'api.deepseek.com':
                body.update(thinking={'type':'disabled'},max_tokens=6144)
            success = False
            for attempt in range(1, min(int(settings.get('max_attempts', 2)), 3) + 1):
                t0 = time.perf_counter()
                call = dict(batch=start // batch_size, attempt=attempt)
                try:
                    response = requests.post(endpoint, headers={'Authorization': f'Bearer {key}'}, json=body,
                                             timeout=(10, int(settings.get('timeout_seconds', 45))))
                    call['http_status'] = response.status_code
                    response.raise_for_status()
                    raw = response.json()
                    call['usage'] = raw.get('usage')
                    usage = call['usage'] or {}
                    rates = (os.getenv('LLM_INPUT_USD_PER_MILLION'), os.getenv('LLM_OUTPUT_USD_PER_MILLION'))
                    call['estimated_usd'] = ((usage.get('prompt_tokens', 0) * float(rates[0]) + usage.get('completion_tokens', 0) * float(rates[1])) / 1e6) if all(rates) and call['usage'] is not None else None
                    call['cost_basis'] = 'configured_rates_estimate_not_invoice' if all(rates) else 'rates_not_configured'
                    call['request_id'] = response.headers.get('x-request-id') or raw.get('id')
                    payload = json.loads(raw['choices'][0]['message']['content'])
                    call['finish_reason'] = raw['choices'][0].get('finish_reason')
                    apply_semantics(batch, payload, known)
                    call.update(status='success', response=payload)
                    success = True
                except Exception as exc:
                    # Do not log endpoint credentials, response headers/body, or keys.
                    call.update(status='failed', error_type=type(exc).__name__)
                    code=call.get('http_status')
                    if code in (400,401,402,403,404):
                        call['failure_hint']={400:'Model or request format unsupported; verify image and JSON support.',
                            401:'Authentication rejected; check the locally configured API key.',
                            402:'Account balance or payment required.',403:'Account permission denied.',
                            404:'Endpoint or model not found.'}[code]
                call['elapsed_seconds'] = round(time.perf_counter() - t0, 3)
                log['calls'].append(call)
                if success:
                    break
                if call.get('http_status') in (400,401,402,403,404):
                    break
            all_ok &= success
        log['status'] = 'success' if all_ok else 'failed_or_partial'
        if not all_ok:
            log['reason'] = 'Failed batches retain rule predictions; this is not a completed LLM experiment.'
    dump_json(log_path, log)
    return log

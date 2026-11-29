"""Actual human baseline sessions, with optional independently supplied counts."""
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo
import json
import math
from .common import dump_json


def now():return datetime.now(ZoneInfo('Asia/Shanghai'))


def start_session(directory,case_id,operator,scope='',hourly_rate_cny=None,input_sha256=None,run_id=None):
    if not str(case_id).strip() or not str(operator).strip():raise ValueError('Case and operator are required')
    if hourly_rate_cny is not None and (not math.isfinite(hourly_rate_cny) or hourly_rate_cny<0):raise ValueError('Invalid hourly rate')
    sid=uuid4().hex[:12]
    row=dict(session_id=sid,case_id=case_id,operator=operator,scope=scope,input_sha256=input_sha256,run_id=run_id,
        start_time=now().isoformat(),end_time=None,elapsed_minutes=None,
        hourly_rate_cny_assumption=hourly_rate_cny,estimated_labor_cost_cny=None,correct_components=None,incorrect_components=None)
    dump_json(Path(directory)/f'{sid}.json',row)
    return row


def stop_session(directory,session_id,correct=None,incorrect=None):
    if not session_id.isalnum():raise ValueError('Invalid session')
    path=Path(directory)/f'{session_id}.json';row=json.loads(path.read_text(encoding='utf-8'))
    if row.get('end_time'):raise ValueError('Session already stopped')
    for v in (correct,incorrect):
        if v is not None and (isinstance(v,bool) or not isinstance(v,int) or v<0):raise ValueError('Counts must be nonnegative integers or unknown')
    stopped=now();elapsed=(stopped-datetime.fromisoformat(row['start_time'])).total_seconds()/60
    if elapsed<0:raise ValueError('Clock moved backwards; session requires review')
    row.update(end_time=stopped.isoformat(),elapsed_minutes=elapsed,correct_components=correct,incorrect_components=incorrect)
    rate=row.get('hourly_rate_cny_assumption')
    row['estimated_labor_cost_cny']=elapsed*rate/60 if rate is not None else None
    dump_json(path,row)
    return row


def sessions(directory):
    return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(Path(directory).glob('*.json'))]

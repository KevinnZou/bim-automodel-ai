"""Record actual human work sessions; never fill fabricated time or correctness."""
import argparse,json,uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from bim_automodel.common import dump_json,write_csv
from bim_automodel.pipeline import ROOT
p=argparse.ArgumentParser()
p.add_argument('action',choices=['start','stop','export'])
p.add_argument('--case-id')
p.add_argument('--operator')
p.add_argument('--session')
p.add_argument('--hourly-rate-cny',type=float)
p.add_argument('--directory',type=Path,default=ROOT/'data/human_sessions')
a=p.parse_args();a.directory.mkdir(parents=True,exist_ok=True)
now=datetime.now(ZoneInfo('Asia/Shanghai'))
if a.action=='start':
 if not a.case_id or not a.operator:p.error('start requires --case-id and --operator')
 sid=uuid.uuid4().hex[:12]
 dump_json(a.directory/f'{sid}.json',dict(session_id=sid,case_id=a.case_id,operator=a.operator,start_time=now.isoformat(),end_time=None,elapsed_minutes=None,hourly_rate_cny_assumption=a.hourly_rate_cny,estimated_labor_cost_cny=None))
 print(sid)
elif a.action=='stop':
 if not a.session or not a.session.isalnum():p.error('stop requires a valid --session')
 path=a.directory/f'{a.session}.json';row=json.loads(path.read_text(encoding='utf-8'))
 if row['end_time']:p.error('session has already stopped')
 row['end_time']=now.isoformat();row['elapsed_minutes']=(now-datetime.fromisoformat(row['start_time'])).total_seconds()/60
 rate=row['hourly_rate_cny_assumption'];row['estimated_labor_cost_cny']=row['elapsed_minutes']/60*rate if rate is not None else None
 dump_json(path,row);print(json.dumps(row,ensure_ascii=False))
else:
 rows=[json.loads(f.read_text(encoding='utf-8')) for f in a.directory.glob('*.json')]
 write_csv(a.directory/'human_time_cost.csv',rows,fields=['session_id','case_id','operator','start_time','end_time','elapsed_minutes','hourly_rate_cny_assumption','estimated_labor_cost_cny'])
 print(a.directory/'human_time_cost.csv')

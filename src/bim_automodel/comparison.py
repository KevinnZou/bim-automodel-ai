"""Run deterministic ablations; never label unrun LLM results as an experiment."""
from __future__ import annotations
from .llm_config import model_config
import json
from pathlib import Path
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo
from .pipeline import ROOT,run_batch
from .evaluation import evaluate_run
from .common import dump_json,write_csv


def compare(paths,references,output_root=None,allow_cloud=False):
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env',override=False)
    paths,references=list(paths),list(references)
    output_root=Path(output_root or ROOT/'outputs')
    out=output_root/f'comparison_{datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d_%H%M%S")}_{uuid4().hex[:6]}'
    out.mkdir(parents=True)
    experiments=[];rows=[]
    for mode in ('layer_baseline','rules','expanded_rules','fusion'):
        if mode=='fusion' and (not allow_cloud or not model_config().api_key or not model_config().model):
            experiments.append(dict(mode=mode,status='not_run',reason='Needs explicit cloud opt-in, LLM_API_KEY and LLM_MODEL.',run_id=None))
            rows.append(dict(mode=mode,status='not_run',f1=None,geometry_resolved=None,elapsed_seconds=None))
            continue
        run=run_batch(paths,output_root=out/'runs',mode=mode,allow_cloud=allow_cloud)
        ev=evaluate_run(run,references)
        import csv
        with (ev/'metrics.csv').open(encoding='utf-8-sig') as f:
            metrics=list(csv.DictReader(f))
        all_=next(r for r in metrics if r['category']=='overall')
        manifest=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
        status='completed' if all(c['status']!='failed' for c in manifest['cases']) else 'partial'
        if mode=='fusion' and any(c['llm_status']!='success' for c in manifest['cases']):status='incomplete_llm'
        experiments.append(dict(mode=mode,status=status,run_id=manifest['run_id'],run_path=str(run.resolve()),evaluation_path=str(ev.resolve())))
        rows.append(dict(mode=mode,status=status,f1=float(all_['f1']) if all_['f1'] else None,
                         geometry_resolved=sum(c['ifc_count'] for c in manifest['cases']),
                         elapsed_seconds=manifest['elapsed_seconds']))
        for row in metrics:row.update(mode=mode,status=status)
        write_csv(out/f'{mode}_metrics.csv',metrics)
    dump_json(out/'comparison.json',dict(experiments=experiments,formal_engineering_evaluation=False,
        baseline='layer_baseline classifies by CAD layer only; dimensions still come from source schedules',
        rules='rules adds source schedule semantics and consistency checks',
        expanded_rules='same closed/unknown-layer LINE/aligned parallel pair candidate pool as fusion; fixed nearest-label association; no model calls',
        fusion='model may query read-only source tools and local checks, associates labels/filters candidates, followed by semantic review; numeric geometry stays source-derived'))
    write_csv(out/'comparison.csv',rows)
    return out

from __future__ import annotations
import argparse
from pathlib import Path
import json
from .pipeline import run_batch
from .evaluation import evaluate_run


def main():
    parser=argparse.ArgumentParser(description='CAD to IFC modeling with local geometry parsing and optional AI assistance')
    commands=parser.add_subparsers(dest='command',required=True)
    run=commands.add_parser('run')
    run.add_argument('files',nargs='*',type=Path)
    run.add_argument('--cases',type=Path)
    run.add_argument('--output-root',type=Path)
    run.add_argument('--mode',choices=['rules','expanded_rules','fusion','layer_baseline'],default='rules')
    run.add_argument('--allow-cloud',action='store_true',help='Explicitly permit sending rendered CAD and entity/text evidence to configured model service')
    run.add_argument('--classroom',action='store_true',help='Use the resilient modeling route with explicit assumptions and source reference fallback (legacy flag name)')
    run.add_argument('--units',choices=['mm','cm','m'])
    run.add_argument('--config',type=Path)
    ev=commands.add_parser('evaluate')
    ev.add_argument('run',type=Path)
    ev.add_argument('--reference',type=Path,nargs='+',required=True)
    args=parser.parse_args()
    if args.command=='evaluate':
        print(evaluate_run(args.run,args.reference));return
    files=list(args.files)
    if args.cases:
        from .ingestion import discover_inputs
        files.extend(discover_inputs(args.cases))
    if not files:parser.error('Supply files or --cases directory')
    result=run_batch(files,args.output_root,args.mode,args.allow_cloud,args.units,args.config,classroom=args.classroom)
    print(result)
    manifest=json.loads((result/'manifest.json').read_text(encoding='utf-8'))
    for c in manifest['cases']:
        print(f'{c["case_id"]}: {c["status"]}, IFC={c["ifc_count"]}, unresolved={c["unresolved_count"]}, LLM={c["llm_status"]}')
    if any(c['status']!='completed' for c in manifest['cases']):raise SystemExit(1)

if __name__=='__main__':main()

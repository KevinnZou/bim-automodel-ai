from __future__ import annotations
from collections import Counter
from datetime import datetime
import importlib.metadata
import json
from pathlib import Path
import platform
import shutil
import subprocess
import time
import traceback
import uuid
from zoneinfo import ZoneInfo
import yaml
from dotenv import load_dotenv
from .ingestion import import_case, identify_case_id
from .common import dump_json, write_csv, sha256
from .recognition import recognize, bind_topology
from .ifc_export import export_ifc
from .validation import create_ids, validate_ifc, mesh_figure
from .preview import render_plan
from .llm import enrich,PROMPT
from .understanding import understand

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / 'configs/default.yaml'
DEFAULT_EVALUATION = ROOT / 'configs/evaluation.yaml'


def run_batch(paths, output_root=None, mode='rules', allow_cloud=False, unit_override=None, config_path=None,demo_options=None,classroom=False):
    paths = list(paths)
    if not paths:
        raise ValueError('Select at least one input drawing.')
    load_dotenv(ROOT / '.env', override=False)
    if mode not in ('rules', 'expanded_rules', 'fusion', 'layer_baseline'):
        raise ValueError('mode must be rules, expanded_rules, layer_baseline or fusion')
    config_path = Path(config_path or DEFAULT_CONFIG)
    config = yaml.safe_load(config_path.read_text(encoding='utf-8'))
    architecture_options={**config.get('architectural_demo',{}),**(demo_options or {})}
    stamp = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S')
    run_id = f'{stamp}_{uuid.uuid4().hex[:8]}'
    run = Path(output_root or ROOT / 'outputs') / run_id
    run.mkdir(parents=True, exist_ok=False)
    if classroom:
        from .classroom import expand_archives
        paths=expand_archives(paths,run/'archive_inputs')
    shutil.copy2(config_path, run / 'config.yaml')
    shutil.copy2(DEFAULT_EVALUATION, run / 'evaluation.yaml')
    shutil.copy2(PROMPT, run / 'prompt.txt')
    shutil.copy2(ROOT / 'prompts/drawing-understanding-v2.txt',run/'drawing-understanding-prompt.txt')
    create_ids(run / 'minimum.ids')
    try:
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, stderr=subprocess.DEVNULL, text=True).strip()
        dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip())
    except Exception:
        commit, dirty = None, None
    code_hashes = {str(p.relative_to(ROOT)): sha256(p) for p in sorted((ROOT / 'src').rglob('*.py'))}
    start = time.perf_counter()
    manifest = dict(run_id=run_id, created_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
        mode=mode, classroom=classroom, allow_cloud=allow_cloud, unit_override=unit_override,architectural_demo_options=architecture_options, python=platform.python_version(),
        git_commit=commit, git_dirty=dirty, code_hashes=code_hashes,
        dependencies={n: importlib.metadata.version(n) for n in ('ezdxf','ifcopenshell','ifctester','shapely')},
        config_sha256=sha256(run / 'config.yaml'), evaluation_sha256=sha256(run / 'evaluation.yaml'),
        prompt_sha256=sha256(run / 'prompt.txt'),understanding_prompt_sha256=sha256(run/'drawing-understanding-prompt.txt'),cases=[])
    for index, source in enumerate(paths):
        source = Path(source).resolve()
        case_id = identify_case_id(source)
        case_id = ''.join(c if c.isalnum() or c in '_-' else '_' for c in case_id) or 'case'
        if any(c['case_id'] == case_id for c in manifest['cases']):
            case_id += f'_{index + 1}'
        out = run / 'cases' / case_id
        out.mkdir(parents=True)
        t0 = time.perf_counter()
        summary = dict(case_id=case_id, source_file=source.name, status='failed', error=None,
                       dataset_kind='unverified', predicted_count=0, ifc_count=0, unresolved_count=0, llm_status='not_run')
        try:
            summary['input_sha256'] = sha256(source)
            if classroom:
                from .classroom import process_case
                summary.update(process_case(source,out,case_id,config,architecture_options,mode,allow_cloud,
                    unit_override or config.get('unit_override'),run/'minimum.ids'))
            else:
                input_dir = out / 'input'
                input_dir.mkdir()
                drawing = import_case(source, input_dir, unit_override or config.get('unit_override'))
                summary['unit_assumptions']=drawing.get('unit_assumptions',[])
                dump_json(out / 'entities.json', drawing)
                write_csv(out / 'entities.csv', drawing['entities'])
                write_csv(out / 'layers.csv', [dict(layer=k, entity_count=v) for k, v in Counter(r['layer'] for r in drawing['entities']).items()])
                from .architectural import build_architectural_demo,has_dimension_schedule
                demo=None
                if architecture_options.get('enabled',True) and (not drawing['dataset_kind'].startswith('synthetic') or drawing['dataset_kind']=='synthetic_outline_dev') and (
                        any(e.get('native_component') for e in drawing['entities']) or not has_dimension_schedule(drawing)):
                    demo=build_architectural_demo(drawing,case_id,architecture_options)
                if demo:
                    components,modeling=demo
                    drawing['architectural_demo']=modeling
                    summary.update(modeling_profile=modeling['profile'],architectural_demo=modeling)
                    dump_json(out/'architectural_demo.json',modeling)
                    render_plan(drawing,components,out/'plan.png')
                    from .architectural_ai import review_architecture
                    interpretation=review_architecture(components,drawing,out,allow_cloud=allow_cloud and mode=='fusion',settings=config.get('llm'))
                    modeling['component_counts']=dict(Counter(c['category'] for c in components))
                    modeling['semantic_exclusions']=drawing.get('excluded_candidates',[])
                    dump_json(out/'architectural_demo.json',modeling)
                else:
                    interpretation=understand(drawing,out,allow_cloud=allow_cloud and mode=='fusion',settings=config.get('llm'))
                    components = recognize(drawing, case_id, mode=mode, settings=config.get('recognition'))
                dump_json(out / 'entities.json', drawing)
                render_plan(drawing, components, out / 'plan.png')
                llm = enrich(components, drawing, out / 'plan.png', out / 'llm_log.json',
                             allow_cloud=allow_cloud and mode == 'fusion' and not demo, settings=config.get('llm'))
                llm['stages']={'drawing_understanding':interpretation['status'],'semantic_classification':llm['status']}
                llm['calls']=[*interpretation['calls'],*llm['calls']]
                if demo:
                    llm.update(status=interpretation['status'],reason=interpretation.get('reason'),model=interpretation.get('model'))
                if allow_cloud and mode=='fusion' and interpretation['status']!='success' and not demo:
                    llm['status']='failed_or_partial'
                    llm['reason']='Drawing interpretation did not complete; see stage logs. Available rule/semantic results are retained.'
                dump_json(out/'llm_log.json',llm)
                from .opening_schedule import apply_opening_schedules
                opening_dimensions=apply_opening_schedules(components,drawing,drawing.get('architectural_demo'))
                dump_json(out/'opening_dimensions.json',opening_dimensions)
                topology = bind_topology(components)
                if demo:
                    modeling['component_counts']=dict(Counter(c['category'] for c in components))
                    dump_json(out/'architectural_demo.json',modeling)
                dump_json(out / 'topology.json', topology)
                from .interior import detect_interiors,plan_figure
                interior=detect_interiors(components,drawing,drawing.get('architectural_demo'))
                from .furniture import detect_furniture,review_furniture
                furniture=detect_furniture(drawing,components,interior,drawing.get('architectural_demo'))
                from .symbol_library import LIBRARY
                shutil.copy2(LIBRARY,out/'furniture-symbol-library.json')
                dump_json(out/'symbol_library_log.json',furniture['symbol_library'])
                from .interior_context import complete_interior_context
                complete_interior_context(interior,furniture,components)
                furniture_settings={**config.get('llm',{}),'furniture_unknown_only':True,'furniture_text_only':True,
                    'furniture_require_detail':True,'furniture_groups_per_request':8,'_deadline':time.monotonic()+25}
                furniture_log=review_furniture(furniture,out,allow_cloud=allow_cloud and mode=='fusion',settings=furniture_settings)
                complete_interior_context(interior,furniture,components)
                llm['calls'].extend(furniture_log['calls']);llm['stages']['furniture_semantics']=furniture_log['status']
                dump_json(out/'llm_log.json',llm)
                count = export_ifc(components, out / 'model.ifc', case_id, topology=topology,
                    unit_assumptions=drawing.get('unit_assumptions'),modeling_metadata=drawing.get('architectural_demo'),interior=interior,furniture=furniture)
                dump_json(out/'furniture.json',furniture)
                write_csv(out/'furniture.csv',furniture['items'],fields=['component_id','storey_id','label','furniture_kind','type_basis',
                    'source_name','source_entity_ids','source_entity_paths','space_id','space_name','length_mm','width_mm','height_mm',
                    'footprint_basis','height_verified','semantic_confidence','library_evidence','modeling_assumptions','warnings','ifc_guid'])
                dump_json(out/'interior.json',interior)
                write_csv(out/'spaces.csv',interior['spaces'],fields=['space_id','storey_id','name','name_basis','kind','area_m2',
                    'source_names','source_labels','boundary_component_ids','door_ids','height_mm','height_basis','height_verified','warnings','ifc_guid'])
                write_csv(out/'door_spaces.csv',interior['door_connections'])
                for index,level in enumerate(interior['storeys']):
                    if level['space_count']:
                        plan_figure(interior,[*components,*furniture['items']],level['storey_id']).write_html(str(out/f'interior-floor-{index+1}.html'),include_plotlyjs=True)
                validation = validate_ifc(out / 'model.ifc', out, run / 'minimum.ids')
                dump_json(out / 'predictions.json', components)
                write_csv(out / 'predictions.csv', components, fields=[
                    'component_id','case_id','storey_id','label','category','geometry_status','x_mm','y_mm','z_mm',
                    'length_mm','width_mm','height_mm','rotation_deg','semantic_confidence','confidence_basis','host_id',
                    'source_file','source_entity_ids','dimension_evidence','warnings','ifc_guid','footprint_mm'])
                meshes = json.loads((out / 'meshes.json').read_text(encoding='utf-8'))
                mesh_figure(meshes).write_html(str(out / 'viewer.html'), include_plotlyjs=True,config={'scrollZoom':True,'displaylogo':False})
                numeric = [(c, k) for c in components if c.get('ifc_guid') for k in ('x_mm','y_mm','z_mm','length_mm','width_mm','height_mm','rotation_deg')]
                evidenced = sum(any(e['field'] == k and e['value'] == c[k] and e['entity_ids'] for e in c['dimension_evidence']) for c, k in numeric)
                summary.update(status='completed' if validation['passed'] else 'validation_failed',
                    dataset_kind=drawing['dataset_kind'], entity_count=len(drawing['entities']),
                    predicted_count=len(components), ifc_count=count,
                    unresolved_count=sum(c['geometry_status'] != 'resolved' for c in components),
                    categories=dict(Counter(c['category'] for c in components)), topology_edges=len(topology),
                    interior_summary=interior['summary'],
                    furniture_summary=furniture['summary'],
                    llm_status=llm['status'], validation_passed=validation['passed'],
                    understanding_status=interpretation['status'],excluded_candidate_count=len(drawing.get('excluded_candidates',[])),
                    ids_pass_rate=validation['ids_component_pass_rate'],
                    geometry_numeric_evidence_ratio=evidenced / len(numeric) if numeric else None,
                    warnings=drawing['warnings'],
                    custom_object_recovery={k:v for k,v in drawing.get('custom_object_recovery',{}).items() if k!='objects'},
                    limitation=modeling['note'] if demo else 'Bounded rectangular/source-outline prototype; scanned PDFs and arbitrary curved geometry are unsupported.')
        except Exception as exc:
            summary['error'] = f'{type(exc).__name__}: {exc}'
            summary['error_code'] = getattr(exc,'code',None)
            (out / 'error.log').write_text(traceback.format_exc(), encoding='utf-8')
        summary['elapsed_seconds'] = round(time.perf_counter() - t0, 3)
        dump_json(out / 'summary.json', summary)
        manifest['cases'].append(summary)
        dump_json(run / 'manifest.json', manifest)
    manifest['elapsed_seconds'] = round(time.perf_counter() - start, 3)
    manifest['formal_engineering_evaluation'] = False
    dump_json(run / 'manifest.json', manifest)
    write_csv(run / 'batch_summary.csv', manifest['cases'])
    costs = []
    for case in manifest['cases']:
        log_path = run / 'cases' / case['case_id'] / 'llm_log.json'
        calls = json.loads(log_path.read_text(encoding='utf-8')).get('calls', []) if log_path.exists() else []
        usage = [c.get('usage') for c in calls]
        estimates = [c.get('estimated_usd') for c in calls]
        lower=[c.get('estimated_usd_low',c.get('estimated_usd')) for c in calls]
        costs.append(dict(case_id=case['case_id'], llm_status=case['llm_status'], api_attempts=len(calls),
            prompt_tokens=sum(u.get('prompt_tokens', 0) for u in usage) if all(u is not None for u in usage) else None,
            completion_tokens=sum(u.get('completion_tokens', 0) for u in usage) if all(u is not None for u in usage) else None,
            api_estimated_usd=sum(estimates) if all(v is not None for v in estimates) else None,
            api_estimated_usd_low=sum(lower) if all(v is not None for v in lower) else None,
            currency='USD',
            cost_basis=';'.join(sorted({c.get('cost_basis','usage_unavailable') for c in calls})) if calls else 'no_model_calls',
            elapsed_seconds=case['elapsed_seconds'], human_minutes=None))
    write_csv(run / 'time_cost.csv', costs)
    (run / 'run.log').write_text('\n'.join(f'{c["case_id"]}: {c["status"]}; IFC={c["ifc_count"]}; unresolved={c["unresolved_count"]}; {c["elapsed_seconds"]}s' for c in manifest['cases']), encoding='utf-8')
    return run

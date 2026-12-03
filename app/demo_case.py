"""Local pointer to a verified, already processed classroom demonstration."""
from hashlib import sha256
import json
from pathlib import Path
from app.ai_status import ai_state


def ready_demo(workspace):
    root=Path(workspace).resolve()
    try:
        spec=json.loads((root/'classroom-demo.json').read_text(encoding='utf-8'))
        run=(root/spec['run']).resolve()
        if not run.is_relative_to(root) or run==root:return None
        manifest=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
        if len(manifest['cases'])!=1:return None
        case=manifest['cases'][0];folder=run/'cases'/case['case_id']
        if case['status']!='completed' or not case.get('validation_passed') or case.get('reference_only'):return None
        if case.get('export_errors') or case.get('fallback_events'):return None
        log=json.loads((folder/'llm_log.json').read_text(encoding='utf-8'))
        stages=('drawing_intake','drawing_understanding','furniture_semantics')
        if ai_state(manifest,log)!='success' or any(log.get('stages',{}).get(s)!='success' for s in stages):return None
        if any(not (folder/name).is_file() for name in ('predictions.json','meshes.json','interior.json','furniture.json','viewer.html')):return None
        if sha256((folder/'model.ifc').read_bytes()).hexdigest()!=spec['ifc_sha256']:return None
        return dict(run=run,title=spec['title'],case=case,manifest=manifest)
    except (OSError,ValueError,KeyError,TypeError):
        return None

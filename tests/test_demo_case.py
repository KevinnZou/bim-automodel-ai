from hashlib import sha256
import json
from pathlib import Path
import pytest
from app.demo_case import ready_demo


def write_record(root):
    run=root/'record';folder=run/'cases/test';folder.mkdir(parents=True)
    (run/'manifest.json').write_text(json.dumps(dict(mode='fusion',allow_cloud=True,cases=[dict(case_id='test',status='completed',validation_passed=True)])))
    log=dict(status='success',calls=[dict(status='success')],stages={s:'success' for s in ('drawing_intake','drawing_understanding','furniture_semantics')})
    (folder/'llm_log.json').write_text(json.dumps(log))
    for name in ('predictions.json','meshes.json','interior.json','furniture.json','viewer.html'):(folder/name).write_text('test fixture')
    (folder/'model.ifc').write_bytes(b'test fixture')
    spec=dict(run=run.name,title='幼儿园 · AI 辅助演示',ifc_sha256=sha256((folder/'model.ifc').read_bytes()).hexdigest())
    (root/'classroom-demo.json').write_text(json.dumps(spec))
    return run,folder,log,spec


@pytest.mark.parametrize('problem',['partial_ai','missing_mesh','changed_ifc','path_escape'])
def test_unready_or_changed_model_is_not_offered_as_complete_demo(tmp_path,problem):
    run,folder,log,spec=write_record(tmp_path)
    assert ready_demo(tmp_path)['run']==run
    if problem=='partial_ai':
        log['stages']['drawing_intake']='failed_or_partial';(folder/'llm_log.json').write_text(json.dumps(log))
    elif problem=='missing_mesh':(folder/'meshes.json').unlink()
    elif problem=='changed_ifc':(folder/'model.ifc').write_bytes(b'changed')
    else:
        spec['run']='../outside';(tmp_path/'classroom-demo.json').write_text(json.dumps(spec))
    assert ready_demo(tmp_path) is None


def test_opening_pinned_result_never_rebuilds_or_calls_model(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    from bim_automodel.pipeline import ROOT,run_batch
    from app import workspace
    root=Path(__import__('os').environ['BIM_WORKSPACE_OUTPUT_DIR'])
    run=run_batch([ROOT/'data/classroom_demo/社区服务中心_含家具.dxf'],output_root=root,classroom=True)
    manifest=json.loads((run/'manifest.json').read_text());manifest.update(mode='fusion',allow_cloud=True)
    (run/'manifest.json').write_text(json.dumps(manifest));folder=run/'cases'/manifest['cases'][0]['case_id']
    (folder/'llm_log.json').write_text(json.dumps(dict(status='success',calls=[dict(status='success')],stages={s:'success' for s in ('drawing_intake','drawing_understanding','furniture_semantics')})))
    (root/'classroom-demo.json').write_text(json.dumps(dict(run=run.name,title='幼儿园 · AI 辅助演示',ifc_sha256=sha256((folder/'model.ifc').read_bytes()).hexdigest())))
    def forbidden(*a,**k):raise AssertionError('Opening a completed demo must not rebuild or call API')
    monkeypatch.setattr(workspace,'run_batch',forbidden)
    monkeypatch.setattr('bim_automodel.llm.request_json',forbidden)
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90).run()
    assert not ui.exception
    ui.button(key='open_classroom_demo').click().run()
    assert not ui.exception and ui.session_state['page']=='result'
    assert ui.session_state['active_run']==str(run)
    assert [m.value for m in ui.metric]==['58','85']

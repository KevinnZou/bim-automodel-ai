"""Acceptance of the furnished source input and the classroom UI route."""
from copy import deepcopy
import hashlib
import io
import json
from zipfile import ZipFile

import ifcopenshell
import pytest
from streamlit.testing.v1 import AppTest

from app.ui import DEMO_SOURCE, sample_zip
from bim_automodel.furniture import reconcile_building_candidates
from bim_automodel.pipeline import ROOT, run_batch


@pytest.fixture(scope='module')
def demo(tmp_path_factory):
    run=run_batch([DEMO_SOURCE],tmp_path_factory.mktemp('complete_demo'),classroom=True,mode='expanded_rules')
    folder=run/'cases'/DEMO_SOURCE.stem
    read=lambda name:json.loads((folder/name).read_text())
    return run,folder,read


def test_furnished_demo_exports_real_spaces_furniture_and_clean_building_counts(demo):
    run,folder,read=demo;case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['status']=='completed' and case['validation_passed']
    assert case['ifc_count']==58 and case['predicted_count']==58 and case['unresolved_count']==0
    assert not case['fallback_events'] and not case['export_errors'] and not case['reference_only']
    assert case['interior_summary']['space_count']==case['interior_summary']['named_space_count']==10
    assert case['furniture_summary']['count']==case['furniture_summary']['exported_count']==85
    assert case['furniture_summary']['unclassified_count']==0
    assert not any(case['building_connection_summary'][key] for key in ('step_top_mismatch_count','plate_conflict_count','source_beam_conflict_count'))
    model=ifcopenshell.open(str(folder/'model.ifc'))
    assert len(model.by_type('IfcSpace'))==10
    assert len(model.by_type('IfcFurniture'))+len(model.by_type('IfcSanitaryTerminal'))==85
    assert len(model.by_type('IfcDoor'))==len(model.by_type('IfcWindow'))==11
    assert len(model.by_type('IfcRoof'))==len(model.by_type('IfcStair'))==1
    assert read('validation.json')['schema_issue_count']==read('validation.json')['geometry_error_count']==0
    assert all(i['space_id'] and not i['height_verified'] for i in read('furniture.json')['items'])
    assert len(read('building_completion.json')['superseded_furniture_candidates'])==88


def test_example_download_contains_the_same_cad_and_reruns_through_zip_import(tmp_path):
    payload=sample_zip()
    with ZipFile(io.BytesIO(payload)) as archive:
        assert archive.namelist()==[DEMO_SOURCE.name]
        assert archive.read(DEMO_SOURCE.name)==DEMO_SOURCE.read_bytes()
    path=tmp_path/'downloaded-example.zip';path.write_bytes(payload)
    run=run_batch([path],tmp_path/'out',classroom=True,mode='expanded_rules')
    case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['status']=='completed' and case['ifc_count']==58 and case['unresolved_count']==0
    assert case['furniture_summary']['exported_count']==85


def test_furniture_reconciliation_preserves_foreign_paths_floors_and_real_building_candidates(demo):
    _,_,read=demo
    base=deepcopy(read('building_completion.json')['superseded_furniture_candidates'][0]['component'])
    candidates=[deepcopy(base)]
    for changes in [dict(source_file='different.dxf'),dict(storey_id='L2'),dict(candidate_uid='another-insert/same-handle'),
                    dict(category='wall'),dict(is_untyped_opening=True),dict(modeling_basis='source_custom_object'),
                    dict(footprint_mm=[[30000,30000],[31000,30000],[31000,31000],[30000,31000]])]:
        row=deepcopy(base);row.update(changes,component_id='negative-'+str(len(candidates)));candidates.append(row)
    before=deepcopy(candidates)
    retained,removed=reconcile_building_candidates(candidates,read('furniture.json'))
    assert candidates==before
    assert [r['component_id'] for r in retained]==[r['component_id'] for r in candidates[1:]]
    assert len(removed)==1 and removed[0]['component']['component_id']==base['component_id']


def test_ui_runs_complete_example_and_switches_views_without_rebuilding(monkeypatch):
    def forbidden(*args,**kwargs):raise AssertionError('Local demo must not call an API')
    monkeypatch.setattr('bim_automodel.llm.requests.post',forbidden)
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90).run()
    assert not ui.exception and ui.radio(key='new_engine').value=='本地快速建模'
    assert len([b for b in ui.button if b.label.startswith('体验')])==1
    assert not next(e for e in ui.expander if e.label=='开发工具').proto.expanded
    ui.button(key='try_demo').click().run()
    assert not ui.exception and not ui.error and ui.title[0].value=='模型已生成'
    run=__import__('pathlib').Path(ui.session_state['active_run'])
    manifest=json.loads((run/'manifest.json').read_text());assert manifest['origin']=='workspace' and not manifest['allow_cloud']
    path=run/'cases'/DEMO_SOURCE.stem/'model.ifc';before=hashlib.sha256(path.read_bytes()).hexdigest()
    assert {'三维模型','内部布局','原始图纸','识别清单'}<={t.label for t in ui.tabs}
    assert not any(t.label in ('家具清单','查模与定位') for t in ui.tabs)
    assert not next(e for e in ui.expander if e.label=='识别说明与高级设置').proto.expanded
    view=next(r for r in ui.radio if r.label=='查看方式');assert view.value=='内部剖切'
    view.set_value('完整模型').run();assert not ui.exception
    next(r for r in ui.radio if r.label=='清单内容').set_value('家具与洁具').run()
    assert not ui.exception and any(b.label=='下载家具清单 CSV' for b in ui.get('download_button'))
    assert any(b.label=='下载 IFC 模型' and not b.disabled for b in ui.get('download_button'))
    assert hashlib.sha256(path.read_bytes()).hexdigest()==before


def test_history_defaults_to_workspace_records_and_retains_development_records(tmp_path,monkeypatch):
    from app import ui
    monkeypatch.setattr(ui,'ROOT',tmp_path)
    for name,fields in [('public',dict(origin='workspace',elapsed_seconds=1)),('development',dict(elapsed_seconds=1)),('unfinished',dict(origin='workspace'))]:
        folder=tmp_path/'outputs'/name;folder.mkdir(parents=True)
        (folder/'manifest.json').write_text(json.dumps(dict(run_id=name,cases=[],**fields)))
    assert {p.name for p,m in ui.stored_runs()}=={'public'}
    assert {p.name for p,m in ui.stored_runs(include_development=True)}=={'public','development'}
    assert (tmp_path/'outputs/development/manifest.json').is_file()

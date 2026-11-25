from pathlib import Path
from copy import deepcopy
import json,tempfile,zipfile
import pytest,yaml
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.ingestion import import_case,discover_inputs,parse_pdf
from bim_automodel.cad import DrawingError
from bim_automodel.recognition import recognize,bind_topology
from bim_automodel.evaluation import metrics,load_reference


@pytest.mark.parametrize('name',['course_01_lines','course_02_tables','course_03_pdf'])
def test_construction_style_cases(tmp_path,name):
    case=ROOT/'data/course_dev'/name
    drawing=import_case(case/'case.yaml',tmp_path/'input')
    predicted=recognize(drawing,name);bind_topology(predicted)
    assert len(predicted)==13
    assert all(p['geometry_status']=='resolved' for p in predicted),[(p['label'],p['warnings']) for p in predicted]
    rows,*_=metrics(predicted,load_reference(case/'reference.json'))
    assert rows[-1]['f1']==1
    assert rows[-1]['height_mm_mae']==pytest.approx(0)
    assert rows[-1]['length_mm_mae']<.01
    physical={e['entity_id'] for e in drawing['entities']}
    assert all(set(p['source_entity_ids'])<=physical for p in predicted)
    assert all(set(e['entity_ids'])<=physical for p in predicted for e in p['dimension_evidence'])


def test_schedule_values_cite_both_sheet_and_cell(tmp_path):
    drawing=import_case(ROOT/'data/course_dev/course_01_lines/case.yaml',tmp_path/'input')
    c=next(c for c in recognize(drawing,'test') if c['label']=='W1')
    evidence=next(e for e in c['dimension_evidence'] if e['field']=='height_mm')
    assert evidence['source_file']=='schedule.dxf'
    assert any(i.startswith('sheet2:') for i in evidence['entity_ids'])
    assert any(i.startswith('sheet1:') for i in evidence['entity_ids'])


def test_multiple_plans_require_verified_alignment(tmp_path):
    source=ROOT/'data/course_dev/course_01_lines/case.yaml'
    spec=yaml.safe_load(source.read_text())
    spec['sheets'][1]['role']='plan'
    for sheet in spec['sheets']:sheet['file']=str((source.parent/sheet['file']).resolve())
    p=tmp_path/'case.yaml';p.write_text(yaml.safe_dump(spec))
    with pytest.raises(DrawingError,match='alignment'):import_case(p,tmp_path/'input')


def test_multisheet_case_preserves_which_sheet_assumed_units(tmp_path):
    import shutil,ezdxf
    source=tmp_path/'case'
    shutil.copytree(ROOT/'data/course_dev/course_01_lines',source)
    doc=ezdxf.readfile(source/'plan.dxf');doc.units=0;doc.saveas(source/'plan.dxf')
    drawing=import_case(source/'case.yaml',tmp_path/'input')
    assert drawing['unit_assumptions']==[dict(source_file='plan.dxf',assumed_unit='mm',reason='missing_declaration',verified=False)]
    assert len(recognize(drawing,'test'))==13
    assert any(e.get('unit_assumption')=='mm' for e in drawing['entities'] if e['source_file']=='plan.dxf')
    assert all(not e.get('unit_assumption') for e in drawing['entities'] if e['source_file']=='schedule.dxf')


def test_pdf_refuses_unverified_scale():
    p=ROOT/'data/course_dev/course_03_pdf/plan.pdf'
    with pytest.raises(DrawingError,match='calibration'):parse_pdf(p)
    source=yaml.safe_load((p.parent/'case.yaml').read_text())['sheets'][0]['pdf_calibration']
    broken=deepcopy(source);broken['distance_mm']=12345
    with pytest.raises(DrawingError,match='dimension text'):parse_pdf(p,broken)


def test_discovery_does_not_count_sheets_as_cases():
    inputs=discover_inputs(ROOT/'data/course_dev')
    assert len(inputs)==3
    assert all(p.name=='case.yaml' for p in inputs)


def test_case_archive(tmp_path):
    case=ROOT/'data/course_dev/course_01_lines'
    archive=tmp_path/'course_01_lines.zip'
    with zipfile.ZipFile(archive,'w') as z:
        for name in ('case.yaml','plan.dxf','schedule.dxf'):z.write(case/name,name)
    drawing=import_case(archive,tmp_path/'input')
    assert len(recognize(drawing,'test'))==13
    with zipfile.ZipFile(tmp_path/'bad.zip','w') as z:z.writestr('../escape.txt','bad')
    with pytest.raises(DrawingError,match='invalid path'):import_case(tmp_path/'bad.zip',tmp_path/'badinput')


def test_layer_baseline_and_table_rules_are_distinct(tmp_path):
    drawing=import_case(ROOT/'data/course_dev/course_02_tables/case.yaml',tmp_path/'input')
    baseline=recognize(deepcopy(drawing),'test',mode='layer_baseline')
    rules=recognize(deepcopy(drawing),'test',mode='rules')
    assert all(p['category']=='unknown' for p in baseline)
    assert all(p['category']!='unknown' for p in rules)


def test_ifc_topology_connections(tmp_path):
    import ifcopenshell
    run=run_batch([ROOT/'data/course_dev/course_01_lines/case.yaml'],tmp_path/'runs')
    model=ifcopenshell.open(str(run/'cases/course_01_lines/model.ifc'))
    names={r.Name for r in model.by_type('IfcRelConnectsElements')}
    assert {'wall_adjacent','beam_column_intersection','base_at_slab_top'}<=names
    assert len(model.by_type('IfcRelFillsElement'))==2


def test_submission_preserves_results_without_credentials(tmp_path,monkeypatch):
    import subprocess
    import bim_automodel.submission as submission
    run=run_batch([ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf'],tmp_path/'runs')
    fake=tmp_path/'repo';fake.mkdir()
    subprocess.run(['git','init','-q',str(fake)],check=True)
    (fake/'README.md').write_text('demo')
    (fake/'.env.private').write_text('PRIVATE_TEST_VALUE')
    (fake/'report_templates').mkdir();(fake/'report_templates/timing.csv').write_text('case_id,minutes\n')
    monkeypatch.setattr(submission,'ROOT',fake)
    out=submission.assemble(run,output_root=fake/'outputs')
    assert (out/'runs/main/cases/demo_01_basic/model.ifc').exists()
    assert not (out/'source/.env.private').exists()
    assert (out/'source/README.md').exists()
    payload=json.loads((out/'report_data.json').read_text())
    assert payload['real_engineering_cases']==0
    assert payload['formal_engineering_failure_count']==0

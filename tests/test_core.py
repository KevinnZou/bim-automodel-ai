from __future__ import annotations
from copy import deepcopy
import json
from pathlib import Path
import math
import ezdxf
import ifcopenshell
import pytest
from ezdxf import units
from bim_automodel.cad import parse_dxf,DrawingError
from bim_automodel.recognition import recognize,bind_topology
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.evaluation import metrics,match,load_reference,evaluate_run
from bim_automodel.llm import apply_semantics,enrich
from bim_automodel.common import CATEGORIES


@pytest.fixture(scope='module')
def batch(tmp_path_factory):
    return run_batch(sorted((ROOT/'data/synthetic_dev').glob('*/plan.dxf')),tmp_path_factory.mktemp('runs'))


@pytest.mark.parametrize('name,count',[('demo_01_basic',13),('demo_02_rotated',13),('demo_03_incomplete',11)])
def test_full_pipeline(batch,name,count):
    folder=batch/'cases'/name
    summary=json.loads((folder/'summary.json').read_text())
    assert summary['status']=='completed',summary
    assert summary['ifc_count']==count
    assert summary['geometry_numeric_evidence_ratio']==1
    assert summary['llm_status']=='not_run'
    predictions=json.loads((folder/'predictions.json').read_text())
    assert {p['category'] for p in predictions}==set(CATEGORIES)
    assert len(predictions)==13
    validation=json.loads((folder/'validation.json').read_text())
    assert validation['schema_issue_count']==0
    assert validation['ids_passed_components']==count
    assert validation['mesh_count']==count
    assert all(r['opening_and_wall_valid'] for r in validation['opening_relations'])


def test_ifc_units_and_real_opening_volumes(batch):
    folder=batch/'cases/demo_01_basic'
    model=ifcopenshell.open(str(folder/'model.ifc'))
    length=next(u for u in model.by_type('IfcSIUnit') if u.UnitType=='LENGTHUNIT')
    assert length.Name=='METRE' and length.Prefix is None
    meshes=json.loads((folder/'meshes.json').read_text())
    wall=next(m for m in meshes if m['label']=='W1')
    assert wall['bounds_m'][1][0]==pytest.approx(6)
    assert wall['bounds_m'][1][2]==pytest.approx(3)
    assert wall['volume_m3']==pytest.approx(6*.2*3-.9*.2*2.1,abs=1e-6)
    wall2=next(m for m in meshes if m['label']=='W2')
    assert wall2['volume_m3']==pytest.approx(6*.2*3-1.5*.2*1.5,abs=1e-6)
    assert len(model.by_type('IfcRelVoidsElement'))==2
    assert len(model.by_type('IfcRelFillsElement'))==2


def test_missing_dimensions_never_modeled(batch):
    folder=batch/'cases/demo_03_incomplete'
    predictions=json.loads((folder/'predictions.json').read_text())
    for p in predictions:
        if p['label'] in ('W4','S1'):
            assert p['height_mm'] is None
            assert p['geometry_status']=='unresolved'
            assert 'ifc_guid' not in p
    model=ifcopenshell.open(str(folder/'model.ifc'))
    assert not model.by_type('IfcSlab')


def test_rotation_preserves_geometry_and_evidence(batch):
    folder=batch/'cases/demo_02_rotated'
    predictions=json.loads((folder/'predictions.json').read_text())
    refs=load_reference(ROOT/'data/synthetic_dev/demo_02_rotated/reference.json')
    lookup={r['component_id']:r for r in refs}
    for p in predictions:
        t=lookup[p['label']]
        assert p['x_mm']==pytest.approx(t['x_mm'],abs=1e-4)
        assert p['rotation_deg']==pytest.approx(30,abs=1e-5)
        assert p['length_mm']==pytest.approx(t['length_mm'],abs=1e-4)
        assert p['width_mm']==pytest.approx(t['width_mm'],abs=1e-4)
        assert len(p['dimension_evidence'])==7


def test_eval_spatial_one_to_one_duplicate_predictions():
    truth=load_reference(ROOT/'data/synthetic_dev/demo_01_basic/reference.json')
    p=deepcopy(truth[1]);p['geometry_status']='resolved'
    rows,m,fp,fn=metrics([p,deepcopy(p)],[truth[1]])
    r=next(r for r in rows if r['category']=='overall')
    assert (r['tp'],r['fp'],r['fn'])==(1,1,0)
    assert r['precision']==.5 and r['recall']==1
    assert r['f1']==pytest.approx(2/3)


def test_eval_wrong_category_or_storey_is_not_correct():
    t=load_reference(ROOT/'data/synthetic_dev/demo_01_basic/reference.json')[1]
    p=deepcopy(t);p['category']='column'
    assert match([p],[t])[0]==[]
    p=deepcopy(t);p['storey_id']='OTHER'
    assert match([p],[t])[0]==[]


def test_eval_dimension_coverage_includes_missing_predictions():
    truth=load_reference(ROOT/'data/synthetic_dev/demo_01_basic/reference.json')[1:3]
    p=deepcopy(truth[0]);p['height_mm']=None
    r=metrics([p],truth)[0][-1]
    assert r['height_mm_mae'] is None
    assert r['height_mm_coverage']==0
    assert r['length_mm_coverage']==.5


def test_evaluation_report(batch):
    out=evaluate_run(batch,sorted((ROOT/'data/synthetic_dev').glob('*/reference.json')))
    failures=json.loads((out/'failures.json').read_text())
    assert len(failures)==2
    assert {f['failure_type'] for f in failures}=={'unresolved_geometry'}
    assert all((batch/f['screenshot_path']).exists() for f in failures)
    assert json.loads((out/'evaluation_manifest.json').read_text())['synthetic_reference']


@pytest.mark.parametrize('unit,scale',[(units.MM,1),(units.CM,10),(units.M,1000)])
def test_units(tmp_path,unit,scale):
    doc=ezdxf.new();doc.units=unit
    doc.modelspace().add_line((0,0),(1,2))
    p=tmp_path/'unit.dxf';doc.saveas(p)
    drawing=parse_dxf(p)
    assert not drawing['unit_assumptions']
    r=drawing['entities'][0]
    assert r['points_mm'][1][:2]==pytest.approx([scale,2*scale])


def test_nested_block_base_scale_rotation(tmp_path):
    doc=ezdxf.new();doc.units=units.MM
    doc.layers.new('COLUMN')
    inner=doc.blocks.new('INNER',base_point=(10,20))
    shape=inner.add_lwpolyline([(10,20),(110,20),(110,70),(10,70)],close=True)
    outer=doc.blocks.new('OUTER')
    ref=outer.add_blockref('INNER',(1000,0),dxfattribs={'rotation':90,'xscale':2,'yscale':2})
    top=doc.modelspace().add_blockref('OUTER',(100,200),dxfattribs={'rotation':90,'layer':'COLUMN'})
    p=tmp_path/'nested.dxf';doc.saveas(p)
    row=next(r for r in parse_dxf(p)['entities'] if r['type']=='LWPOLYLINE')
    assert row['layer']=='COLUMN'
    assert row['block_path']==[top.dxf.handle,ref.dxf.handle]
    assert row['entity_id']==shape.dxf.handle
    assert row['raw_points'][0][:2]==[10,20]
    assert row['points_mm'][0][:2]==pytest.approx([100,1200])
    assert row['points_mm'][1][:2]==pytest.approx([-100,1200])
    assert row['points_mm'][2][:2]==pytest.approx([-100,1100])


def test_undefined_units_default_to_mm_but_record_assumption(tmp_path):
    d=ezdxf.new();d.units=0;d.modelspace().add_line((0,0),(1,1));p=tmp_path/'none.dxf';d.saveas(p)
    drawing=parse_dxf(p)
    assert drawing['source_unit_code']==0 and drawing['effective_unit_code']==4
    assert drawing['unit_scale_to_mm']==1 and drawing['entities'][0]['points_mm'][1]==[1,1,0]
    assert drawing['unit_assumptions']==[dict(source_file='none.dxf',assumed_unit='mm',reason='missing_declaration',verified=False)]
    assert ezdxf.readfile(p).units==0
    override=parse_dxf(p,'m')
    assert override['unit_scale_to_mm']==1000 and not override['unit_assumptions']
    assert override['entities'][0]['points_mm'][1]==[1000,1000,0]


def test_unit_typo_is_not_silently_assumed_mm(tmp_path):
    document=ezdxf.new();document.units=0;path=tmp_path/'input.dxf';document.saveas(path)
    with pytest.raises(DrawingError,match='Unsupported unit override'):parse_dxf(path,'metre_typo')


def test_unitless_file_reaches_ifc_and_retains_assumption_in_export(tmp_path):
    from bim_automodel.common import sha256
    from ifcopenshell.util.element import get_psets
    source=tmp_path/'unitless.dxf'
    document=ezdxf.readfile(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf')
    document.units=0;document.saveas(source);original=sha256(source)
    run=run_batch([source],tmp_path/'runs')
    summary=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert summary['status']=='completed' and summary['ifc_count']==13 and summary['validation_passed']
    assert summary['unit_assumptions'][0]['assumed_unit']=='mm' and summary['unit_assumptions'][0]['verified'] is False
    model=ifcopenshell.open(str(run/'cases/unitless/model.ifc'))
    saved=json.loads(get_psets(model.by_type('IfcProject')[0])['Pset_AutoModelInput']['UnitAssumptionsJSON'])
    assert saved==summary['unit_assumptions']
    assert sha256(source)==original and ezdxf.readfile(source).units==0


@pytest.mark.parametrize('name,contents',[('empty.dxf',b''),('bad.dxf',b'not CAD'),('drawing.dwg',b'AC1027'),('scan.pdf',b'%PDF')])
def test_bad_inputs(tmp_path,name,contents):
    p=tmp_path/name;p.write_bytes(contents)
    with pytest.raises(DrawingError):parse_dxf(p)


def test_bad_file_does_not_stop_batch(tmp_path):
    p=tmp_path/'bad.dxf';p.write_text('bad')
    run=run_batch([p,ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf'],tmp_path/'runs')
    cases=json.loads((run/'manifest.json').read_text())['cases']
    assert [c['status'] for c in cases]==['failed','completed']


def test_llm_cannot_supply_geometry():
    c=recognize(parse_dxf(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf'),'test')
    original=deepcopy(c)
    payload={'candidates':[{'candidate_uid':p['candidate_uid'],'category':p['category'],'confidence':.8,
                          'evidence_entity_ids':p['source_entity_ids'],'reason':'layer evidence','height_mm':9999} for p in c]}
    with pytest.raises(Exception):apply_semantics(c,payload,{x for p in c for x in p['source_entity_ids']})
    assert c==original
    for p in payload['candidates']:p.pop('height_mm')
    apply_semantics(c,payload,{x for p in c for x in p['source_entity_ids']})
    assert [p['height_mm'] for p in c]==[p['height_mm'] for p in original]


def test_llm_fabricated_evidence_rejected_without_partial_mutation():
    c=recognize(parse_dxf(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf'),'test')
    original=deepcopy(c)
    payload={'candidates':[{'candidate_uid':p['candidate_uid'],'category':'unknown','confidence':.1,
                          'evidence_entity_ids':['fabricated'],'reason':'test'} for p in c]}
    with pytest.raises(ValueError):apply_semantics(c,payload,{'real'})
    assert c==original


def test_missing_key_does_not_call_network(monkeypatch,tmp_path):
    monkeypatch.setenv('LLM_API_KEY','')
    monkeypatch.setattr('bim_automodel.llm.requests.post',lambda *a,**kw:pytest.fail('Network must not be called'))
    result=enrich([{}],{},tmp_path/'missing.png',tmp_path/'log.json',allow_cloud=True)
    assert result['status']=='not_run'
    assert result['calls']==[]


def test_dimension_conflict_blocks_geometry():
    drawing=parse_dxf(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf')
    for row in drawing['entities']:
        if row.get('text','').startswith('C1 COLUMN '):
            row['text']=row['text'].replace('L=400','L=900')
    c=next(c for c in recognize(drawing,'test') if c['label']=='C1')
    assert c['geometry_status']=='unresolved'
    assert 'SCHEDULE_GEOMETRY_MISMATCH' in c['warnings']


def test_one_to_one_matching_rejects_duplicate():
    truth=load_reference(ROOT/'data/synthetic_dev/demo_01_basic/reference.json')[:1]
    predictions=[deepcopy(truth[0]),deepcopy(truth[0])]
    pairs,fp,fn=match(predictions,truth)
    assert len(pairs)==1 and len(fp)==1 and not fn


def test_llm_invalid_json_retries_are_bounded(monkeypatch,tmp_path):
    monkeypatch.setenv('LLM_API_KEY','unit-test-key')
    monkeypatch.setenv('LLM_MODEL','unit-test-model')
    calls=[]
    class Response:
        status_code=200
        headers={}
        def raise_for_status(self):pass
        def json(self):return {'choices':[{'message':{'content':'not json'}}]}
    def post(*a,**kw):calls.append(kw);return Response()
    monkeypatch.setattr('bim_automodel.llm.requests.post',post)
    image=tmp_path/'image.png';image.write_bytes(b'local-test-image')
    c=recognize(parse_dxf(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf'),'test')
    original=deepcopy(c)
    drawing=parse_dxf(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf')
    log=enrich(c,drawing,image,tmp_path/'log.json',allow_cloud=True,settings={'max_attempts':2})
    assert len(calls)==2
    assert log['status']=='failed_or_partial'
    assert c==original
    assert 'unit-test-key' not in (tmp_path/'log.json').read_text()

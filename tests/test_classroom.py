"""End-to-end classroom failure isolation, source fidelity and honest fallbacks."""
import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import zipfile
import ezdxf
import ifcopenshell
import numpy as np
import pymupdf as fitz
import pytest
from PIL import Image,ImageDraw
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.classroom import complete_verticals


def result(paths,tmp_path,**kwargs):
    run=run_batch(paths,output_root=tmp_path/'runs',classroom=True,**kwargs)
    cases=json.loads((run/'manifest.json').read_text())['cases']
    return run,cases


def drawing(tmp_path,name='neutral.dxf',unit=4):
    doc=ezdxf.new();doc.units=unit
    doc.modelspace().add_line((1000,2000),(9000,2000))
    doc.modelspace().add_arc((5000,4000),1000,0,180)
    doc.saveas(tmp_path/name);return tmp_path/name


def verified_model(run,case):
    assert case['status']=='completed',case
    folder=run/'cases'/case['case_id']
    v=json.loads((folder/'validation.json').read_text())
    assert v['passed'] and v['total_mesh_count']>0 and not v['schema_issue_count'] and not v['geometry_error_count']
    return folder,ifcopenshell.open(str(folder/'model.ifc')),v


def test_six_class_dimensions_unchanged_from_strict_route(tmp_path):
    path=ROOT/'data/course_dev/course_01_lines/case.yaml'
    strict=run_batch([path],output_root=tmp_path/'strict')
    run,cases=result([path],tmp_path)
    folder,model,v=verified_model(run,cases[0])
    a=json.loads((strict/'cases/course_01_lines/predictions.json').read_text());b=json.loads((folder/'predictions.json').read_text())
    fields=('category','footprint_mm','x_mm','y_mm','z_mm','length_mm','width_mm','height_mm','rotation_deg')
    assert [{k:c[k] for k in fields} for c in a]==[{k:c[k] for k in fields} for c in b]
    assert set(cases[0]['categories'])=={'wall','column','beam','slab','door','window'}
    assert not cases[0]['reference_only'] and v['mesh_count']==13


def test_unknown_layer_unitless_drawing_produces_traceable_reference(tmp_path):
    source=drawing(tmp_path,unit=0)
    run,cases=result([source],tmp_path)
    folder,model,v=verified_model(run,cases[0])
    assert cases[0]['reference_only'] and cases[0]['unit_assumptions'][0]['assumed_unit']=='mm'
    assert len(model.by_type('IfcBuildingElementProxy'))==2 and not model.by_type('IfcWall')
    assert v['mesh_count']==0 and v['reference_mesh_count']==2
    predictions=json.loads((folder/'predictions.json').read_text())
    assert all(c['source_entity_ids'] and c['modeling_assumptions'] for c in predictions)
    meshes=json.loads((folder/'meshes.json').read_text())
    assert abs(min(x for m in meshes for x,y,z in m['vertices_m'])-1)<.01
    assert abs(max(x for m in meshes for x,y,z in m['vertices_m'])-9)<.01


def test_missing_height_defaults_are_explicit_not_dimension_evidence(tmp_path):
    from bim_automodel.ingestion import import_case
    from bim_automodel.recognition import recognize
    source=tmp_path/'wall.dxf';doc=ezdxf.new();doc.units=4
    doc.modelspace().add_lwpolyline([(0,0),(6000,0),(6000,200),(0,200)],close=True,dxfattribs={'layer':'WALL'})
    doc.saveas(source)
    components=recognize(import_case(source,tmp_path/'input'),'wall')
    assert components[0]['height_mm'] is None
    complete_verticals(components,{'wall_height_mm':3300})
    assert components[0]['height_mm']==3300 and components[0]['geometry_status']=='resolved'
    height=next(e for e in components[0]['dimension_evidence'] if e['field']=='height_mm')
    assert height['source_type']=='DEMO_PARAMETER' and not height['entity_ids']
    run,cases=result([source],tmp_path,demo_options={'enabled':False,'wall_height_mm':3300})
    _,model,_=verified_model(run,cases[0]);assert len(model.by_type('IfcWall'))==1


@pytest.mark.parametrize('scan',[False,True])
def test_direct_pdf_without_manifest_or_calibration(scan,tmp_path):
    source=tmp_path/'drawing.pdf'
    doc=fitz.open();page=doc.new_page(width=400,height=300)
    if scan:
        image=Image.new('RGB',(800,600),'white');draw=ImageDraw.Draw(image)
        draw.rectangle((100,100,700,500),outline='black',width=10)
        draw.line((400,100,400,500),fill='black',width=8)
        stream=BytesIO();image.save(stream,format='PNG');page.insert_image(page.rect,stream=stream.getvalue())
    else:
        page.draw_rect(fitz.Rect(50,50,350,250));page.draw_line((200,50),(200,250))
        page.insert_text((40,280),'1:50')
        second=doc.new_page(width=400,height=300);second.draw_circle((100,100),40)
    doc.save(source);doc.close()
    run,cases=result([source],tmp_path)
    folder,model,v=verified_model(run,cases[0])
    assert cases[0]['reference_only'] and cases[0]['geometry_numeric_evidence_ratio'] is None
    assumptions=cases[0]['unit_assumptions'];assert assumptions and all(a['verified'] is False for a in assumptions)
    if scan:assert any('PDF_RASTER_TRACE' in w for w in cases[0]['warnings'])
    else:
        assert assumptions[0]['scale_denominator']==50
        assert len(model.by_type('IfcBuildingStorey'))==2


def test_zip_without_case_manifest_processes_each_drawing(tmp_path):
    a=drawing(tmp_path,'a.dxf');b=drawing(tmp_path,'b.dxf')
    source=tmp_path/'drawings.zip'
    with zipfile.ZipFile(source,'w') as archive:
        archive.write(a,'plans/a.dxf');archive.write(b,'plans/b.dxf')
    run,cases=result([source],tmp_path)
    assert len(cases)==2
    for case in cases:verified_model(run,case)


@pytest.mark.parametrize('stage',['interiors','furniture','cloud','preview'])
def test_optional_failures_keep_valid_core_model(stage,tmp_path,monkeypatch):
    from bim_automodel import interior,furniture,understanding,preview
    def fail(*args,**kwargs):raise RuntimeError('injected optional failure')
    if stage=='interiors':monkeypatch.setattr(interior,'detect_interiors',fail)
    if stage=='furniture':monkeypatch.setattr(furniture,'detect_furniture',fail)
    if stage=='cloud':
        from bim_automodel import drawing_intake
        monkeypatch.setattr(drawing_intake,'analyze_drawing',fail)
        monkeypatch.setattr(understanding,'understand',fail)
        from bim_automodel import llm
        monkeypatch.setattr(llm,'enrich',fail);monkeypatch.setattr(furniture,'review_furniture',fail)
    if stage=='preview':monkeypatch.setattr(preview,'render_plan',fail)
    run,cases=result([ROOT/'data/course_dev/course_01_lines/case.yaml'],tmp_path,mode='fusion',allow_cloud=stage=='cloud')
    folder,model,v=verified_model(run,cases[0]);assert v['mesh_count']==13
    assert cases[0]['fallback_events'] and (folder/'plan.png').exists()


def test_single_bad_component_does_not_discard_good_ifc(tmp_path):
    from bim_automodel.ifc_export import export_ifc
    from bim_automodel.ingestion import import_case
    from bim_automodel.recognition import recognize,bind_topology
    from bim_automodel.validation import create_ids,validate_ifc
    components=recognize(import_case(ROOT/'data/course_dev/course_01_lines/case.yaml',tmp_path/'input'),'test')
    topology=bind_topology(components)
    bad=deepcopy(next(c for c in components if c['category']=='column'))
    bad['component_id']='broken';bad['height_mm']='bad';components.append(bad)
    errors=[];count=export_ifc(components,tmp_path/'model.ifc','test',topology=topology,tolerant=True,export_errors=errors)
    create_ids(tmp_path/'minimum.ids');validation=validate_ifc(tmp_path/'model.ifc',tmp_path,tmp_path/'minimum.ids')
    assert count==13 and validation['passed'] and errors[0]['object_id']=='broken' and not bad.get('ifc_guid')


def test_paperspace_array_and_curves_retain_actual_transforms(tmp_path):
    from bim_automodel.cad import parse_dxf
    doc=ezdxf.new();doc.units=4
    block=doc.blocks.new('Curve');block.add_ellipse((0,0),major_axis=(300,0),ratio=.5)
    layout=doc.layouts.get('Layout1')
    layout.add_blockref('Curve',(5000,6000),dxfattribs={'row_count':2,'row_spacing':1000})
    source=tmp_path/'paperspace.dxf';doc.saveas(source)
    parsed=parse_dxf(source,recover_errors=True)
    curves=[e for e in parsed['entities'] if e['type']=='ELLIPSE']
    assert len(curves)==2 and all(len(e['curve_points_mm'])>10 for e in curves)
    centers=[np.mean(e['curve_points_mm'],axis=0) for e in curves]
    assert abs(abs(centers[0][1]-centers[1][1])-1000)<1
    run,cases=result([source],tmp_path);verified_model(run,cases[0])


def test_empty_or_corrupt_file_is_not_faked_as_success_and_batch_continues(tmp_path):
    invalid=tmp_path/'broken.dwg';invalid.write_bytes(b'not a DWG')
    empty=tmp_path/'empty.dxf';ezdxf.new().saveas(empty)
    valid=drawing(tmp_path)
    run,cases=result([invalid,empty,valid],tmp_path)
    assert [c['status'] for c in cases]==['failed','failed','completed']
    assert cases[1]['error_code']=='NO_USABLE_GEOMETRY'
    assert cases[0]['ifc_count']==cases[1]['ifc_count']==0
    verified_model(run,cases[2])


def test_cloud_deadline_prevents_any_request_after_expiry(monkeypatch):
    import time
    from bim_automodel import llm
    monkeypatch.setenv('LLM_API_KEY','test-key')
    monkeypatch.setenv('LLM_MODEL','test-model')
    monkeypatch.setattr(llm.requests,'post',lambda *a,**k:pytest.fail('deadline should prevent request'))
    assert llm.request_json('prompt',{},None,{'_deadline':time.monotonic()-1},lambda p:None,'test')==[]

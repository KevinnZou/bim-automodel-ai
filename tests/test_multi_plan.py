"""Multi-plan imports must keep source scopes through IFC and UI selection."""
import json

import ezdxf
import ifcopenshell
import pytest
from shapely.geometry import Polygon
from streamlit.testing.v1 import AppTest

from bim_automodel.architectural import build_architectural_demo, plan_regions
from bim_automodel.cad import parse_dxf
from bim_automodel.pipeline import ROOT, run_batch


@pytest.fixture
def multi_plan_file(tmp_path):
    doc=ezdxf.new();doc.units=4
    m=doc.modelspace()
    for name in ('WALL','FURNITURE','TEXT','BORDER'):doc.layers.new(name)
    table=doc.blocks.new('DINING_TABLE')
    table.add_lwpolyline([(0,0),(1200,0),(1200,800),(0,800)],close=True)
    for x,y in [(0,0),(50000,0),(0,-50000),(50000,-50000)]:
        m.add_text('首层平面图',dxfattribs={'insert':(x+4000,y-3000),'layer':'TEXT'})
        for pts in [[(0,0),(10000,0),(10000,200),(0,200)],[(0,7800),(10000,7800),(10000,8000),(0,8000)],
                    [(0,200),(200,200),(200,7800),(0,7800)],[(9800,200),(10000,200),(10000,7800),(9800,7800)]]:
            m.add_lwpolyline([(x+a,y+b) for a,b in pts],close=True,dxfattribs={'layer':'WALL'})
        m.add_blockref('DINING_TABLE',(x+2000,y+2000),dxfattribs={'layer':'FURNITURE'})
    path=tmp_path/'several_plans.dxf';doc.saveas(path)
    return path


@pytest.mark.parametrize('shared_frame',[False,True])
def test_plain_titles_split_repeated_floors_with_or_without_shared_border(multi_plan_file,shared_frame):
    if shared_frame:
        doc=ezdxf.readfile(multi_plan_file)
        doc.modelspace().add_lwpolyline([(-10000,-60000),(70000,-60000),(70000,20000),(-10000,20000)],close=True,dxfattribs={'layer':'BORDER'})
        doc.saveas(multi_plan_file)
    drawing=parse_dxf(multi_plan_file)
    regions=plan_regions(drawing)
    assert len(regions)==4 and len({r['region_id'] for r in regions})==4
    components,meta=build_architectural_demo(drawing,'multi',{'split_independent_plans':True})
    assert meta['all_independent_plans'] and len(meta['storeys'])==4
    assert len(components)==4 and len({c['storey_id'] for c in components})==4
    assert all(c['length_mm']==10000 and c['width_mm']==8000 for c in components)
    assert len({c['component_id'] for c in components})==4
    single,other=build_architectural_demo(drawing,'multi',{'split_independent_plans':True,'region_id':regions[2]['region_id']})
    assert len(single)==1 and other['selected_region']['region_id']==regions[2]['region_id']
    assert not other.get('all_independent_plans')


@pytest.fixture
def split_run(multi_plan_file,tmp_path):
    run=run_batch([multi_plan_file],tmp_path/'runs',classroom=True,allow_cloud=False)
    case=json.loads((run/'manifest.json').read_text())['cases'][0]
    return run,case,run/'cases'/case['case_id']


def test_classroom_exports_each_scope_with_own_furniture_and_valid_geometry(split_run):
    run,case,folder=split_run
    assert case['status']=='completed' and case['validation_passed'] and not case['fallback_events']
    assert len(case['split_plans'])==4
    predictions=json.loads((folder/'predictions.json').read_text())
    all_guids={c['ifc_guid'] for c in predictions if c.get('ifc_guid')}
    combined=ifcopenshell.open(str(folder/'model.ifc'))
    assert all(combined.by_guid(g) for g in all_guids) # Per-plan exports must not mutate main GUIDs.
    for record in case['split_plans']:
        assert record['validation_passed'] and not record['export_errors']
        assert record['furniture_count']==1 and record['space_count']==1
        model=ifcopenshell.open(str(folder/record['ifc_file']))
        assert len(model.by_type('IfcBuildingStorey'))==1
        assert len(model.by_type('IfcFurniture'))==1 and len(model.by_type('IfcSpace'))==1
        assert (folder/record['preview_file']).is_file()
        meshes=json.loads((folder/record['ifc_file']).with_name('meshes.json').read_text())
        vertices=[p for mesh in meshes for p in mesh['vertices_m']]
        assert max(p[0] for p in vertices)-min(p[0] for p in vertices)<=10.01
        assert max(p[1] for p in vertices)-min(p[1] for p in vertices)<=8.01
        source=next(r for r in case['architectural_demo']['available_regions'] if r['region_id']==record['region_id'])
        boundary=Polygon(source['boundary_mm'])
        assert all(boundary.buffer(1).covers(Polygon(c['footprint_mm'])) for c in predictions if c['storey_id']==record['storey_id'])


def test_result_ui_selects_individual_plan_and_download(split_run):
    run,case,folder=split_run
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(run);ui.run()
    assert not ui.exception
    chooser=next(s for s in ui.selectbox if s.label=='查看独立图幅')
    assert len(chooser.options)==4
    chooser.select(case['split_plans'][3]['region_id']).run()
    assert not ui.exception
    downloads=ui.get('download_button')
    assert any(b.label=='下载当前图幅 IFC' for b in downloads)
    assert any(b.label=='下载全部独立模型 ZIP' for b in downloads)


def test_one_plan_export_failure_retains_other_plans(split_run,tmp_path,monkeypatch):
    import bim_automodel.ifc_export as exporter
    from bim_automodel.plan_exports import export_plan_models
    run,case,folder=split_run
    original=exporter.export_ifc
    def fail_second(components,path,*args,**kwargs):
        if path.parent.name=='plan_02':raise RuntimeError('injected plan failure')
        return original(components,path,*args,**kwargs)
    monkeypatch.setattr(exporter,'export_ifc',fail_second)
    records=export_plan_models(json.loads((folder/'predictions.json').read_text()),json.loads((folder/'interior.json').read_text()),
        json.loads((folder/'furniture.json').read_text()),case['architectural_demo'],json.loads((folder/'entities.json').read_text()),
        tmp_path/'isolated','multi',run/'minimum.ids')
    assert len(records)==4 and sum(r['validation_passed'] for r in records)==3
    assert records[1]['export_errors'][0]['error_type']=='RuntimeError'
    assert (tmp_path/'isolated/split_plans.json').is_file()


def test_line_pair_budget_applies_per_plan_instead_of_whole_multi_plan_sheet():
    entities=[]
    for index,shift in enumerate((0,1000000)):
        entities.append(dict(uid=f't{index}',entity_id=f't{index}',type='TEXT',text='首层平面图',layer='TEXT',points_mm=[[shift+100000,-3000,0]]))
        for n in range(150):
            for edge in range(2):
                uid=f'{index}-{n}-{edge}'
                x=shift+n*2000;y=edge*200
                entities.append(dict(uid=uid,entity_id=uid,type='LINE',layer='WALL',points_mm=[[x,y,0],[x+1000,y,0]]))
    components,meta=build_architectural_demo(dict(source_file='paired.dxf',entities=entities),'pairs',{'split_independent_plans':True})
    assert meta['all_independent_plans'] and len(components)==300
    assert all(Polygon(c['footprint_mm']).area==200000 for c in components)


def test_independent_native_plans_keep_their_own_wall_spans_and_roofs(multi_plan_file):
    from bim_automodel.recognition import rectangle
    from bim_automodel.extended_building import detect_extended_components
    drawing=parse_dxf(multi_plan_file)
    for e in drawing['entities']:
        if e['layer']!='WALL':continue
        e.update(custom_class='TCH_WALL',custom_layout='fixture',adapter_version='fixture',field_offsets={},
                 native_component={**rectangle(e['points_mm']),'category':'wall','height_mm':4200.,'z_mm':0.})
    components,meta=build_architectural_demo(drawing,'native',{'split_independent_plans':True})
    assert meta['all_independent_plans'] and len(meta['storeys'])==4
    result=detect_extended_components(components,drawing,dict(excluded_regions=[]),meta,'native')
    roofs=[c for c in result['components'] if c['category']=='roof']
    assert len(roofs)==4 and len({c['storey_id'] for c in roofs})==4
    assert all(c['z_mm']+c['height_mm']==4200 for c in roofs)


def test_tall_plan_preview_clips_neighbor_in_unused_image_width(tmp_path):
    from PIL import Image
    from bim_automodel.preview import render_plan
    drawing=dict(source_file='plans.dxf',dataset_kind='test',entities=[
        dict(type='LINE',points_mm=[[x,0,0],[x,1000,0]]) for x in (10,1000)])
    render_plan(drawing,[],tmp_path/'preview.png',bounds_mm=[0,0,100,1000])
    with Image.open(tmp_path/'preview.png') as im:
        assert im.getpixel((58,510))==(183,196,205)
        assert im.getpixel((870,510))==(255,255,255)


def test_repeated_floor_annotations_stay_in_their_own_plan_without_height_accumulation(multi_plan_file):
    from bim_automodel.vertical_annotations import apply_vertical_annotations
    doc=ezdxf.readfile(multi_plan_file)
    for x,y,height in [(0,0,3200),(50000,0,3700),(0,-50000,4100),(50000,-50000,4500)]:
        doc.modelspace().add_text(f'首层层高 {height}mm',dxfattribs={'insert':(x+3000,y+3000),'layer':'TEXT'})
    doc.saveas(multi_plan_file);drawing=parse_dxf(multi_plan_file)
    components,meta=build_architectural_demo(drawing,'annotations',{'split_independent_plans':True})
    report=apply_vertical_annotations(components,drawing,meta)
    assert not report['conflicts'] and len(report['accepted'])==4
    assert [s['elevation_mm'] for s in meta['storeys']]==[0,0,0,0]
    assert [s['height_mm'] for s in meta['storeys']]==[3200,3700,4100,4500]
    assert [c['height_mm'] for c in components]==[3200,3700,4100,4500]

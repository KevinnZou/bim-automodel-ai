"""Building headings and actual registration must precede grouping floors."""
import json
import ezdxf
import ifcopenshell
import pytest
from shapely.geometry import Polygon
from streamlit.testing.v1 import AppTest
from bim_automodel.architectural import build_architectural_demo
from bim_automodel.cad import parse_dxf
from bim_automodel.pipeline import run_batch,ROOT
from bim_automodel.vertical_annotations import apply_vertical_annotations


@pytest.fixture
def grouped_file(tmp_path):
    d=ezdxf.new();d.units=4
    for name in ('WALL','COLUMN','FURNITURE','TEXT'):d.layers.new(name)
    m=d.modelspace();table=d.blocks.new('DINING_TABLE')
    table.add_lwpolyline([(0,0),(1000,0),(1000,600),(0,600)],close=True)
    for y,name in [(0,'测试甲别墅'),(-50000,'测试乙别墅')]:
        m.add_text(name,dxfattribs={'insert':(-10000,y+3000),'layer':'TEXT'})
        for x in (0,50000):
            m.add_text('首层平面图',dxfattribs={'insert':(x+4000,y-3000),'layer':'TEXT'})
            for points in [[(0,0),(10000,0),(10000,200),(0,200)],[(0,7800),(10000,7800),(10000,8000),(0,8000)],
                           [(0,200),(200,200),(200,7800),(0,7800)],[(9800,200),(10000,200),(10000,7800),(9800,7800)]]:
                m.add_lwpolyline([(x+a,y+b) for a,b in points],close=True,dxfattribs={'layer':'WALL'})
            for cx,cy in [(400,400),(9400,400),(400,7400),(6400,5400)]:
                m.add_lwpolyline([(x+cx+a,y+cy+b) for a,b in [(0,0),(300,0),(300,300),(0,300)]],close=True,dxfattribs={'layer':'COLUMN'})
            m.add_blockref('DINING_TABLE',(x+2000,y+2000),dxfattribs={'layer':'FURNITURE'})
    p=tmp_path/'renamed_buildings.dxf';d.saveas(p);return p


def test_building_rows_have_separate_datums_and_registered_floors(grouped_file):
    drawing=parse_dxf(grouped_file)
    cs,md=build_architectural_demo(drawing,'groups',{'split_independent_plans':True})
    assert md['independent_buildings'] and len(md['buildings'])==2
    assert all(len(b['model_storey_ids'])==2 and b['floor_order_inferred'] for b in md['buildings'])
    report=apply_vertical_annotations(cs,drawing,md)
    assert not report['conflicts']
    assert [l['elevation_mm'] for l in md['storeys']]==[0,3000,0,3000]
    for b in md['buildings']:
        lo,hi=b['model_storey_ids']
        lower=[c for c in cs if c['storey_id']==lo and c['category']=='column']
        upper=[c for c in cs if c['storey_id']==hi and c['category']=='column']
        assert sorted(Polygon(c['footprint_mm']).wkt for c in lower)==sorted(Polygon(c['footprint_mm']).wkt for c in upper)
        assert all(c['z_mm']==3000 and c['source_z_mm']==0 for c in upper)
        assert all(c['modeling_assumptions'] for c in upper)
    from bim_automodel.evaluation import measured_value
    assert all(measured_value(c,'z_mm') is None for c in cs) # Placement assumptions must not become measured dimensions.


def test_heading_without_geometric_support_does_not_stack_plans(grouped_file):
    drawing=parse_dxf(grouped_file)
    drawing['entities']=[e for e in drawing['entities'] if not (e['layer']=='COLUMN' and e.get('points_mm') and e['points_mm'][0][0]>50000)]
    cs,md=build_architectural_demo(drawing,'unmatched',{'split_independent_plans':True})
    assert not md.get('independent_buildings')
    assert len(md['storeys'])==4 and all(s['elevation_mm']==0 for s in md['storeys'])


def test_local_height_notes_rebase_only_their_own_building(grouped_file):
    doc=ezdxf.readfile(grouped_file)
    for x,y,h in [(3000,3000,3600),(53000,3000,3900),(3000,-47000,4500),(53000,-47000,4800)]:
        doc.modelspace().add_text(f'层高 {h}mm',dxfattribs={'insert':(x,y),'layer':'TEXT'})
    doc.saveas(grouped_file);d=parse_dxf(grouped_file)
    cs,md=build_architectural_demo(d,'notes',{'split_independent_plans':True})
    report=apply_vertical_annotations(cs,d,md)
    assert not report['conflicts']
    assert [l['height_mm'] for l in md['storeys']]==[3600,3900,4500,4800]
    assert [l['elevation_mm'] for l in md['storeys']]==[0,3600,0,4500]
    for b,base in zip(md['buildings'],[3600,4500]):
        upper=[c for c in cs if c['storey_id']==b['model_storey_ids'][1]]
        assert all(c['z_mm']==base for c in upper)
        assert all(next(a for a in c['modeling_assumptions'] if a['parameter']=='grouped_floor_placement')['value']['elevation_mm']==base for c in upper)


@pytest.fixture
def grouped_run(grouped_file,tmp_path):
    run=run_batch([grouped_file],tmp_path/'runs',classroom=True)
    c=json.loads((run/'manifest.json').read_text())['cases'][0]
    return run,c,run/'cases'/c['case_id']


def test_exports_have_one_building_two_storeys_each_and_furniture_on_both(grouped_run):
    run,c,folder=grouped_run
    assert c['status']=='completed' and c['validation_passed'] and not c['fallback_events']
    assert len(c['split_plans'])==2
    main=ifcopenshell.open(str(folder/'model.ifc'))
    assert len(main.by_type('IfcBuilding'))==2 and len(main.by_type('IfcBuildingStorey'))==4
    for r in c['split_plans']:
        assert r['validation_passed'] and not r['export_errors']
        model=ifcopenshell.open(str(folder/r['ifc_file']))
        assert len(model.by_type('IfcBuilding'))==1
        assert sorted(s.Elevation for s in model.by_type('IfcBuildingStorey'))==[0,3]
        assert len(model.by_type('IfcFurniture'))==2 and len(model.by_type('IfcSpace'))==2
        meshes=json.loads((folder/r['ifc_file']).with_name('meshes.json').read_text())
        vertices=[v for m in meshes for v in m['vertices_m']]
        assert max(v[0] for v in vertices)-min(v[0] for v in vertices)<=10.01
        assert max(v[2] for v in vertices)>5.9
        assert len([m for m in meshes if m['category']=='roof'])<=1


def test_building_selector_defaults_to_whole_building_and_can_cut_upper_floor(grouped_run):
    run,c,folder=grouped_run
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(run);ui.run()
    assert not ui.exception
    choose=next(s for s in ui.selectbox if s.label=='查看建筑')
    assert len(choose.options)==2
    assert next(r for r in ui.radio if r.label=='查看方式').value=='完整模型'
    choose.select('building_2').run()
    next(r for r in ui.radio if r.label=='查看方式').set_value('内部剖切').run()
    floor=next(s for s in ui.selectbox if s.label=='当前楼层')
    floor.select(c['architectural_demo']['buildings'][1]['model_storey_ids'][1]).run()
    assert not ui.exception
    assert any(b.label=='下载当前建筑 IFC' for b in ui.get('download_button'))


def test_native_group_roofs_cap_only_top_floor_of_each_building(grouped_file):
    from bim_automodel.recognition import rectangle
    from bim_automodel.interior import detect_interiors
    from bim_automodel.extended_building import detect_extended_components
    d=parse_dxf(grouped_file)
    for e in d['entities']:
        if e['layer'] not in ('WALL','COLUMN'):continue
        category=e['layer'].lower()
        e.update(custom_class='TCH_'+e['layer'],custom_layout='fixture',adapter_version='fixture',field_offsets={},
                 native_component={**rectangle(e['points_mm']),'category':category,'height_mm':3000.,'z_mm':0.})
    cs,md=build_architectural_demo(d,'native_groups',{'split_independent_plans':True})
    apply_vertical_annotations(cs,d,md)
    interior=detect_interiors(cs,d,md)
    extension=detect_extended_components(cs,d,interior,md,'native_groups')
    roofs=[c for c in extension['components'] if c['category']=='roof']
    assert len(roofs)==2
    assert {c['storey_id'] for c in roofs}=={b['model_storey_ids'][-1] for b in md['buildings']}
    assert all(c['z_mm']+c['height_mm']==6000 for c in roofs)

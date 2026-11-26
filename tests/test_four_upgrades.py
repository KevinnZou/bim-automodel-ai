"""Annotation provenance, physical relationships and unfamiliar input regressions."""
from copy import deepcopy
import json,math,struct
from pathlib import Path
import ezdxf
import ifcopenshell
import pytest
import yaml
from shapely.geometry import box
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.cad import parse_dxf
from bim_automodel.vertical_annotations import apply_vertical_annotations,collect_annotations
from bim_automodel.extended_building import make_component,detect_extended_components
from bim_automodel.furniture import detect_furniture
from bim_automodel.furniture_refinement import apply_reading_layout,apply_shelf_arrays
from bim_automodel.tianzheng_extra import recover_extra_objects
from bim_automodel.building_connections import check_building_connections
from bim_automodel.interior import polygon_of


def text(value,handle='T',**kwargs):
    return dict(uid=handle,entity_id=handle,type='TEXT',text=value,source_file='notes.dxf',points_mm=[[0,0,0]],layer='TEXT',**kwargs)


def wall(sid='L1',height=3000,base=0,native=False):
    c=dict(component_id=sid+':wall',storey_id=sid,storey_elevation_mm=base,source_file='plan.dxf',source_entity_ids=['wall'],category='wall',label='W1',
        geometry_status='resolved',x_mm=0.,y_mm=0.,z_mm=base,length_mm=6000.,width_mm=200.,height_mm=float(height),rotation_deg=0.,
        footprint_mm=[[0,0],[6000,0],[6000,200],[0,200]],warnings=['STOREY_ELEVATION_ASSUMED'],modeling_assumptions=[],
        dimension_evidence=[dict(field='height_mm',value=float(height),source_type='CUSTOM_OBJECT' if native else 'DEMO_PARAMETER',entity_ids=['wall'] if native else []),dict(field='z_mm',value=base,source_type='DEMO_PARAMETER',entity_ids=[])])
    if native:c['source_z_mm']=0.
    return c


def test_explicit_annotations_replace_defaults_and_preserve_native_dimensions():
    notes=['一层标高 +0.300m 层高 4.2m','二层标高 +4.500m 层高 3.6m','三层标高 +8.100m']
    drawing=dict(source_file='notes.dxf',entities=[text(t,str(i)) for i,t in enumerate(notes)])
    cs=[wall('首层平面图',native=True),wall('二层平面图',base=3000),wall('三层平面图',base=6000)]
    metadata=dict(storeys=[dict(label=c['storey_id'],elevation_mm=c['storey_elevation_mm'],alignment={'translation_mm':[0,0]}) for c in cs])
    r=apply_vertical_annotations(cs,drawing,metadata)
    assert [c['z_mm'] for c in cs]==[300,4500,8100]
    assert cs[0]['height_mm']==3000 # Source custom geometry wins over a general note.
    assert cs[1]['height_mm']==3600
    assert [l['height_mm'] for l in metadata['storeys'][:2]]==[4200,3600]
    assert all(l['elevation_verified'] for l in metadata['storeys'])
    assert any(e['source_type']=='ANNOTATION' and e['entity_ids']==['1'] for e in cs[1]['dimension_evidence'] if e['field']=='height_mm')
    assert not r['conflicts'] and 'STOREY_ELEVATION_ASSUMED' not in cs[0]['warnings']


def test_conflicting_or_unitless_decimal_heights_do_not_replace_defaults():
    cs=[wall()];drawing=dict(source_file='notes.dxf',entities=[text('各层层高 3600mm','a'),text('各层层高 4200mm','b'),text('楼面标高 4.500','c'),text('室外标高 -0.015m','d')])
    r=apply_vertical_annotations(cs,drawing,{})
    assert cs[0]['height_mm']==3000 and cs[0]['z_mm']==0
    assert r['conflicts'] and r['rejected'] and not r['applied']


def test_one_component_beam_section_does_not_set_all_inferred_beams():
    r=collect_annotations(dict(source_file='notes.dxf',entities=[text('KL1 梁截面 250×600mm')]))
    assert not r['accepted'] and r['rejected'][0]['reason']=='COMPONENT_SPECIFIC_SECTION_NOT_A_GLOBAL_DEFAULT'


def test_dimension_override_quantity_reads_real_measurement_not_arbitrary_number(tmp_path):
    doc=ezdxf.new();doc.units=4
    dim=doc.modelspace().add_linear_dim(base=(5000,0),p1=(0,0),p2=(3600,0),angle=0,text='层高 <>')
    dim.render();path=tmp_path/'dimension.dxf';doc.saveas(path)
    d=parse_dxf(path,recover_errors=True);c=wall();r=apply_vertical_annotations([c],d,{})
    assert c['height_mm']==3600 and r['applied']
    e=next(e for e in d['entities'] if e['type']=='DIMENSION')
    assert e['measurement_mm']==3600 and e['points_mm']


def test_section_sheet_is_annotation_only_and_supplies_plan_height(tmp_path):
    doc=ezdxf.new();doc.units=4
    doc.modelspace().add_lwpolyline([(0,0),(6000,0),(6000,200),(0,200)],close=True,dxfattribs={'layer':'WALL'})
    doc.saveas(tmp_path/'plan.dxf')
    section=ezdxf.new();section.units=4
    section.modelspace().add_lwpolyline([(0,0),(9999,0),(9999,200),(0,200)],close=True,dxfattribs={'layer':'WALL'})
    section.modelspace().add_text('一层层高 4200mm',dxfattribs={'insert':(0,-1000)})
    section.saveas(tmp_path/'section.dxf')
    (tmp_path/'case.yaml').write_text(yaml.safe_dump(dict(sheets=[dict(file='plan.dxf'),dict(file='section.dxf',role='section')])))
    run=run_batch([tmp_path/'case.yaml'],output_root=tmp_path/'out',classroom=True)
    c=json.loads((run/'manifest.json').read_text())['cases'][0];folder=run/'cases'/c['case_id'];pred=json.loads((folder/'predictions.json').read_text())
    assert c['validation_passed'] and c['ifc_count']==1 and pred[0]['height_mm']==4200
    assert pred[0]['length_mm']==6000 and c['annotation_summary']['applied_field_count']==1


def test_native_elevations_recovered_but_undeclared_units_not_promoted_to_floor_truth():
    payload=json.loads((ROOT/'tests/fixtures/native-elevation-source.json').read_text())
    rows,_=recover_extra_objects(payload,'source.dwg',1.,set())
    assert len(rows)==16
    first=next(e for e in rows if e['entity_id']=='264')
    assert first['points_mm'][0]==pytest.approx([2063498.5,1438545,0])
    assert any(e['native_elevation']['display_text']=='4.350' for e in rows)
    r=collect_annotations(dict(source_file='source.dwg',entities=rows))
    assert not r['accepted'] and len(r['rejected'])==16


@pytest.fixture(scope='module')
def varied_inputs(tmp_path_factory):
    return run_batch(sorted((ROOT/'data/adaptation_dev').glob('*.dxf')),output_root=tmp_path_factory.mktemp('adaptation'),classroom=True,mode='expanded_rules')


@pytest.mark.parametrize('name',['plural_layers','rotated_31deg','mirrored','centimetres','metres','inches','large_coordinates','neutral_layers','unitless'])
def test_unfamiliar_input_variants_complete_and_preserve_expected_geometry(varied_inputs,name):
    manifest=json.loads((varied_inputs/'manifest.json').read_text());case=next(c for c in manifest['cases'] if c['case_id']==name);folder=varied_inputs/'cases'/name
    assert case['status']=='completed' and case['validation_passed'] and not case['export_errors']
    v=json.loads((folder/'validation.json').read_text());assert not v['schema_issue_count'] and not v['geometry_error_count'] and v['total_mesh_count']>0
    if name=='neutral_layers':assert case['reference_only'] and v['reference_mesh_count']>0
    else:
        assert case['ifc_count']==13 and len(case['categories'])==6
        rows=json.loads((folder/'predictions.json').read_text());assert next(c for c in rows if c['label']=='D1')['height_mm']==2100
        wall_row=next(c for c in rows if c['label']=='W1');assert polygon_of(wall_row).area==pytest.approx(6000*200,rel=1e-6)


def test_unaligned_multi_plan_manifest_preserves_independent_storeys(tmp_path):
    for i in [1,2]:
        doc=ezdxf.new();doc.units=4
        doc.modelspace().add_lwpolyline([(0,0),(6000,0),(6000,200),(0,200)],close=True,dxfattribs={'layer':'WALL'})
        doc.saveas(tmp_path/f'plan{i}.dxf')
    (tmp_path/'case.yaml').write_text(yaml.safe_dump(dict(sheets=[dict(file='plan1.dxf'),dict(file='plan2.dxf')]),allow_unicode=True))
    run=run_batch([tmp_path/'case.yaml'],output_root=tmp_path/'out',classroom=True);case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['validation_passed'] and case['ifc_count']==2
    model=ifcopenshell.open(str(run/'cases'/case['case_id']/'model.ifc'))
    assert len(model.by_type('IfcBuildingStorey'))==2 and any('MULTIPLAN_UNALIGNED' in w for w in case['warnings'])


def test_one_nonfinite_entity_does_not_prevent_readable_source_export(tmp_path):
    doc=ezdxf.new();doc.units=4;doc.modelspace().add_line((math.nan,0),(10,20));doc.modelspace().add_line((1000,1000),(8000,1000));path=tmp_path/'partial.dxf';doc.saveas(path)
    run=run_batch([path],output_root=tmp_path/'out',classroom=True);case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['validation_passed'] and case['reference_only']


def test_inferred_beam_crossing_stair_is_omitted_but_source_beam_is_not_modified():
    level=dict(label='L0',elevation_mm=0.,height_mm=3000,alignment={'translation_mm':[0,0]});entities=[];cs=[]
    def entity(p,h,layer):return dict(uid=h,entity_id=h,type='LWPOLYLINE',closed=True,layer=layer,source_file='source.dxf',block_path=[],points_mm=[[x,y,0] for x,y in p.exterior.coords[:-1]])
    for i,x in enumerate([0,5000,10000]):
        p=box(x-150,-150,x+150,150);e=entity(p,str(i),'COLUMN');entities.append(e);c=make_component(p,'wall',level,[e],'case','source_column',0,3000);c['category']='column';cs.append(c)
    entities.append(entity(box(1000,-1500,5500,1500),'stair','STAIR'))
    out=detect_extended_components(cs,dict(entities=entities),dict(excluded_regions=[]),dict(profile='source_architectural',storeys=[level]),'case',dict(infer_floor_plates=False))
    assert len([c for c in out['components'] if c['category']=='beam'])==0
    assert sum(r['reason']=='INFERRED_BEAM_IN_STAIR_OPENING' for r in out['rejected'])==2
    stair=next(c for c in out['components'] if c['category']=='stair')
    beam=make_component(box(0,-125,5000,125),'beam',level,[entities[0]],'case','source_beam',2500,500);before=deepcopy(beam['footprint_mm'])
    report=check_building_connections([stair,beam]);assert len(report['source_beam_conflicts'])==1 and beam['footprint_mm']==before
    assert report['stairs'][0]['top_matches_storey']


def compound_fixture(path,with_desk=True):
    doc=ezdxf.new();doc.units=4;b=doc.blocks.new('ANONYMOUS')
    if with_desk:
        b.add_lwpolyline([(0,0),(1600,0),(1600,750),(0,750)],close=True)
        b.add_lwpolyline([(400,400),(1000,400),(1000,600),(400,600)],close=True)
        b.add_lwpolyline([(450,150),(950,150),(950,230),(450,230)],close=True)
    b.add_lwpolyline([(500,850),(500,1350),(550,1400),(1050,1400),(1100,1350),(1100,850),(1060,850),(1060,1330),(1020,1360),(580,1360),(540,1330),(540,850)],close=True)
    b.add_line((550,1380),(1050,1380))
    doc.modelspace().add_blockref('ANONYMOUS',(2000,3000),dxfattribs={'layer':'FURNITURE'})
    doc.saveas(path);return parse_dxf(path,recover_errors=True)


def test_compound_desk_and_chair_are_separate_source_positioned_items(tmp_path):
    drawing=compound_fixture(tmp_path/'compound.dxf');f=detect_furniture(drawing,[],dict(spaces=[]))
    assert f['summary']['types']=={'table':1,'chair':1} and len(f['items'])==2
    desk=next(i for i in f['items'] if i['furniture_kind']=='table');seat=next(i for i in f['items'] if i['furniture_kind']=='chair')
    assert polygon_of(desk).area==pytest.approx(1600*750) and polygon_of(desk).centroid.x==pytest.approx(2800)
    assert polygon_of(seat).bounds==pytest.approx((2500,3850,3100,4400))
    assert all(i['type_basis']=='compound_layout_inference_requires_review' and not i['height_verified'] for i in f['items'])
    alone=detect_furniture(compound_fixture(tmp_path/'alone.dxf',False),[],dict(spaces=[]))
    assert all(i['furniture_kind']=='unknown' for i in alone['items'])


def test_shelf_arrays_need_library_room_both_axes_and_no_nearby_seat():
    def item(x,y,n):
        p=box(x,y,x+900,y+420)
        return dict(component_id=str(n),furniture_kind='unknown',storey_id='L0',space_id='room',space_name='综合阅览室',length_mm=900,width_mm=420,
            footprint_mm=list(p.exterior.coords)[:-1],footprint_holes_mm=[],source_entity_ids=[str(n)],warnings=['FURNITURE_TYPE_UNCERTAIN'],template_frame=dict(x_mm=x,y_mm=y,length_mm=900,width_mm=420,rotation_deg=0))
    items=[item(x,y,i) for i,(x,y) in enumerate([(0,0),(900,0),(0,420),(900,420)])]
    f=dict(items=deepcopy(items));apply_shelf_arrays(f);assert all(i['furniture_kind']=='cabinet' for i in f['items'])
    isolated=dict(items=[deepcopy(items[0])]);apply_shelf_arrays(isolated);assert isolated['items'][0]['furniture_kind']=='unknown'
    wrong=dict(items=deepcopy(items))
    for i in wrong['items']:i['space_name']='全科诊室'
    apply_shelf_arrays(wrong);assert all(i['furniture_kind']=='unknown' for i in wrong['items'])
    desk=dict(items=deepcopy(items));seat=item(-100,700,99);seat.update(length_mm=450,width_mm=450,furniture_kind='chair',footprint_mm=list(box(-100,700,350,1150).exterior.coords)[:-1]);desk['items'].append(seat)
    apply_shelf_arrays(desk);assert any(i['furniture_kind']=='unknown' for i in desk['items'][:4])


def test_unknown_declared_unit_code_uses_explicit_mm_assumption(tmp_path):
    doc=ezdxf.new();doc.header['$INSUNITS']=9999;doc.modelspace().add_line((0,0),(6000,0));path=tmp_path/'units.dxf';doc.saveas(path)
    d=parse_dxf(path,recover_errors=True)
    assert d['unit_scale_to_mm']==1 and d['unit_assumptions'][0]['original_unit_code']==9999
    assert d['unit_assumptions'][0]['reason']=='unrecognized_declaration'


def test_proxy_display_geometry_is_read_and_traceable_without_proprietary_parameters(tmp_path):
    from ezdxf.entities import factory
    from ezdxf.lldxf.tags import Tags
    from ezdxf.lldxf.types import DXFTag,DXFBinaryTag
    points=[(0.,0.,0.),(6000.,0.,0.),(6000.,200.,0.),(0.,200.,0.)]
    data=struct.pack('<L',4)+b''.join(struct.pack('<3d',*p) for p in points)
    graphic=b'\0'*8+struct.pack('<2L',len(data)+8,7)+data
    doc=ezdxf.new('R2013');doc.units=4
    proxy=factory.new('ACAD_PROXY_ENTITY',dxfattribs={'layer':'WALL'},doc=doc)
    proxy.acdb_proxy_entity=Tags([DXFTag(100,'AcDbProxyEntity'),DXFTag(90,498),DXFTag(91,500),DXFTag(92,len(graphic)),DXFBinaryTag(310,graphic)])
    doc.modelspace().add_entity(proxy);path=tmp_path/'proxy.dxf';doc.saveas(path)
    parsed=parse_dxf(path,recover_errors=True)
    rows=[e for e in parsed['entities'] if e.get('geometry_source_type')=='CAD_PROXY_GRAPHICS']
    assert len(rows)==1 and rows[0]['closed'] and rows[0]['requires_review']
    assert rows[0]['proxy_source_handle']==proxy.dxf.handle
    assert any('PROXY_GRAPHICS_RECOVERED' in w for w in parsed['warnings'])
    run=run_batch([path],output_root=tmp_path/'out',classroom=True)
    case=json.loads((run/'manifest.json').read_text())['cases'][0]
    assert case['validation_passed'] and case['categories']=={'wall':1}


def test_annotated_beam_slab_sections_and_soffit_placement_keep_z_as_assumption():
    slab=wall();slab.update(category='slab',height_mm=150.)
    beam=wall();beam.update(category='beam',component_id='beam',height_mm=500.)
    drawing=dict(source_file='notes.dxf',entities=[text('各层层高 4200mm 板厚 120mm 默认梁 250×600mm')])
    apply_vertical_annotations([slab,beam],drawing,{})
    assert (slab['height_mm'],slab['z_mm'])==(120,-120)
    assert (beam['height_mm'],beam['z_mm'])==(600,3600)
    assert next(e for e in beam['dimension_evidence'] if e['field']=='z_mm')['source_type']=='DEMO_PARAMETER'


def test_annotation_storey_rise_drives_actual_stair_treads_and_arrival_slab(tmp_path):
    doc=ezdxf.new();doc.units=4;m=doc.modelspace()
    m.add_lwpolyline([(0,0),(6500,0),(6500,200),(0,200)],close=True,dxfattribs={'layer':'WALL'})
    m.add_lwpolyline([(300,300),(6300,300),(6300,3500),(300,3500)],close=True,dxfattribs={'layer':'STAIR'})
    m.add_text('一层标高 0.000m 层高 4.2m 踏步数 28')
    path=tmp_path/'rise.dxf';doc.saveas(path)
    run=run_batch([path],output_root=tmp_path/'out',classroom=True);c=json.loads((run/'manifest.json').read_text())['cases'][0]
    folder=run/'cases'/c['case_id'];rows=json.loads((folder/'predictions.json').read_text());stair=next(p for p in rows if p['category']=='stair')
    assert c['validation_passed'] and not c['fallback_events']
    assert stair['height_mm']==4200 and stair['extended_metadata']['riser_count']==28
    assert stair['extended_metadata']['riser_height_mm']==150
    assert max(p['z_mm']+p['height_mm'] for p in stair['geometry_parts'])==4200
    assert next(e for e in stair['dimension_evidence'] if e['field']=='height_mm')['source_type']=='DERIVED'


def test_same_anonymous_circle_in_different_rooms_is_not_one_ai_group():
    from bim_automodel.furniture import furniture_groups
    def circle(n,room):
        p=box(n*1000,0,n*1000+400,400)
        return dict(component_id=str(n),furniture_kind='unknown',source_name='家具',footprint_basis='source_closed_outline',length_mm=400,width_mm=400,space_name=room,
            symbol_lines_mm=[list(p.exterior.coords)],template_frame=dict(x_mm=n*1000,y_mm=0,length_mm=400,width_mm=400,rotation_deg=0))
    groups=furniture_groups(dict(items=[circle(0,'阅览室'),circle(1,'走道')]))
    assert len(groups)==2

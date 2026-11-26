"""Independent geometry fixtures: no real drawing names, handles or coordinates."""
from copy import deepcopy
import json
import math
from pathlib import Path
import ezdxf
import ifcopenshell
import ifcopenshell.geom
import numpy as np
import pytest
from shapely.affinity import rotate, scale, translate
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union
from bim_automodel.vertical_annotations import apply_vertical_annotations
from bim_automodel.level_context import reconcile_full_height_members
from bim_automodel.extended_building import make_component
from bim_automodel.roof_surfaces import build_roof_surfaces
from bim_automodel.source_comparison import compare_source_ifc, project_mesh
from bim_automodel.furniture import detect_furniture, template_parts
from bim_automodel.ifc_export import export_ifc
from bim_automodel.pipeline import run_batch


def entity(points,uid,layer='ROOF',**kwargs):
    return dict(uid=uid,entity_id=uid,type='LWPOLYLINE',layer=layer,points_mm=[[float(x),float(y),0.] for x,y in points],source_file='independent.dxf',**kwargs)


def note(value,uid,p,sid):
    return dict(uid=uid,entity_id=uid,type='TEXT',layer='TEXT',text=value,points_mm=[[*p,0]],source_file='independent.dxf',storey_id=sid)


def levels_fixture(offset,angle,values):
    metadata=dict(storeys=[],available_regions=[]);entities=[];members=[]
    for i,value in enumerate(values):
        sid=f'L{i+1}';center=(offset[0],offset[1]-i*40000)
        scope=translate(rotate(box(-15000,-10000,15000,10000),angle),*center)
        metadata['available_regions'].append(dict(region_id=sid,label=sid,boundary_mm=list(scope.exterior.coords)))
        level=dict(label=sid,region_id=sid,elevation_mm=i*3000.,alignment={'translation_mm':[0,i*40000]})
        metadata['storeys'].append(level)
        entities.extend([note('标高 '+str(value),sid+'-a',center,sid),note('大厅',sid+'-indoor',(center[0]+500,center[1]),sid),note('室外平台',sid+'-room',(center[0]+8000,center[1]),sid),
            note('标高 '+str(value-.15),sid+'-outside',(center[0]+8100,center[1]),sid)])
        for k in range(6):
            e=entity(list(box(k*1000,0,k*1000+800,200).exterior.coords)[:-1],sid+str(k),'WALL',closed=True)
            c=make_component(box(k*1000,0,k*1000+800,200),'wall',level,[e],'fixture','source_wall',i*3000,3000)
            for evidence in c['dimension_evidence']:
                if evidence['field']=='height_mm':evidence['source_type']='CUSTOM_OBJECT';evidence['entity_ids']=[e['entity_id']]
            members.append(c)
        short=deepcopy(members[-1]);short.update(component_id=sid+'-partition',height_mm=1800);members.append(short)
    return dict(source_file='independent.dxf',entities=entities),metadata,members


@pytest.mark.parametrize('offset,angle,values',[
    ((0,0),0,[0,3.8,7.6]),((912345,-123456),31,[.2,4.1,8.8]),((-40000,25000),-67,[-3.6,0,4.2])])
def test_contextual_levels_are_position_and_floor_height_independent(offset,angle,values):
    d,m,cs=levels_fixture(offset,angle,values);r=apply_vertical_annotations(cs,d,m)
    assert [l['elevation_mm'] for l in m['storeys']]==pytest.approx([v*1000 for v in values])
    assert all(l['elevation_inferred'] and not l['elevation_verified'] for l in m['storeys'] if l['elevation_mm']!=0)
    assert len(r['contextual_elevations']['accepted'])==3
    before={c['component_id']:deepcopy(c['footprint_mm']) for c in cs}
    decisions=reconcile_full_height_members(cs,m)
    assert decisions
    assert all(c['footprint_mm']==before[c['component_id']] for c in cs)
    assert all(c['height_mm']==1800 for c in cs if 'partition' in c['component_id'])
    assert all(c['source_dimension_evidence'] for c in cs if c.get('source_height_mm'))


def test_conflicting_floor_datums_do_not_get_fitted_to_a_favorite_height():
    d,m,cs=levels_fixture((0,0),0,[0,4,8])
    d['entities'].append(note('标高 4.5','conflict',(0,-40000),'L2'))
    r=apply_vertical_annotations(cs,d,m)
    assert not r['contextual_elevations']['accepted']
    assert [l['elevation_mm'] for l in m['storeys']]==[0,3000,6000]


@pytest.mark.parametrize('angle,mirror,offset',[(0,1,(0,0)),(37,1,(2110000,-370000)),(-52,-1,(-17000,23000))])
def test_ridge_network_facets_survive_rotation_mirroring_and_ifc(angle,mirror,offset,tmp_path):
    def xy(p):
        x,y=p;x*=mirror;a=math.radians(angle)
        return (offset[0]+x*math.cos(a)-y*math.sin(a),offset[1]+x*math.sin(a)+y*math.cos(a))
    outline=[(0,0),(10000,0),(10000,6000),(0,6000)]
    rows=[entity([xy(p) for p in outline],'edge',closed=True),entity([xy((0,3000)),xy((10000,3000))],'ridge',type_override='line')]
    rows[1]['type']='LINE'
    rows.append(note('屋脊标高 6.4m','ridge-z',xy((5000,3000)),'L1'))
    level=dict(label='L1',elevation_mm=0.,height_mm=4200.,alignment={'translation_mm':[0,0]})
    result=build_roof_surfaces(dict(source_file='roof.dxf',entities=rows),dict(storeys=[level]),[level],'roof')
    assert len(result['components'])==2
    cs=result['components'];assert all(c['geometry_mesh_parts'] for c in cs)
    assert sum(Polygon(c['footprint_mm']).area for c in cs)==pytest.approx(60e6)
    export_ifc(cs,tmp_path/'roof.ifc','roof')
    model=ifcopenshell.open(str(tmp_path/'roof.ifc'));settings=ifcopenshell.geom.settings();settings.set(settings.USE_WORLD_COORDS,True)
    assert len(model.by_type('IfcRoof'))==2
    for c in cs:
        shape=ifcopenshell.geom.create_shape(settings,model.by_guid(c['ifc_guid']))
        z=np.array(shape.geometry.verts).reshape(-1,3)[:,2]
        assert z.max()==pytest.approx(6.4) and z.min()==pytest.approx(4.05)
        assert c['extended_metadata']['eave_inferred']


def test_remote_or_ambiguous_ridge_symbol_does_not_change_closed_flat_roof():
    rows=[entity([(0,0),(6000,0),(6000,4000),(0,4000)],'edge',closed=True),note('屋脊标高 7m','z',(100000,100000),'L1')]
    level=dict(label='L1',elevation_mm=0.,height_mm=3000,alignment={'translation_mm':[0,0]})
    assert not build_roof_surfaces(dict(source_file='x.dxf',entities=rows),dict(storeys=[level]),[level],'x')['components']


@pytest.mark.parametrize('units,factor,angle,mirror',[(4,1.,0,1),(5,.1,43,1),(6,.001,-27,-1)])
def test_named_sanitary_blocks_export_in_different_cad_units(tmp_path,units,factor,angle,mirror):
    doc=ezdxf.new();doc.units=units;b=doc.blocks.new('WASHBASIN');b.add_lwpolyline([(0,0),(600*factor,0),(600*factor,450*factor),(0,450*factor)],close=True)
    doc.modelspace().add_blockref('WASHBASIN',(2000*factor,3000*factor),dxfattribs={'layer':'SANITARY','rotation':angle,'xscale':mirror})
    path=tmp_path/'sanitary.dxf';doc.saveas(path)
    from bim_automodel.cad import parse_dxf
    furniture=detect_furniture(parse_dxf(path),[],dict(spaces=[]))
    assert furniture['summary']['types']=={'washbasin':1}
    item=furniture['items'][0];assert Polygon(item['footprint_mm']).area==pytest.approx(600*450)
    assert any(part.get('footprint_holes_mm') for part in item['geometry_parts'])
    export_ifc([],tmp_path/'sanitary.ifc','test',furniture=furniture)
    model=ifcopenshell.open(str(tmp_path/'sanitary.ifc'));terminal=model.by_type('IfcSanitaryTerminal')[0]
    assert terminal.PredefinedType=='WASHHANDBASIN'
    assert ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(),terminal).geometry.faces


def test_unknown_symbol_keeps_internal_strokes_instead_of_opaque_envelope():
    item=dict(furniture_kind='unknown',footprint_mm=[[0,0],[1200,0],[1200,600],[0,600]],footprint_holes_mm=[],z_mm=0,height_mm=750,length_mm=1200,width_mm=600,
        template_frame=dict(x_mm=0,y_mm=0,length_mm=1200,width_mm=600,rotation_deg=0),symbol_lines_mm=[[[0,0],[1200,0],[1200,600],[0,600],[0,0]],[[300,0],[300,600]]])
    parts=template_parts(item)
    volume=sum(Polygon(p['footprint_mm'],p.get('footprint_holes_mm',[])).area*p['height_mm'] for p in parts)
    assert volume<1200*600*750*.1
    assert item['shape_detail_basis'].startswith('source_symbol_strokes')


def test_overlay_uses_real_meshes_and_reveals_export_translation(tmp_path):
    level=dict(label='L1',elevation_mm=0.,alignment={'translation_mm':[0,0]})
    e=entity([(0,0),(6000,0),(6000,200),(0,200)],'wall','WALL',closed=True,storey_id='L1')
    c=make_component(Polygon([p[:2] for p in e['points_mm']]),'wall',level,[e],'test','source_wall',0,3000)
    mesh=dict(component_id=c['component_id'],category='wall',vertices_m=[[1,0,0],[7,0,0],[7,.2,0],[1,.2,0]],faces=[[0,1,2],[0,2,3]])
    r=compare_source_ifc(dict(source_file='x.dxf',entities=[e]),[c],dict(items=[]),[mesh],dict(storeys=[level]),tmp_path)
    check=r['floors'][0]['outline_checks'][0]
    assert .80<check['readable_outline_coverage']<.85 # 1 metre of wall is missing.
    assert (tmp_path/r['floors'][0]['image']).is_file()
    assert check['not_recognition_accuracy']


@pytest.mark.parametrize('units,factor,angle,mirror',[(4,1.,0,1),(5,.1,29,1),(6,.001,-48,-1)])
def test_complete_import_to_ifc_route_for_independent_roof_and_fixture(tmp_path,units,factor,angle,mirror):
    from ezdxf.math import Matrix44
    doc=ezdxf.new();doc.units=units;m=doc.modelspace()
    for x,y,w,h in [(0,0,10000,200),(0,5800,10000,200),(0,200,200,5600),(9800,200,200,5600)]:
        m.add_lwpolyline([(x,y),(x+w,y),(x+w,y+h),(x,y+h)],close=True,dxfattribs={'layer':'WALL'})
    m.add_lwpolyline([(0,0),(10000,0),(10000,6000),(0,6000)],close=True,dxfattribs={'layer':'ROOF'})
    m.add_line((0,3000),(10000,3000),dxfattribs={'layer':'ROOF'})
    m.add_text('层高 4.2m',dxfattribs={'insert':(1000,1000)})
    m.add_text('屋脊标高 6.4m',dxfattribs={'insert':(5000,3000)})
    b=doc.blocks.new('WASHBASIN');b.add_lwpolyline([(0,0),(600,0),(600,450),(0,450)],close=True)
    m.add_blockref('WASHBASIN',(2000,3000),dxfattribs={'layer':'SANITARY'})
    transform=Matrix44.chain(Matrix44.scale(factor*mirror,factor,factor),Matrix44.z_rotate(math.radians(angle)),Matrix44.translate(5000*factor,-9000*factor,0))
    for e in m:e.transform(transform)
    path=tmp_path/'independent_building.dxf';doc.saveas(path)
    run=run_batch([path],output_root=tmp_path/'outputs',classroom=True,mode='expanded_rules')
    summary=json.loads((run/'manifest.json').read_text())['cases'][0];folder=run/'cases'/summary['case_id']
    assert summary['status']=='completed' and summary['validation_passed']
    assert not summary['fallback_events'] and not summary['export_errors']
    cs=json.loads((folder/'predictions.json').read_text())
    assert len([c for c in cs if c['category']=='roof' and c.get('geometry_mesh_parts')])==2
    assert all(c['height_mm']==4200 for c in cs if c['category']=='wall')
    assert summary['furniture_summary']['types']=={'washbasin':1}
    assert summary['source_comparison_summary']['floor_count']==1
    model=ifcopenshell.open(str(folder/'model.ifc'))
    assert len(model.by_type('IfcSanitaryTerminal'))==1 and len(model.by_type('IfcRoof'))==2


def test_native_partition_openings_and_furniture_walls_are_not_false_omissions(tmp_path):
    level=dict(label='L1',elevation_mm=0.,alignment={'translation_mm':[0,0]})
    e=entity([(0,0),(1000,0),(1000,100),(0,100)],'w','WALL',closed=True,storey_id='L1')
    e['native_component']=dict(category='wall',footprint_mm=[[0,0],[1000,0],[1000,100],[0,100]],z_mm=0,height_mm=1800)
    door=entity([(200,0),(800,0),(800,100),(200,100)],'d','DOOR',closed=True,storey_id='L1')
    door['native_component']=dict(category='door',footprint_mm=[[200,0],[800,0],[800,100],[200,100]],z_mm=0,height_mm=1800)
    fake=deepcopy(e);fake.update(uid='counter',entity_id='counter',layer='FURNITURE',points_mm=[[5000,0,0],[6000,0,0],[6000,100,0],[5000,100,0]])
    c=make_component(box(0,0,1000,100),'wall',level,[e],'test','source_wall',0,1800)
    meshes=[dict(component_id=c['component_id'],category='wall',vertices_m=[[x,0,0],[x+.2,0,0],[x+.2,.1,0],[x,.1,0]],faces=[[0,1,2],[0,2,3]]) for x in (0.,.8)]
    r=compare_source_ifc(dict(source_file='independent.dxf',entities=[e,door,fake]),[c],dict(items=[]),meshes,dict(storeys=[level]),tmp_path)
    check=next(s for s in r['floors'][0]['outline_checks'] if s['category']=='wall')
    assert check['readable_outline_coverage']==pytest.approx(1.)
    assert r['floors'][0]['source_full_height_cutout_count']==1
    assert r['floors'][0]['excluded_nonbuilding_family_count']==1


def test_shuffled_sheets_keep_numeric_floor_order_and_many_repeated_datums():
    d,m,cs=levels_fixture((100,200),0,[0,3.6,7.2])
    for i in range(40):d['entities'].append(note('标高 3.6',f'repeat-{i}',(100,-39800),'L2'))
    m['storeys']=[m['storeys'][2],m['storeys'][0],m['storeys'][1]]
    apply_vertical_annotations(cs,d,m)
    assert [l['label'] for l in m['storeys']]==['L1','L2','L3']
    assert [l['elevation_mm'] for l in m['storeys']]==[0,3600,7200]


def test_native_and_ordinary_wall_mixture_keeps_new_area_excludes_annotation_ancestry():
    from bim_automodel.architectural import complete_mixed_outlines
    level=dict(label='L1',elevation_mm=4200.,height_mm=3800.,alignment={'translation_mm':[10000,0]})
    original=entity([(0,0),(5000,0),(5000,200),(0,200)],'native','WALL',closed=True,storey_id='L1')
    c=make_component(box(10000,0,15000,200),'wall',level,[original],'case','native',4200,3000)
    extra=entity([(4000,0),(7000,0),(7000,200),(4000,200)],'ordinary','WALL',closed=True,storey_id='L1')
    annotation=deepcopy(extra);annotation.update(uid='frame/ignored',entity_id='ignored',block_path=['frame'],points_mm=[[0,9000,0],[5000,9000,0],[5000,9200,0],[0,9200,0]])
    frame=dict(uid='frame',entity_id='frame',type='INSERT',layer='ANNO',block_path=[])
    result=complete_mixed_outlines([c],dict(entities=[original,extra,frame,annotation]),dict(profile='source_architectural',storeys=[level]),'case')
    assert len(result)==1 and result[0]['source_entity_ids']==['ordinary']
    poly=Polygon(result[0]['footprint_mm'])
    assert poly.bounds[0]==pytest.approx(15000.5) and poly.bounds[2]==17000
    assert result[0]['height_mm']==3800 and result[0]['z_mm']==4200
    assert c['height_mm']==3000 # Supplement does not mutate native source.


def test_lower_flat_roof_uses_local_datum_instead_of_global_floor_top():
    level=dict(label='L3',elevation_mm=9000.,height_mm=4200.,alignment={'translation_mm':[500,700]})
    u=entity([(0,0),(6000,0),(6000,4000),(0,4000)],'u','ROOF',closed=False)
    rows=[u,note('屋面标高 9.6m','z',(3000,2000),'L3')]
    result=build_roof_surfaces(dict(source_file='independent.dxf',entities=rows),dict(storeys=[level]),[level],'flat')
    assert len(result['components'])==1
    c=result['components'][0]
    assert c['z_mm']+c['height_mm']==9600 and c['z_mm']!=13050
    assert c['extended_metadata']['surface_height_mm']==9600
    assert result['decisions'][0]['closure_assumed']
    assert Polygon(c['footprint_mm']).bounds==(500,700,6500,4700)

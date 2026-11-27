"""Unfamiliar schedules, interior partitions and bounded semantic batches."""
from collections import Counter
from copy import deepcopy
import json
import math

import ezdxf
from ezdxf.math import Matrix44
import ifcopenshell
import ifcopenshell.geom
from ifcopenshell.util.element import get_psets
import pytest
from shapely.affinity import rotate,scale,translate
from shapely.geometry import Polygon,box

from bim_automodel.cad import parse_dxf
from bim_automodel.extended_building import make_component
from bim_automodel.furniture import detect_furniture,review_furniture
from bim_automodel.ifc_export import export_ifc
from bim_automodel.interior import detect_interiors
from bim_automodel.interior_context import complete_interior_context
from bim_automodel.opening_schedule import apply_opening_schedules
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.recognition import rectangle


def schedule_case(tmp_path,angle=0,mirror=1,unit=4,factor=1.,display='mm',duplicate=False,units=True):
    doc=ezdxf.new();doc.units=unit;m=doc.modelspace()
    outlines=[('M1','DOOR',box(0,0,900,200)),('C1','WINDOW',box(3000,0,4500,200))]
    for code,layer,p in outlines:
        m.add_lwpolyline(list(p.exterior.coords)[:-1],close=True,dxfattribs={'layer':layer})
        m.add_text(code,dxfattribs={'insert':list(p.centroid.coords)[0],'layer':'TEXT'})
    suffix='('+display+')' if units else ''
    for x,text in [(20000,'编号'),(21200,'洞口宽'+suffix),(22400,'洞口高'+suffix),(23600,'窗台高'+suffix)]:m.add_text(text,dxfattribs={'insert':(x,5000)})
    f={'mm':1,'cm':10,'m':1000}[display]
    rows=[['M1',900,2250,0],['C1',1500,1800,1000]]+([['M1',900,2350,0]] if duplicate else [])
    for n,row in enumerate(rows):
        for j,value in enumerate(row):m.add_text(value if isinstance(value,str) else f'{value/f:g}',dxfattribs={'insert':(20000+j*1200,4600-n*400)})
    transform=Matrix44.chain(Matrix44.scale(mirror*factor,factor,factor),Matrix44.z_rotate(math.radians(angle)),Matrix44.translate(120000*factor,-430000*factor,0))
    for e in m:e.transform(transform)
    path=tmp_path/'unfamiliar.dxf';doc.saveas(path);drawing=parse_dxf(path);components=[]
    for e in drawing['entities']:
        if e['type']!='LWPOLYLINE':continue
        p=Polygon([v[:2] for v in e['points_mm']]);kind='door' if e['layer']=='DOOR' else 'window'
        c=make_component(p,kind,dict(label='L1',elevation_mm=3400),[e],'test','source_opening',3400 if kind=='door' else 4300,2100 if kind=='door' else 1500)
        frame=rectangle(e['points_mm']);c.update(length_mm=max(frame['length_mm'],frame['width_mm']),width_mm=min(frame['length_mm'],frame['width_mm']))
        components.append(c)
    return drawing,components


@pytest.mark.parametrize('angle,mirror,unit,factor,display',[(0,1,4,1,'mm'),(31,1,5,.1,'cm'),(-67,-1,6,.001,'m'),(163,-1,4,1,'mm')])
def test_opening_tags_link_rotated_reflected_explicit_schedule_without_changing_xy(tmp_path,angle,mirror,unit,factor,display):
    drawing,cs=schedule_case(tmp_path,angle,mirror,unit,factor,display);before=deepcopy(cs)
    report=apply_opening_schedules(cs,drawing)
    assert len(report['rows'])==2 and len(report['applied'])==3
    door=next(c for c in cs if c['category']=='door');window=next(c for c in cs if c['category']=='window')
    assert door['height_mm']==2250 and window['height_mm']==1800 and window['z_mm']==4400
    assert all(a['footprint_mm']==b['footprint_mm'] for a,b in zip(before,cs))
    assert all(e['entity_ids'] for c in cs for e in c['dimension_evidence'] if e['source_type']=='SCHEDULE')
    host=make_component(Polygon(before[0]['footprint_mm']).convex_hull.buffer(100),'wall',dict(label='L1',elevation_mm=3400),[drawing['entities'][0]],'test','source_host',3400,4000)
    host2=deepcopy(host);host2.update(component_id='host2',footprint_mm=Polygon(before[1]['footprint_mm']).buffer(100).exterior.coords[:-1])
    host2['footprint_mm']=[list(p) for p in host2['footprint_mm']]
    door['host_id']=host['component_id'];window['host_id']=host2['component_id']
    export_ifc([host,host2,*cs],tmp_path/'openings.ifc','test');model=ifcopenshell.open(str(tmp_path/'openings.ifc'))
    assert len(model.by_type('IfcDoor'))==1 and len(model.by_type('IfcWindow'))==1


@pytest.mark.parametrize('scenario',['conflict','units','source_dimension','wrong_plan_width'])
def test_schedule_ambiguity_or_measured_dimension_never_gets_overwritten(tmp_path,scenario):
    drawing,cs=schedule_case(tmp_path,duplicate=scenario=='conflict',units=scenario!='units');door=next(c for c in cs if c['category']=='door')
    if scenario=='source_dimension':
        for e in door['dimension_evidence']:
            if e['field']=='height_mm':e.update(source_type='CUSTOM_OBJECT',entity_ids=['measured'])
    if scenario=='wrong_plan_width':door['length_mm']=1100
    report=apply_opening_schedules(cs,drawing)
    assert door['height_mm']==2100
    if scenario=='conflict':assert report['conflicts']
    if scenario=='units':assert report['rejected'] and not report['applied']
    if scenario in ('source_dimension','wrong_plan_width'):assert report['retained']


def enclosure():
    level=dict(label='L1',elevation_mm=0.);cs=[]
    for n,p in enumerate([box(0,0,6000,200),box(0,4800,6000,5000),box(0,200,200,4800),box(5800,200,6000,4800)]):
        e=dict(uid=str(n),entity_id=str(n),source_file='layout.dxf',layer='WALL')
        cs.append(make_component(p,'wall',level,[e],'test','source_wall',0,3000))
    # A real, closed partial-height stall. The rest of the room remains open.
    for n,p in enumerate([box(1800,200,1825,2025),box(200,2000,1800,2025)],10):
        e=dict(uid=str(n),entity_id=str(n),source_file='layout.dxf',layer='PARTITION')
        cs.append(make_component(p,'wall',level,[e],'test','source_partition',400,1800))
    drawing=dict(source_file='layout.dxf',entities=[])
    layout=detect_interiors(cs,drawing)
    assert len(layout['spaces'])==1
    fixture=dict(component_id='fixture',storey_id='L1',furniture_kind='squat_toilet',space_id=layout['spaces'][0]['space_id'],space_name='unknown',footprint_mm=list(box(600,600,900,1200).exterior.coords)[:-1])
    return cs,drawing,layout,dict(items=[fixture])


def test_partial_partitions_link_to_toilet_without_creating_full_height_rooms():
    cs,drawing,layout,f=enclosure();before=deepcopy(cs);report=complete_interior_context(layout,f,cs)
    assert layout['spaces'][0]['name']=='卫生间' and layout['spaces'][0]['name_basis']=='fixture_context_inference'
    assert len(report['compartments'])==1 and len(report['partitions'])==1
    assert len(layout['spaces'])==1 and cs==before
    assert f['items'][0]['compartment_id']==report['compartments'][0]['compartment_id']
    assert not layout['spaces'][0]['source_names']  # Inference is never source text.
    again=complete_interior_context(layout,f,cs);assert len(again['names'])==1


def test_named_clinic_with_a_sink_keeps_its_room_name():
    cs,drawing,layout,f=enclosure();s=layout['spaces'][0];s.update(name='诊室',source_names=['诊室'],name_basis='source_text')
    f['items'][0]['furniture_kind']='washbasin';complete_interior_context(layout,f,cs)
    assert s['name']=='诊室' and s['name_basis']=='source_text'


def unknowns(count):
    f=detect_furniture(parse_dxf(ROOT/'data/furniture_dev/基础桌椅布置.dxf'),[],dict(spaces=[]));base=next(i for i in f['items'] if i['furniture_kind']=='unknown');items=[]
    for n in range(count):
        i=deepcopy(base);w=900+n*10;i.update(component_id=str(n),candidate_uid=str(n),source_entity_ids=[str(n)],source_entity_paths=[str(n)],source_name=f'opaque-{n}')
        i.update(footprint_mm=[[0,0],[w,0],[w,500],[0,500]],length_mm=w,width_mm=500,
                 template_frame=dict(x_mm=0,y_mm=0,length_mm=w,width_mm=500,rotation_deg=0),symbol_lines_mm=[[[0,0],[w,0],[w,500],[0,500],[0,0]]])
        items.append(i)
    f['items']=items;return f


def settings(monkeypatch):
    monkeypatch.setenv('LLM_API_KEY','test-key');monkeypatch.setenv('LLM_MODEL','test-model')
    return dict(furniture_unknown_only=True,furniture_text_only=True,furniture_groups_per_request=8)


def test_more_than_sixty_groups_are_batched_and_one_outage_keeps_completed_results(tmp_path,monkeypatch):
    options=settings(monkeypatch);f=unknowns(65);before=deepcopy(f['items']);seen=[]
    def request(prompt,context,image,settings,accept,stage):
        assert image is None and len(context['groups'])<=8;seen.append(len(context['groups']))
        if len(seen)==2:return [dict(status='failed')]
        payload=dict(groups=[dict(group_id=g['group_id'],kind='bed',confidence=.9,evidence_entity_ids=g['evidence_entity_ids'][:1],reason='test') for g in context['groups']]);accept(payload)
        return [dict(status='success',response=payload)]
    monkeypatch.setattr('bim_automodel.llm.request_json',request);log=review_furniture(f,tmp_path,True,options)
    assert len(seen)==9 and log['status']=='failed_or_partial'
    assert f['summary']['types']=={'bed':57,'unknown':8}
    assert all(a['footprint_mm']==b['footprint_mm'] for a,b in zip(before,f['items']))


def test_cloud_cannot_force_plain_shapes_when_detailed_evidence_is_required(tmp_path,monkeypatch):
    options={**settings(monkeypatch),'furniture_require_detail':True};f=unknowns(1)
    def request(prompt,context,image,settings,accept,stage):
        payload=dict(groups=[dict(group_id=g['group_id'],kind='equipment',confidence=.99,evidence_entity_ids=g['evidence_entity_ids'][:1],reason='guess') for g in context['groups']]);accept(payload)
        return [dict(status='success',response=payload)]
    monkeypatch.setattr('bim_automodel.llm.request_json',request);log=review_furniture(f,tmp_path,True,options)
    assert f['items'][0]['furniture_kind']=='unknown' and len(log['adoption_rejections'])==1


@pytest.mark.parametrize('name,kind,ifc_type',[('EXAM_BED','bed','BED'),('TREADMILL','equipment','USERDEFINED')])
def test_bed_and_exercise_symbols_export_source_positioned_shapes(tmp_path,name,kind,ifc_type):
    doc=ezdxf.new();doc.units=4;b=doc.blocks.new(name);b.add_lwpolyline([(0,0),(2000,0),(2000,900),(0,900)],close=True);b.add_line((200,0),(200,900))
    doc.modelspace().add_blockref(name,(2000,3000),dxfattribs={'layer':'FURNITURE','rotation':31})
    path=tmp_path/'symbols.dxf';doc.saveas(path);f=detect_furniture(parse_dxf(path),[],dict(spaces=[]))
    assert len(f['items'])==1 and f['items'][0]['furniture_kind']==kind
    export_ifc([],tmp_path/'symbols.ifc','test',furniture=f);model=ifcopenshell.open(str(tmp_path/'symbols.ifc'));obj=model.by_type('IfcFurniture')[0]
    assert obj.PredefinedType==ifc_type and ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(),obj).geometry.faces

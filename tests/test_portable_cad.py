import json
import ezdxf
from bim_automodel.cad import parse_dxf
from bim_automodel.portable_cad import export_source_dxf, KEY, source_scope


def source(tmp_path):
    d=ezdxf.new();d.units=4
    b=d.blocks.new('TABLE');b.add_lwpolyline([(0,0),(1200,0),(1200,600),(0,600)],close=True)
    d.modelspace().add_blockref('TABLE',(3000,2000))
    d.modelspace().add_text('首层平面图',dxfattribs={'insert':(0,-1000)})
    p=tmp_path/'original.dxf';d.saveas(p)
    drawing=parse_dxf(p)
    drawing['architectural_demo']={'fake_answer':True}
    drawing['entities'][0]['predictions']={'fake_answer':True}
    return drawing


def test_portable_restores_source_block_ancestry_without_model_answers(tmp_path):
    d=source(tmp_path);p=tmp_path/'portable.dxf'
    r=export_source_dxf(d,p,source_hash='a'*64)
    restored=parse_dxf(p)
    assert restored['portable_source']['source_sha256']=='a'*64
    assert len(restored['entities'])==len(d['entities'])==r['source_entities']
    assert any(e.get('block_names')==['TABLE'] for e in restored['entities'])
    assert [e['points_mm'] for e in restored['entities']]==[e['points_mm'] for e in d['entities']]
    assert 'architectural_demo' not in restored
    assert 'fake_answer' not in json.dumps(restored)
    assert restored['dataset_kind']=='user_supplied_unverified'


def test_edited_geometry_invalidates_attributes_and_parses_current_vectors(tmp_path):
    p=tmp_path/'portable.dxf';export_source_dxf(source(tmp_path),p,source_hash='a'*64)
    doc=ezdxf.readfile(p);doc.modelspace().add_line((9000,0),(10000,0));doc.saveas(p)
    restored=parse_dxf(p)
    assert not restored.get('portable_source')
    assert any('PORTABLE_SOURCE_INVALIDATED' in w for w in restored['warnings'])
    assert any([10000.,0.,0.] in e['points_mm'] for e in restored['entities'])


def test_invalid_archive_falls_back_to_visible_source(tmp_path):
    p=tmp_path/'bad.dxf';export_source_dxf(source(tmp_path),p,source_hash='a'*64)
    doc=ezdxf.readfile(p);doc.rootdict[KEY].reset([(1,'broken')]);doc.saveas(p)
    restored=parse_dxf(p)
    assert restored['entities'] and not restored.get('portable_source')
    assert any('PORTABLE_SOURCE_INVALIDATED' in w for w in restored['warnings'])


def test_source_scope_preserves_only_selected_geometry_and_required_parents(tmp_path,monkeypatch):
    import bim_automodel.architectural as architecture
    d=source(tmp_path)
    extra=dict(d['entities'][-1]);extra.update(uid='outside',entity_id='outside',points_mm=[[90000,90000,0]])
    d['entities'].append(extra)
    monkeypatch.setattr(architecture,'plan_regions',lambda drawing:[dict(region_id='selected',boundary_mm=[[2500,1500],[4500,1500],[4500,3000],[2500,3000]])])
    rows=source_scope(d,['selected'])
    assert any(e['type']=='INSERT' for e in rows)
    assert any(e.get('block_names')==['TABLE'] for e in rows)
    assert not any(e['entity_id']=='outside' or e.get('text') for e in rows)


def test_native_source_attributes_are_preserved_but_unit_override_invalidates(tmp_path):
    d=source(tmp_path);d['entities'][0]['native_component']=dict(category='curtain_wall',x_mm=0,y_mm=0,z_mm=0,
        length_mm=1200,width_mm=200,height_mm=3100,rotation_deg=0,
        footprint_mm=[[0,0],[1200,0],[1200,200],[0,200]])
    p=tmp_path/'native.dxf';export_source_dxf(d,p,source_hash='a'*64)
    restored=parse_dxf(p)
    assert restored['entities'][0]['native_component']['height_mm']==3100
    changed=parse_dxf(p,unit_override='m')
    assert not changed.get('portable_source')
    assert changed['unit_scale_to_mm']==1000

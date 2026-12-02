import json
import pytest
from streamlit.testing.v1 import AppTest
from bim_automodel.pipeline import ROOT


def app():return AppTest.from_file(ROOT/'app/main.py',default_timeout=90).run()


def nav(application,page):
    application.button(key='nav_'+page).click().run()
    assert not application.exception


def test_first_visit_has_clear_upload_and_sample_path_without_old_results():
    ui=app()
    assert not ui.exception
    assert ui.title[0].value=='从一张图纸，开始建模'
    assert not ui.metric and not ui.dataframe
    assert next(b for b in ui.button if b.label=='开始建模').disabled
    assert not next(b for b in ui.button if b.label=='体验完整示例').disabled
    assert not any(s.label in ('图纸来源','查看运行记录') for s in ui.selectbox)


def test_sample_runs_real_model_and_return_to_new_does_not_show_stale_results():
    ui=app();next(b for b in ui.button if b.label=='体验完整示例').click().run()
    assert not ui.exception
    assert ui.session_state['page']=='result'
    assert [m.value for m in ui.metric]==['58','85']
    manifest=json.loads((__import__('pathlib').Path(ui.session_state['active_run'])/'manifest.json').read_text())
    assert manifest['mode']=='expanded_rules' and not manifest['allow_cloud']
    assert manifest['cases'][0]['validation_passed']
    next(c for c in ui.checkbox if c.label.startswith('墙体')).uncheck().run()
    assert not ui.exception
    nav(ui,'new')
    assert not ui.metric and ui.title[0].value=='从一张图纸，开始建模'
    nav(ui,'history')
    next(b for b in ui.button if b.label=='打开结果').click().run()
    assert not ui.exception and ui.session_state['page']=='result'


@pytest.mark.parametrize('source,mode,expected',[
    ('合成测试样例','规则基线',(39,37,2)),
    ('施工图风格样例','规则基线',(39,39,0)),
    ('AI推理测试样例','扩展规则基线',(40,37,3)),
    ('工具调用与双线墙样例','扩展规则基线',(28,20,8))])
def test_development_baselines_evaluation_and_results_preserved(source,mode,expected):
    from pathlib import Path
    ui=app();nav(ui,'development')
    next(s for s in ui.selectbox if s.label=='图纸来源').select(source).run()
    next(s for s in ui.selectbox if s.label=='识别方案').select(mode).run()
    next(b for b in ui.button if b.label=='运行开发批次').click().run()
    assert not ui.exception
    run=Path(ui.session_state['active_run']);cases=json.loads((run/'manifest.json').read_text())['cases']
    assert tuple(sum(c[field] for c in cases) for field in ('predicted_count','ifc_count','unresolved_count'))==expected
    nav(ui,'development')
    next(b for b in ui.button if b.label=='评测当前批次的合成样例').click().run()
    assert not ui.exception and any('f1' in df.value.columns for df in ui.dataframe)


def test_help_is_reachable_and_cloud_is_explicit_opt_in():
    ui=app()
    next(r for r in ui.radio if r.label=='建模方式').set_value('智能辅助').run()
    assert not next(c for c in ui.checkbox if '发送给 DeepSeek' in c.label).value
    assert any('仅使用本地建模' in message.value for message in ui.info)
    ui.button(key='help_nav').click().run()
    assert not ui.exception and ui.title[0].value=='用三步完成建模'
    nav(ui,'new')
    next(r for r in ui.radio if r.label=='建模方式').set_value('本地快速建模').run()
    assert not ui.exception and not any('发送给 DeepSeek' in c.label for c in ui.checkbox)


def test_failed_ai_request_is_not_presented_as_success_and_model_still_downloads(tmp_path):
    from bim_automodel.pipeline import run_batch
    run=run_batch([ROOT/'data/classroom_demo/社区服务中心_含家具.dxf'],output_root=tmp_path,classroom=True)
    manifest=json.loads((run/'manifest.json').read_text());manifest.update(mode='fusion',allow_cloud=True)
    (run/'manifest.json').write_text(json.dumps(manifest))
    folder=run/'cases'/manifest['cases'][0]['case_id']
    (folder/'llm_log.json').write_text(json.dumps(dict(status='failed_or_partial',calls=[dict(status='failed',http_status=402)],effective_actions={})))
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(run);ui.run()
    assert not ui.exception
    assert any('AI 请求未取得有效识别结果' in warning.value for warning in ui.warning)
    assert not any('AI 识图与语义建模' in caption.value for caption in ui.caption)
    assert any(b.label=='下载 IFC 模型' and not b.disabled for b in ui.get('download_button'))


def test_old_unit_required_result_can_continue_without_confirming_units(tmp_path):
    from PIL import Image
    case=dict(case_id='drawing',source_file='drawing.dwg',status='failed',ifc_count=0,
        unresolved_count=0,dataset_kind='unverified',error='DrawingError: no declared units',error_code='UNIT_REQUIRED')
    folder=tmp_path/'cases/drawing/input/converted';folder.mkdir(parents=True)
    (folder.parent/'drawing.dwg').write_bytes(b'AC1024')
    Image.new('RGB',(200,300),'white').save(folder/'source-preview.png')
    (tmp_path/'manifest.json').write_text(json.dumps(dict(cases=[case],mode='expanded_rules',allow_cloud=False)))
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(tmp_path)
    ui.run()
    assert not ui.exception and not ui.error
    assert ui.title[0].value=='图纸可继续处理'
    assert not next(b for b in ui.button if b.label=='默认按毫米继续').disabled
    assert next(s for s in ui.selectbox if s.label=='原图单位').value=='毫米（mm）'
    assert any(s.value=='原始图纸预览' for s in ui.subheader)
    assert not list(tmp_path.rglob('*.ifc'))


def test_old_missing_converter_result_offers_retry_if_converter_is_now_installed(tmp_path,monkeypatch):
    from bim_automodel import dwg
    monkeypatch.setattr(dwg,'conversion_capabilities',lambda:dict(available=True))
    folder=tmp_path/'cases/drawing/input';folder.mkdir(parents=True)
    (folder/'drawing.dwg').write_bytes(b'AC1024')
    case=dict(case_id='drawing',source_file='drawing.dwg',status='failed',ifc_count=0,
        unresolved_count=0,dataset_kind='unverified',error='DrawingError: DWG conversion unavailable')
    (tmp_path/'manifest.json').write_text(json.dumps(dict(cases=[case],mode='expanded_rules',allow_cloud=False)))
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(tmp_path)
    ui.run()
    assert not ui.exception
    assert any('现已就绪' in message.value for message in ui.success)
    assert not next(b for b in ui.button if b.label=='重新读取这份图纸').disabled


def test_unit_assumption_is_visible_and_scale_can_be_changed(tmp_path,monkeypatch):
    import ezdxf
    from bim_automodel.pipeline import run_batch
    from app import workspace
    source=tmp_path/'unitless.dxf'
    doc=ezdxf.readfile(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf');doc.units=0;doc.saveas(source)
    run=run_batch([source],tmp_path/'runs')
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(run);ui.run()
    assert not ui.exception and any('已默认按毫米' in w.value for w in ui.warning)
    assert [m.value for m in ui.metric]==['13','0']
    next(s for s in ui.selectbox if s.label=='改用图纸单位').select('m').run()
    captured=[]
    monkeypatch.setattr(workspace,'process',lambda paths,**kwargs:captured.append((paths,kwargs)))
    next(b for b in ui.button if b.label=='按所选单位重新处理').click().run()
    assert not ui.exception and captured[0][1]['unit_override']=='m'


def test_classroom_reference_result_can_view_and_download_without_workbench(tmp_path,monkeypatch):
    import ezdxf
    from bim_automodel.pipeline import run_batch
    from app import model_workbench
    def forbidden(*args,**kwargs):raise RuntimeError('optional workbench must not execute')
    monkeypatch.setattr(model_workbench,'workbench',forbidden)
    source=tmp_path/'unknown.dxf';doc=ezdxf.new();doc.units=0
    doc.modelspace().add_line((1000,2000),(9000,2000));doc.saveas(source)
    run=run_batch([source],output_root=tmp_path/'out',classroom=True)
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(run);ui.run()
    assert not ui.exception and not ui.error
    assert ui.title[0].value=='轮廓参考模型已生成'
    assert any(t.label=='三维模型' for t in ui.tabs) and not any(t.label=='查模与定位' for t in ui.tabs)
    buttons=ui.get('download_button')
    assert any(b.label=='下载 IFC 模型' and not b.disabled for b in buttons)


def test_classroom_optional_panels_cannot_break_core_view_or_download(tmp_path,monkeypatch):
    from bim_automodel.pipeline import run_batch
    from app import results as result_module
    def fail(*args,**kwargs):raise RuntimeError('injected panel failure')
    monkeypatch.setattr(result_module,'interior_view',fail)
    monkeypatch.setattr(result_module,'furniture_view',fail)
    run=run_batch([ROOT/'data/furniture_dev/基础桌椅布置.dxf'],output_root=tmp_path/'out',classroom=True)
    ui=AppTest.from_file(ROOT/'app/main.py',default_timeout=90)
    ui.session_state['page']='result';ui.session_state['active_run']=str(run);ui.run()
    assert not ui.exception and not ui.error
    assert any(t.label=='三维模型' for t in ui.tabs)
    assert any(b.label=='下载 IFC 模型' and not b.disabled for b in ui.get('download_button'))
    assert any('辅助视图暂不可用' in c.value for c in ui.caption)

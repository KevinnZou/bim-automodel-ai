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
    assert not next(b for b in ui.button if b.label=='体验示例').disabled
    assert not any(s.label in ('图纸来源','查看运行记录') for s in ui.selectbox)


def test_sample_runs_real_model_and_return_to_new_does_not_show_stale_results():
    ui=app();next(b for b in ui.button if b.label=='体验示例').click().run()
    assert not ui.exception
    assert ui.session_state['page']=='result'
    assert [m.value for m in ui.metric]==['13','0']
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
    assert not next(c for c in ui.checkbox if '发送给 DeepSeek' in c.label).value
    ui.button(key='help_nav').click().run()
    assert not ui.exception and ui.title[0].value=='用三步完成建模'
    nav(ui,'new')
    next(r for r in ui.radio if r.label=='建模方式').set_value('本地快速建模').run()
    assert not ui.exception and not ui.checkbox

from streamlit.testing.v1 import AppTest
from bim_automodel.pipeline import ROOT


def test_course_demo_workflow():
    app=AppTest.from_file(ROOT / 'app/main.py',default_timeout=90).run()
    assert not app.exception
    app.button[-1].click().run()
    assert not app.exception
    assert [m.value for m in app.metric[:3]]==['39','37','2']
    case_select=next(s for s in app.selectbox if s.label=='查看案例')
    case_select.select('demo_03_incomplete').run()
    assert not app.exception
    assert any('unresolved' in str(df.value) for df in app.dataframe)
    categories=next(m for m in app.multiselect if m.label=='显示构件类别')
    categories.set_value([]).run()
    assert not app.exception
    next(b for b in app.button if b.label=='评测当前批次的合成样例').click().run()
    assert not app.exception
    assert any('f1' in df.value.columns for df in app.dataframe)


def test_multisheet_and_vector_pdf_workflow():
    app=AppTest.from_file(ROOT / 'app/main.py',default_timeout=90).run()
    next(r for r in app.radio if r.label=='图纸来源').set_value('施工图风格样例').run()
    next(b for b in app.button if b.label=='开始处理').click().run()
    assert not app.exception
    assert [m.value for m in app.metric[:3]]==['39','39','0']
    next(s for s in app.selectbox if s.label=='查看案例').select('course_03_pdf').run()
    assert not app.exception
    next(b for b in app.button if b.label=='评测当前批次的合成样例').click().run()
    assert not app.exception
    assert any('f1' in df.value.columns for df in app.dataframe)


def test_ai_challenges_with_equal_geometry_rule_baseline():
    app=AppTest.from_file(ROOT / 'app/main.py',default_timeout=90).run()
    next(r for r in app.radio if r.label=='图纸来源').set_value('AI推理测试样例').run()
    next(r for r in app.radio if r.label=='识别方案').set_value('扩展规则基线').run()
    next(b for b in app.button if b.label=='开始处理').click().run()
    assert not app.exception
    assert [m.value for m in app.metric[:3]]==['40','37','3']
    next(b for b in app.button if b.label=='评测当前批次的合成样例').click().run()
    assert not app.exception
    assert any('f1' in df.value.columns for df in app.dataframe)


def test_tool_fixtures_have_source_geometry_but_keep_unresolved_labels():
    app=AppTest.from_file(ROOT/'app/main.py',default_timeout=90).run()
    next(r for r in app.radio if r.label=='图纸来源').set_value('工具调用与双线墙样例').run()
    next(r for r in app.radio if r.label=='识别方案').set_value('扩展规则基线').run()
    next(b for b in app.button if b.label=='开始处理').click().run()
    assert not app.exception
    assert [m.value for m in app.metric[:3]]==['28','20','8']
    next(b for b in app.button if b.label=='评测当前批次的合成样例').click().run()
    assert not app.exception
    assert any('f1' in df.value.columns for df in app.dataframe)

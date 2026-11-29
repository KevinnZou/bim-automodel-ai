from __future__ import annotations
from pathlib import Path
import io,json,os,zipfile
import streamlit as st
from bim_automodel.pipeline import ROOT

DEMO_ROOT=ROOT/'data/classroom_demo'
DEMO_SOURCE=DEMO_ROOT/'社区服务中心_含家具.dxf'

LABELS={'wall':'墙体','column':'柱','beam':'梁','slab':'楼板','door':'门','window':'窗','roof':'屋顶','stair':'楼梯','railing':'栏杆','curtain_wall':'幕墙','furniture':'家具','reference':'轮廓参考','unknown':'待确认'}
DATASETS={'合成测试样例':'synthetic_dev','施工图风格样例':'course_dev','AI推理测试样例':'ai_dev','工具调用与双线墙样例':'tool_dev','压力测试场景':'stress_dev'}
NAMES={'course_01_lines':'基础建筑 · 中文尺寸表','course_02_tables':'旋转平面 · 中文尺寸表','course_03_pdf':'矢量 PDF · 独立尺寸表','demo_01_basic':'基础建筑','demo_02_rotated':'旋转建筑','demo_03_incomplete':'尺寸缺失示例','tool_01_parallel_mixed':'双线墙与编号偏移','tool_02_parallel_rotated':'旋转双线墙','ai_01_neutral_lines':'普通图层','ai_02_label_furniture':'编号偏移与家具干扰','ai_03_conflict_layer':'图层类别冲突'}


def read_json(path):return json.loads(Path(path).read_text(encoding='utf-8'))


def navigate(page,run=None):
    st.session_state.page=page
    if run is not None:st.session_state.active_run=str(run)


def steps(current=1):
    cells=''.join(f'<div class="step {"done" if i<=current else ""}"><span>{i}</span><b>{label}</b></div>' for i,label in enumerate(('上传图纸','识别与建模','查看与导出'),1))
    st.markdown(f'<div class="workflow">{cells}</div>',unsafe_allow_html=True)


def shell():
    st.set_page_config(page_title='图筑 · CAD 自动建模',page_icon=':material/view_in_ar:',layout='wide',initial_sidebar_state='auto')
    st.markdown('<style>'+Path(__file__).with_name('styles.css').read_text(encoding='utf-8')+'</style>',unsafe_allow_html=True)
    # The mark is a simple native vector icon, not a raster product illustration.
    logo='<svg viewBox="0 0 40 40" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 34h34M7 34V17l9-4v21M16 34V7l8-3v30M24 10l9 4v20"/></svg>'
    st.markdown(f'<header class="brandbar"><div class="brand">{logo}<strong>图筑</strong><span>CAD 自动建模</span></div></header>',unsafe_allow_html=True)
    with st.container(key='header-help'):
        st.button('使用帮助',on_click=navigate,args=('help',),key='help_nav')
    page=st.session_state.setdefault('page','new')
    nav=[('new','新建模型',':material/add_notes:'),('history','历史记录',':material/history:')]
    with st.sidebar:
        for value,label,icon in nav[:2]:
            st.button(label,icon=icon,type='primary' if page==value or (value=='history' and page=='result') else 'secondary',width='stretch',on_click=navigate,args=(value,),key=f'nav_{value}')
    with st.container(key='mobile-nav'):
        columns=st.columns(2)
        for col,(value,label,_) in zip(columns,nav):
            col.button(label,width='stretch',on_click=navigate,args=(value,),key=f'mobile_{value}')
    return page


def developer_navigation(page):
    with st.sidebar.expander('开发工具',expanded=False):
        st.caption('算法对照、测试批次与评测记录。课堂演示可直接使用新建模型。')
        st.button('开发与评测',icon=':material/code:',type='primary' if page=='development' else 'secondary',
            width='stretch',on_click=navigate,args=('development',),key='nav_development')


def workspace_output_dir():
    return Path(os.getenv('BIM_WORKSPACE_OUTPUT_DIR') or ROOT/'outputs/workspace')


def stored_runs(include_development=False):
    roots={ROOT/'outputs',workspace_output_dir()}
    paths={p.parent for root in roots for p in root.rglob('manifest.json') if not any(part.startswith('submission_') for part in p.parts)}
    rows=[]
    for p in sorted(paths,key=lambda p:p.name,reverse=True):
        try:
            data=read_json(p/'manifest.json')
            # A running batch writes a partial manifest; only list finalized batches.
            if 'elapsed_seconds' in data and data.get('run_id') and isinstance(data.get('cases'),list) and (include_development or data.get('origin')=='workspace'):rows.append((p,data))
        except (ValueError,OSError):continue
    return rows


def case_title(case):
    return NAMES.get(case['case_id'],case.get('source_file') if case.get('source_file') not in ('case.yaml','case.yml') else case['case_id'])


@st.cache_data(show_spinner=False,max_entries=12)
def zipped_folder(path,stamp):
    buffer=io.BytesIO();root=Path(path)
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
        for p in sorted(root.rglob('*')):
            if p.is_file() and p.name not in ('.env','reference.json'):archive.write(p,p.relative_to(root))
    return buffer.getvalue()


def sample_zip():
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.write(DEMO_SOURCE,DEMO_SOURCE.name)
    return buffer.getvalue()

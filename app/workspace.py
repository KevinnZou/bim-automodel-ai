from pathlib import Path
import tempfile
import pandas as pd
import streamlit as st
from bim_automodel.llm_config import model_config
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.dwg import conversion_capabilities
from app.ui import navigate,steps,stored_runs,case_title,sample_zip,read_json,DEMO_ROOT,DEMO_SOURCE,workspace_output_dir


def uploaded_paths(uploads,prefix='cad_upload_'):
    root=Path(tempfile.mkdtemp(prefix=prefix));paths=[]
    for i,u in enumerate(uploads):
        folder=root/f'upload_{i+1:02d}';folder.mkdir()
        p=folder/Path(u.name).name;p.write_bytes(u.getvalue());paths.append(p)
    return paths


def process(paths,mode='expanded_rules',allow_cloud=False,unit_override=None,demo_options=None,classroom=True):
    with st.status('正在识别与建模，请稍候…',expanded=True) as status:
        st.write('读取原图和尺寸依据，生成 IFC，并检查模型。')
        if allow_cloud:st.caption('先由 DeepSeek 查看原图、分析图层与符号，再由本地程序建模和导出；复杂图纸可能需要更长时间。')
        try:
            output=workspace_output_dir() if classroom else workspace_output_dir()/'development'
            run=run_batch(paths,output_root=output,mode=mode,allow_cloud=allow_cloud,unit_override=unit_override,demo_options=demo_options,classroom=classroom)
            manifest=read_json(run/'manifest.json')
            from bim_automodel.common import dump_json
            manifest['origin']='workspace' if classroom else 'development';dump_json(run/'manifest.json',manifest)
            failed=any(c['status']=='failed' for c in manifest['cases'])
            partial=any(c['status']=='partial' for c in manifest['cases'])
            status.update(label='部分图纸未完成，请查看结果' if failed else ('已生成可用模型，部分建筑对象未读取' if partial else '处理完成'),state='error' if failed else 'complete',expanded=False)
        except Exception as exc:
            status.update(label='处理未完成',state='error')
            st.error(f'图纸处理失败：{type(exc).__name__}: {exc}')
            return
    navigate('result',run);st.rerun()


def new_model():
    st.title('从一张图纸，开始建模')
    st.markdown('<p class="lead">导入 CAD 图纸，查看建筑和内部布置，导出 IFC 模型。</p>',unsafe_allow_html=True)
    from app.demo_case import ready_demo
    demo=ready_demo(workspace_output_dir())
    if demo:
        with st.container(border=True):
            st.subheader(demo['title'])
            st.caption('已完成前置识图、建筑复核和家具复核。直接查看已生成结果，无需重新解析或调用 API；模型仍保留待核对项与尺寸假定。')
            st.button('打开幼儿园演示模型',type='primary',on_click=navigate,args=('result',demo['run']),key='open_classroom_demo')
    steps(1)
    left,right=st.columns([1.75,1.05],gap='large')
    with left:
        st.subheader('导入图纸')
        uploads=st.file_uploader('选择图纸文件',type=['dxf','dwg','pdf','zip'],accept_multiple_files=True,label_visibility='collapsed',key='new_uploads')
        st.caption('支持 DXF、DWG、PDF 和多图 ZIP，单份最大 200MB。')
    with right:
        with st.container(key='upload-guide'):
            st.subheader('建模方式')
            engine=st.radio('建模方式',['本地快速建模','智能辅助'],label_visibility='collapsed',key='new_engine')
            configured=model_config().configured
            cloud=False
            if engine=='智能辅助':
                st.caption('DeepSeek 先看原图并分析图层、家具符号，再参与建模和复核；尺寸由本地程序计算。')
                st.caption('DeepSeek 已配置。' if configured else '在侧栏「DeepSeek 设置」填写自己的 API Key。')
                cloud=st.checkbox('允许将本次图纸发送给 DeepSeek',value=False,key='new_cloud')
                if cloud and not configured:st.info('尚未填写 Key，本次将使用本地建模。')
                elif not cloud:st.info('尚未允许发送图纸；点击开始将仅使用本地建模。')
            else:st.caption('无需 API Key，图纸在本机解析和建模。')
            capabilities=conversion_capabilities()
            st.caption('DWG 转换器已就绪。' if capabilities['available'] else 'DXF 可直接建模；DWG 需安装转换器。')
            with st.expander('单位与高度设置'):
                unit=st.selectbox('图纸单位',['自动（未声明时按毫米）','mm','cm','m'],key='new_units')
                demo_enabled=st.checkbox('缺少尺寸表时生成简化演示模型',value=True)
                demo_height=st.number_input('演示墙高（mm）',min_value=500,max_value=20000,value=3000,step=100)
                st.caption('优先使用源图尺寸；缺失单位默认毫米，缺失高度使用上方参数，并在结果中注明。')
            start=st.button('开始建模',type='primary',width='stretch',disabled=not uploads)
            st.caption('选择图纸后即可开始。' if not uploads else f'已选择 {len(uploads)} 份文件。')
            if start:
                process(uploaded_paths(uploads),mode='fusion' if cloud and configured else 'expanded_rules',allow_cloud=cloud and configured,
                    unit_override=None if unit.startswith('自动') else unit,demo_options={'enabled':demo_enabled,'wall_height_mm':demo_height})
    st.divider()
    with st.container(key='sample-action'):
        preview,copy=st.columns([1,1.55],gap='large',vertical_alignment='center')
        with preview:st.image(str(DEMO_ROOT/'preview.png'),width='stretch')
        with copy:
            st.subheader('用完整示例试一遍')
            st.write('社区服务中心 · 带家具与卫生间')
            metadata=read_json(DEMO_ROOT/'description.json')
            st.caption(f'24 × 16 米 · {metadata["source_room_labels"]} 个房间与交通空间 · {metadata["source_furniture_count"]} 个家具、洁具符号')
            st.caption('包含阅览、培训、会议、休息和接待区域，以及楼梯、屋顶、栏杆。合成 CAD 输入，点击后实时建模，无需 API Key。')
            a,b=st.columns(2)
            if a.button('体验完整示例',width='stretch',key='try_demo'):
                process([DEMO_SOURCE])
            b.download_button('下载示例图纸',DEMO_SOURCE.read_bytes(),file_name=DEMO_SOURCE.name,mime='application/dxf',width='stretch',key='download_demo')


def history():
    st.title('你的建模记录');st.caption('打开已处理的图纸，继续查看模型、核对信息或下载结果。')
    runs=stored_runs()
    if not runs:
        st.info('还没有建模记录。先上传图纸，或体验一份示例。')
        st.button('新建模型',type='primary',on_click=navigate,args=('new',));return
    query=st.text_input('搜索图纸或记录',placeholder='输入文件名或日期')
    filtered=[(p,m) for p,m in runs if query.casefold() in (p.name+' '+ ' '.join(case_title(c) for c in m['cases'])).casefold()]
    if not filtered:st.info('没有匹配的记录。');return
    labels={str(p):f'{m.get("created_at",p.name)[:19].replace("T"," ")} · {case_title(m["cases"][0])} · {sum(c["ifc_count"] for c in m["cases"])} 个构件' for p,m in filtered}
    chosen=st.selectbox('选择建模记录',list(labels),format_func=labels.get)
    if st.button('打开结果',type='primary'):navigate('result',chosen);st.rerun()
    st.subheader('最近记录')
    st.dataframe(pd.DataFrame([{'时间':m.get('created_at','')[:19].replace('T',' '),'图纸':case_title(m['cases'][0]),'文件数':len(m['cases']),
        '状态':'未完成' if any(c['status']=='failed' for c in m['cases']) else ('待补充' if any(c['unresolved_count'] for c in m['cases']) else '已生成'),'已生成构件':sum(c['ifc_count'] for c in m['cases']),'待补充':sum(c['unresolved_count'] for c in m['cases']),
        '建模方式':'智能辅助（状态见结果）' if m['mode']=='fusion' and m.get('allow_cloud') else '本地建模'} for _,m in filtered[:20]]),hide_index=True,width='stretch')


def help_page():
    st.title('用三步完成建模')
    st.caption('第一次使用，建议先在首页点「体验完整示例」。')
    steps(3)
    st.subheader('1. 导入图纸')
    st.write('上传 DXF、DWG、PDF，或用 ZIP 打包多份图纸。首页的完整示例包含房间、桌椅和卫生间，可直接体验，也可下载后自行导入。')
    st.subheader('2. 开始建模')
    st.write('默认使用本地快速建模，点击「开始建模」即可。需要智能辅助时，在左侧「DeepSeek 设置」填写自己的 Key，再选择智能辅助并勾选本次图纸发送许可。')
    st.subheader('3. 查看并下载')
    st.write('结果页默认显示内部剖切，方便查看室内布置；可切换完整模型或查看其他楼层。「内部布局」查看房间平面，「原始图纸」核对输入，「识别清单」查看建筑和家具。最后点击「下载 IFC 模型」。')
    st.download_button('下载完整示例 ZIP',sample_zip(),file_name='社区服务中心_带家具示例.zip',mime='application/zip')
    with st.expander('尺寸和支持范围'):
        st.write('支持常规墙、柱、梁、楼板、门窗，以及受支持的屋顶、楼梯、栏杆和家具符号。单位优先读原图，未声明时按毫米并注明。缺失的高度、推导结构和家具细部包含演示假定，保存在模型与识别说明中。')
        st.write('未知家具、部分普通线图和专有对象仍可能遗漏。轮廓参考模型会单独标明；IFC 检查通过不代表整图完整还原。需要调整参数或查看来源时，打开结果页底部的「识别说明与高级设置」。')
    with st.expander('多图和高级输入格式'):
        st.markdown((ROOT/'docs/input-format.md').read_text(encoding='utf-8'))
    st.button('去新建模型',type='primary',on_click=navigate,args=('new',))

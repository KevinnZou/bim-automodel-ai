from pathlib import Path
import tempfile
import pandas as pd
import streamlit as st
from bim_automodel.llm_config import model_config
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.dwg import conversion_capabilities
from app.ui import navigate,steps,stored_runs,case_title,sample_zip,read_json


def uploaded_paths(uploads,prefix='cad_upload_'):
    root=Path(tempfile.mkdtemp(prefix=prefix));paths=[]
    for i,u in enumerate(uploads):
        folder=root/f'upload_{i+1:02d}';folder.mkdir()
        p=folder/Path(u.name).name;p.write_bytes(u.getvalue());paths.append(p)
    return paths


def process(paths,mode='expanded_rules',allow_cloud=False,unit_override=None,demo_options=None,classroom=True):
    with st.status('正在识别与建模，请稍候…',expanded=True) as status:
        st.write('读取原图和尺寸依据，生成 IFC，并检查模型。')
        if allow_cloud:st.caption('本次会调用 DeepSeek；复杂图纸可能需要更长时间。')
        try:
            run=run_batch(paths,mode=mode,allow_cloud=allow_cloud,unit_override=unit_override,demo_options=demo_options,classroom=classroom)
            manifest=read_json(run/'manifest.json')
            failed=any(c['status']=='failed' for c in manifest['cases'])
            status.update(label='部分图纸未完成，请查看结果' if failed else '处理完成',state='error' if failed else 'complete',expanded=False)
        except Exception as exc:
            status.update(label='处理未完成',state='error')
            st.error(f'图纸处理失败：{type(exc).__name__}: {exc}')
            return
    navigate('result',run);st.rerun()


def new_model():
    st.title('从一张图纸，开始建模')
    st.markdown('<p class="lead">上传图纸，自动识别构件并生成可查看、可下载的 IFC 模型。</p>',unsafe_allow_html=True)
    steps(1)
    left,right=st.columns([1.75,1.05],gap='large')
    with left:
        st.subheader('上传图纸')
        uploads=st.file_uploader('选择图纸文件',type=['dxf','dwg','pdf','zip'],accept_multiple_files=True,label_visibility='collapsed',key='new_uploads')
        st.caption('单份文件最大 200MB。可直接上传 PDF，或用 ZIP 打包多份图纸。')
        with st.container(key='sample-action'):
            a,b=st.columns([1,2.4],vertical_alignment='center')
            if a.button('体验示例',width='stretch'):
                process([ROOT/'data/course_dev/course_01_lines/case.yaml'])
            b.caption('还没有图纸？用合成示例体验完整流程，无需调用大模型。')
            if st.button('体验内部布局示例',width='stretch'):
                process([ROOT/'data/interior_dev/基础内部布局.dxf'])
            if st.button('体验桌椅布置示例',width='stretch'):
                process([ROOT/'data/furniture_dev/基础桌椅布置.dxf'])
    with right:
        with st.container(key='upload-guide'):
            st.subheader('开始前，了解这三件事')
            capabilities=conversion_capabilities()
            dwg_copy='本机已就绪，上传后自动在本地转为 DXF；转换警告会保留。' if capabilities['available'] else '本机尚无转换器。可安装 ODA / LibreDWG，或先在 CAD 中另存为 DXF。'
            formats=[('DXF 可以直接上传','推荐格式。保留原图单位、构件编号与尺寸信息。'),
                ('DWG 自动转换已就绪' if capabilities['available'] else 'DWG 需要本机转换器',dwg_copy),
                ('PDF 与多图 ZIP 可直接上传','PDF 优先读取矢量线条；扫描页按可见线条生成参考模型。无标定时采用明确的比例假定。ZIP 内多份图纸分别处理。')]
            st.html(''.join(f'<div class="format-row"><span class="num">{i}</span><div><strong>{title}</strong><p>{copy}</p></div></div>' for i,(title,copy) in enumerate(formats,1)))
            st.divider();st.subheader('建模方式')
            engine=st.radio('建模方式',['智能辅助','本地快速建模'],label_visibility='collapsed',key='new_engine')
            cloud=False
            if engine=='智能辅助':
                st.caption('DeepSeek 辅助理解图纸，本地程序计算尺寸。')
                configured=model_config().configured
                st.caption('DeepSeek 已配置。' if configured else '可在侧栏「DeepSeek 设置」填入自己的 Key；未配置时继续本地建模。')
                cloud=st.checkbox('允许将本次图纸发送给 DeepSeek',value=False,key='new_cloud')
                if cloud and not configured:st.info('尚未填写 Key，本次将使用本地建模。')
            else:
                configured=True
                st.caption('直接使用本地识别算法，不发送图纸。适合规范图纸和示例。')
            with st.expander('更多设置'):
                unit=st.selectbox('图纸单位',['自动（未声明时按毫米）','mm','cm','m'],key='new_units')
                st.caption('优先读取图纸声明；未声明时默认按毫米，并标明假定。比例不对时可改选厘米或米重新处理。')
                demo_enabled=st.checkbox('缺少尺寸表时生成简化演示模型',value=True)
                demo_height=st.number_input('演示墙高（mm）',min_value=500,max_value=20000,value=3000,step=100)
                st.caption('平面轮廓取自建筑图层，缺失的高度使用上方参数，并在结果和 IFC 中注明。图幅分别建模。')
    enabled=bool(uploads)
    with st.container(key='start-action'):
        a,b=st.columns([1,2.6],vertical_alignment='center')
        start=a.button('开始建模',type='primary',width='stretch',disabled=not enabled)
        b.caption('请先上传一份图纸，或选择示例体验。' if not uploads else
            ('将使用本地建模，可直接开始；勾选许可后才调用 DeepSeek。' if engine=='智能辅助' and not cloud else f'已选择 {len(uploads)} 份文件，准备开始。'))
        if start:process(uploaded_paths(uploads),mode='fusion' if engine=='智能辅助' else 'expanded_rules',allow_cloud=cloud and configured,unit_override=None if unit.startswith('自动') else unit,
            demo_options={'enabled':demo_enabled,'wall_height_mm':demo_height})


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
        '建模方式':'智能辅助' if m['mode']=='fusion' else '本地建模'} for _,m in filtered[:20]]),hide_index=True,width='stretch')


def help_page():
    st.title('用三步完成建模');st.caption('建议先体验示例，熟悉结果页后再上传自己的图纸。')
    steps(3)
    st.subheader('1. 上传图纸')
    st.write('推荐上传单位明确的 DXF。平面图和尺寸表分开时，把它们和 case.yaml 清单放进同一个 ZIP。DWG 会由本机 ODA 或 LibreDWG 转换器转换；也可以先另存为 DXF。')
    st.subheader('2. 选择建模方式')
    st.write('智能辅助会让 DeepSeek 查看图纸预览、文字和候选图元，并调用局部检查工具；首次运行需要勾选发送许可。本地快速建模不调用模型。示例体验采用本地方式。')
    st.subheader('3. 查看并下载')
    st.write('拖动三维模型旋转，勾选右侧类别控制显示。下载 IFC 后可在 BIM 软件中打开。遇到待补充项，展开列表查看原因和原始尺寸依据。')
    st.write('识别到闭合空间时，结果页会显示“内部布局”：可切换楼层、定位房间、查看平面与单层剖切。房间名称取自原图，门与空间关系、空间对象随 IFC 一起导出。')
    st.write('家具会在“家具清单”单独列出，并叠加到平面和三维剖切中。平面位置来自 CAD；桌椅柜等使用简化三维模板，智能推断的类型会注明需核对。可在首页体验桌椅布置示例。')
    st.write('“查模与定位”支持提问查数量、房间净面积和位置。点击查询清单中的一行，或搜索选择对象，即可联动查看原图与局部三维。原图中的绿色标记也可点击定位；“查看尺寸与来源”保留原图元和假定依据。')
    st.download_button('下载可运行的示例 ZIP',sample_zip(),file_name='基础建筑示例.zip',mime='application/zip')
    with st.expander('多图与 PDF 格式说明'):
        st.markdown((ROOT/'docs/input-format.md').read_text())
    with st.expander('当前支持范围'):
        st.write('支持墙、柱、梁、楼板、门、窗六类，尺寸来自几何、可解析标注表或受支持的源对象字段。已核验的天正 AC1018/v5、AC1024/v6 对象提供实验读取，并保留遗漏清单；块内构件按源变换恢复，可通过重复柱网及相邻楼层匹配对齐多个平面图，层间高度缺失时使用明确的演示参数。未标定或扫描 PDF 可输出轮廓参考模型，尚不保证建筑类别与实测尺寸；任意曲面和所有版本的自定义对象暂不支持。')
        st.write('IFC 检查通过代表文件和基本属性可用，仍需核对识别结果及原图尺寸。')
        st.write('普通建筑图缺少尺寸表时，可用建筑图层的直线多边形轮廓生成简化演示模型，支持 L 形及内孔；高度是可调整的演示参数。普通图幅独立建模，受支持的天正源对象可依据重复柱网对齐多层。门窗仅在有可用源轮廓和宿主墙时生成。')
        st.write('内部空间根据墙柱围合推导，低隔断和共享开放区不会自动加墙。“上空”和室外标注区域排除。家具支持图块名称、家具图层中的闭合符号和类型复核；匿名符号可能保留待确认，复杂自定义图块仍可能遗漏。楼梯、精细装修及房间净高尚未完整识别。空间数量不是识别准确率。')
    st.button('去新建模型',type='primary',on_click=navigate,args=('new',))

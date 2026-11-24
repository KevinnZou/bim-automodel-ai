"""Small single-machine course demo. Recognition lives in bim_automodel."""
from __future__ import annotations
import io
import json
from pathlib import Path
import tempfile
import zipfile
import pandas as pd
import streamlit as st
from bim_automodel.pipeline import ROOT, run_batch
from bim_automodel.evaluation import evaluate_run
from bim_automodel.validation import mesh_figure
from bim_automodel.ingestion import discover_inputs

st.set_page_config(page_title='CAD 自动翻模 · 课程原型', page_icon='🏗', layout='wide')
st.title('CAD 施工图自动翻模')
st.caption('课程原型 · DXF → 构件与尺寸依据 → IFC → 校验与评测')

with st.sidebar:
    st.header('输入与运行')
    source_mode=st.radio('图纸来源',['合成测试样例','施工图风格样例','AI推理测试样例','工具调用与双线墙样例','压力测试场景','上传图纸'])
    paths=[]
    if source_mode!='上传图纸':
        st.info('合成图用于开发与演示，不计作真实工程案例。')
        dataset={'合成测试样例':'synthetic_dev','施工图风格样例':'course_dev','AI推理测试样例':'ai_dev','工具调用与双线墙样例':'tool_dev','压力测试场景':'stress_dev'}[source_mode]
        samples=discover_inputs(ROOT/'data'/dataset)
        names=[p.parent.name for p in samples]
        selected=st.multiselect('选择样例',names,default=names)
        paths=[p for p in samples if p.parent.name in selected]
    else:
        uploads=st.file_uploader('上传一张或多张图纸',type=['dxf','dwg','pdf','zip'],accept_multiple_files=True)
        st.caption('多图案例请上传含 case.yaml 的 ZIP；矢量 PDF 需在清单中提供两点比例标定。DWG 需本机安装 ODA 转换器。')
    model_mode=st.radio('识别方案',['规则基线','扩展规则基线','仅图层基线','大模型辅助'])
    allow_cloud=False
    if model_mode=='大模型辅助':
        st.caption('模型可主动搜索原图文字、查看局部图形、调用本地检查，再提交构件关联方案；本地程序计算尺寸并生成 IFC。')
        st.caption('DeepSeek 官方接口使用 deepseek-flash。首次使用先检查连接，再用一张测试图运行。')
        allow_cloud=st.checkbox('允许发送本次图纸预览、候选图元及文字给配置的模型服务',value=False)
    units=st.selectbox('输入单位',['使用 DXF 声明','mm','cm','m'])
    if units!='使用 DXF 声明':st.caption('仅在已核实原图单位后覆盖；覆盖操作会记录到运行清单。')
    if st.button('开始处理',type='primary',width='stretch'):
        if source_mode=='上传图纸':
            paths=[]
            if uploads:
                temp=Path(tempfile.mkdtemp(prefix='cad_upload_'))
                for i,u in enumerate(uploads):
                    folder=temp/f'upload_{i+1:02d}'
                    folder.mkdir()
                    p=folder/Path(u.name).name
                    p.write_bytes(u.getvalue())
                    paths.append(p)
        if not paths:
            st.warning('请先选择或上传图纸。')
        else:
            with st.spinner('正在解析图纸、生成 IFC 并校验…'):
                try:
                    run=run_batch(paths,mode={'大模型辅助':'fusion','扩展规则基线':'expanded_rules','仅图层基线':'layer_baseline','规则基线':'rules'}[model_mode],
                                  allow_cloud=allow_cloud,unit_override=None if units=='使用 DXF 声明' else units)
                    st.session_state['active_run']=str(run)
                    st.session_state.pop('evaluation_path',None)
                except Exception as exc:
                    st.error(f'运行未完成：{type(exc).__name__}: {exc}')

runs=sorted([p for p in (ROOT/'outputs').glob('*') if (p/'manifest.json').exists()]
    +[p.parent for p in (ROOT/'outputs').glob('comparison_*/runs/*/manifest.json')],key=lambda p:p.name,reverse=True)
if not runs:
    st.info('选择左侧测试样例并点击“开始处理”。也可以上传支持的 DXF 图纸。')
    st.stop()
active=st.session_state.get('active_run',str(runs[0]))
run_name=st.selectbox('查看运行记录',[str(p) for p in runs],index=next((i for i,p in enumerate(runs) if str(p)==active),0),format_func=lambda p:Path(p).name)
run=Path(run_name)
manifest=json.loads((run/'manifest.json').read_text())
cases=manifest['cases']
if any(c['dataset_kind']=='synthetic_dev' for c in cases):st.info('当前包含合成开发图。结果仅用于管线测试与演示。')
columns=st.columns(4)
for col,label,value in zip(columns,['构件候选','已生成 IFC','未解决构件','批次用时'],
    [sum(c['predicted_count'] for c in cases),sum(c['ifc_count'] for c in cases),sum(c['unresolved_count'] for c in cases),f'{manifest.get("elapsed_seconds",0):.1f} 秒']):
    col.metric(label,value)
st.dataframe(pd.DataFrame([{k:c.get(k) for k in ('case_id','status','ifc_count','unresolved_count','llm_status','elapsed_seconds')} for c in cases]),hide_index=True,width='stretch')
case_id=st.selectbox('查看案例',[c['case_id'] for c in cases],key=f'case_{run.name}')
case=next(c for c in cases if c['case_id']==case_id)
folder=run/'cases'/case_id
if case['status']=='failed':
    st.error(case['error'])
else:
    if case['llm_status']!='success':
        llm=json.loads((folder/'llm_log.json').read_text())
        st.caption(f'大模型状态：{llm["status"]}。{llm.get("reason", "")}')
    if manifest.get('mode')=='fusion' and (folder/'llm_log.json').exists():
        with st.expander('大模型处理过程',expanded=False):
            model_log=json.loads((folder/'llm_log.json').read_text())
            st.write('调用模型：',model_log.get('model'),'；实际请求次数：',len(model_log.get('calls',[])))
            if (folder/'understanding_log.json').exists():
                understanding_log=json.loads((folder/'understanding_log.json').read_text())
                st.write('图纸与编号关联：',understanding_log['status'])
                st.write('候选处理建议：',understanding_log.get('decisions',{}))
                if understanding_log.get('reason'):st.caption(understanding_log['reason'])
                if understanding_log.get('repair'):
                    repair=understanding_log['repair']
                    st.write('按本地诊断复核：', '已采用修正' if repair.get('accepted') else '保留初始方案')
                    if 'resolved_before' in repair:
                        st.write(f'本地检查可建模构件：{repair["resolved_before"]} → {repair["resolved_after"]}')
                    st.json(repair,expanded=False)
                st.write('主动工具调用次数：',understanding_log.get('tool_call_count',0))
                for call in understanding_log.get('calls',[]):
                    for event in call.get('tool_events',[]):
                        st.write(f'第 {call["attempt"]} 次请求 · {event["name"]} · {event["status"]}')
                        st.json({'参数':event.get('arguments'),'结果':event.get('result')},expanded=False)
                        view_file=event.get('result',{}).get('image_file')
                        if view_file and (folder/view_file).is_file():st.image(str(folder/view_file),caption='模型主动查看的原图局部')
            st.caption('模型提出类别、编号关联和排除建议。尺寸读取、几何计算、IFC 导出和检查由本地程序完成。调用成功不等于全部识别正确。')
    view,plan,evidence,validation,downloads=st.tabs(['三维模型','图纸与识别','尺寸依据','校验报告','下载结果'])
    predictions=json.loads((folder/'predictions.json').read_text())
    with view:
        st.caption('以下网格从导出的 IFC 重新读取，单位为米；可拖动旋转、使用工具栏缩放，点击图例控制显示。')
        meshes=json.loads((folder/'meshes.json').read_text())
        selected_categories=st.multiselect('显示构件类别',sorted({m['category'] for m in meshes}),default=sorted({m['category'] for m in meshes}),key=f'categories_{run.name}_{case_id}')
        if meshes:st.plotly_chart(mesh_figure(meshes,selected_categories),width='stretch',config={'scrollZoom':False,'displaylogo':False})
        else:st.warning('本案例没有可生成几何的构件，详见未解决记录。')
    with plan:
        st.image(str(folder/'plan.png'),caption='根据解析图元生成的预览；不是参考答案示意图。',width='stretch')
        st.dataframe(pd.DataFrame([{k:p.get(k) for k in ('label','category','geometry_status','length_mm','width_mm','height_mm','z_mm','warnings')} for p in predictions]),hide_index=True,width='stretch')
    with evidence:
        if (folder/'understanding_log.json').exists():
            interpretation=json.loads((folder/'understanding_log.json').read_text())
            st.caption(f'前置图纸理解：{interpretation["status"]}')
            if (folder/'understanding_plan.json').exists():
                with st.expander('查看模型的图元与编号关联依据'):
                    st.json(json.loads((folder/'understanding_plan.json').read_text()))
        if predictions:
            component_labels={p['component_id']:f'{p["label"]} · {p["category"]}' for p in predictions}
            chosen=st.selectbox('选择构件',list(component_labels),format_func=component_labels.get,key=f'component_{run.name}_{case_id}')
            p=next(p for p in predictions if p['component_id']==chosen)
            st.write(f'状态：{p["geometry_status"]} · 来源：{p["source_file"]} · 图元：{", ".join(p["source_entity_ids"])}')
            st.dataframe(pd.DataFrame(p['dimension_evidence']),hide_index=True,width='stretch')
            if p['warnings']:st.warning('；'.join(p['warnings']))
    with validation:
        v=json.loads((folder/'validation.json').read_text())
        st.success('IFC / 最小 IDS / 几何生成检查通过') if v['passed'] else st.warning('部分校验未通过，详见报告。')
        st.caption('IDS 检查基本属性与来源字段；识别准确率及工程正确性需另行核对。')
        st.json(v)
        st.download_button('下载 IDS HTML 报告',(folder/'ids_report.html').read_bytes(),file_name=f'{case_id}_ids.html',mime='text/html')
    with downloads:
        for filename,label in [('model.ifc','IFC 模型'),('predictions.csv','构件 CSV'),('predictions.json','构件 JSON'),('viewer.html','离线三维查看页'),('entities.csv','原始图元 CSV')]:
            st.download_button('下载'+label,(folder/filename).read_bytes(),file_name=f'{case_id}_{filename}',key=filename)
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
            for p in folder.rglob('*'):
                if p.is_file():archive.write(p,p.relative_to(folder))
        st.download_button('下载本案例完整结果包',buffer.getvalue(),file_name=f'{case_id}_results.zip',mime='application/zip')

st.divider()
st.subheader('独立参考与评测')
st.caption('预测与参考答案分开存放。评测使用同案例、同楼层、同类别的一对一空间匹配，同时报告尺寸误差及覆盖率。')
reference_uploads=st.file_uploader('上传独立参考 CSV 或 JSON',type=['csv','json'],accept_multiple_files=True,key='references')
a,b=st.columns(2)
if a.button('评测当前批次的合成样例'):
    refs=[ROOT/'data'/kind/c['case_id']/'reference.json' for c in cases for kind in ('synthetic_dev','course_dev','ai_dev','tool_dev','stress_dev') if c['dataset_kind'].startswith('synthetic')]
    refs=[r for r in refs if r.exists()]
    if not refs:st.warning('当前批次没有对应的合成样例参考。')
    else:
        st.session_state['evaluation_path']=str(evaluate_run(run,refs))
        st.session_state['evaluation_run']=str(run)
if b.button('使用上传参考评测'):
    if not reference_uploads:st.warning('请先上传参考文件。')
    else:
        try:
            temp=Path(tempfile.mkdtemp(prefix='cad_reference_'))
            refs=[]
            for i,u in enumerate(reference_uploads):
                p=temp/f'{i}_{Path(u.name).name}';p.write_bytes(u.getvalue());refs.append(p)
            st.session_state['evaluation_path']=str(evaluate_run(run,refs))
            st.session_state['evaluation_run']=str(run)
        except Exception as exc:st.error(f'参考数据无法评测：{exc}')
eval_path=st.session_state.get('evaluation_path') if st.session_state.get('evaluation_run')==str(run) else None
if not eval_path:
    available=sorted(run.glob('evaluation*/metrics.csv'))
    eval_path=str(available[-1].parent) if available else None
if eval_path:
    ev=Path(eval_path)
    st.dataframe(pd.read_csv(ev/'metrics.csv'),hide_index=True,width='stretch')
    st.markdown((ev/'report.md').read_text())
    st.download_button('下载评测 CSV',(ev/'metrics.csv').read_bytes(),file_name='evaluation_metrics.csv')
    st.download_button('下载失败记录 CSV',(ev/'failures.csv').read_bytes(),file_name='failures.csv')

if eval_path:
    failure_path=Path(eval_path)/'failures.json'
    failures=json.loads(failure_path.read_text()) if failure_path.exists() else []
    st.subheader('实际问题记录与截图')
    if failures:
        labels={f['failure_id']:f"{f['failure_id']} · {f['case_id']} · {f['failure_type']}" for f in failures}
        selected_failure=st.selectbox('选择问题记录',list(labels),format_func=labels.get,
                                    key=f'failures_{Path(eval_path).name}_{run.name}')
        failure=next(f for f in failures if f['failure_id']==selected_failure)
        if failure['screenshot_path']:st.image(str(run/failure['screenshot_path']),width='stretch')
        a,b=st.columns(2)
        with a:
            st.caption('原始预测');st.json(failure['raw_prediction'])
        with b:
            st.caption('独立参考');st.json(failure['ground_truth'])
        st.write(failure['root_cause'])
        st.write(failure['improvement'])
    else:st.info('本次没有检测到构件问题。校验失败仍需另看校验报告。')

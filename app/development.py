from pathlib import Path
import tempfile
import pandas as pd
import streamlit as st
from bim_automodel.pipeline import ROOT
from bim_automodel.ingestion import discover_inputs
from bim_automodel.evaluation import evaluate_run
from app.ui import DATASETS,navigate,read_json,stored_runs
from app.workspace import process,uploaded_paths


def human_baseline(run,manifest):
    from bim_automodel.human import start_session,stop_session,sessions
    import io
    directory=ROOT/'data/human_sessions'
    with st.expander('人工翻模计时与成本对照'):
        st.caption('由实际操作者开始/停止计时；建对、出错数量需独立核对后填写。空值表示未知。人力为人民币假定单价，API 费用为美元估算，分别保留。')
        selected=st.selectbox('人工对照案例',[c['case_id'] for c in manifest['cases']],key='human_case')
        case=next(c for c in manifest['cases'] if c['case_id']==selected)
        operator=st.text_input('操作者',key='human_operator')
        scope=st.text_input('实际工作范围',placeholder='例如：首层墙、柱、门窗翻模',key='human_scope')
        rate=st.number_input('人工时薪假定（元/小时，可留空）',min_value=0.,value=None,key='human_rate')
        if st.button('开始人工计时',disabled=not operator.strip()):
            row=start_session(directory,selected,operator,scope,rate,case.get('input_sha256'),manifest['run_id'])
            st.success(f'计时已开始：{row["session_id"]}。实际工作完成后再停止。')
        records=sessions(directory)
        records=[r for r in records if r['case_id']==selected and (not r.get('input_sha256') or r['input_sha256']==case.get('input_sha256'))]
        active=[r for r in records if not r.get('end_time')]
        if active:
            chosen=st.selectbox('正在计时的记录',[r['session_id'] for r in active],format_func=lambda value:next(f'{r["operator"]} · {r["scope"]} · {r["start_time"]}' for r in active if r['session_id']==value))
            a,b=st.columns(2)
            correct=a.number_input('独立核对的正确构件数',min_value=0,value=None,step=1)
            incorrect=b.number_input('独立核对的错误构件数',min_value=0,value=None,step=1)
            if st.button('停止所选计时'):
                stop_session(directory,chosen,correct,incorrect);st.rerun()
        if records:
            st.dataframe(pd.DataFrame(records),hide_index=True,width='stretch')
            data=pd.DataFrame(records).to_csv(index=False).encode('utf-8-sig')
            st.download_button('下载实际人工记录 CSV',data,file_name='human_time_cost.csv')
        cost=run/'time_cost.csv'
        if cost.exists():
            st.caption('本批次机器耗时与实际 API 用量；价格为可追溯估算，正式费用以服务商账单为准。')
            st.dataframe(pd.read_csv(cost),hide_index=True,width='stretch')
            st.download_button('下载机器耗时与 API 成本 CSV',cost.read_bytes(),file_name='machine_time_cost.csv')


def evaluation(run,manifest):
    st.subheader('独立参考与评测')
    st.caption('此处用于课程实验：参考答案独立存放，合成样例不能计作真实工程案例。')
    uploads=st.file_uploader('上传独立参考 CSV 或 JSON',type=['csv','json'],accept_multiple_files=True,key='references')
    a,b=st.columns(2)
    if a.button('评测当前批次的合成样例'):
        refs=[ROOT/'data'/kind/c['case_id']/'reference.json' for c in manifest['cases'] for kind in DATASETS.values() if c['dataset_kind'].startswith('synthetic')]
        refs=[r for r in refs if r.exists()]
        if refs:
            st.session_state.evaluation_path=str(evaluate_run(run,refs));st.session_state.evaluation_run=str(run)
        else:st.warning('当前批次没有对应的合成参考。')
    if b.button('使用上传参考评测'):
        if not uploads:st.warning('请先上传参考文件。')
        else:
            try:
                temp=Path(tempfile.mkdtemp(prefix='cad_reference_'));refs=[]
                for i,u in enumerate(uploads):
                    p=temp/f'{i}_{Path(u.name).name}';p.write_bytes(u.getvalue());refs.append(p)
                st.session_state.evaluation_path=str(evaluate_run(run,refs));st.session_state.evaluation_run=str(run)
            except Exception as exc:st.error(f'参考数据无法评测：{exc}')
    ev=st.session_state.get('evaluation_path') if st.session_state.get('evaluation_run')==str(run) else None
    if not ev:
        available=sorted(run.glob('evaluation*/metrics.csv'));ev=str(available[-1].parent) if available else None
    if not ev:return
    ev=Path(ev)
    st.dataframe(pd.read_csv(ev/'metrics.csv'),hide_index=True,width='stretch')
    with st.expander('完整评测报告'):st.markdown((ev/'report.md').read_text(encoding='utf-8'))
    st.download_button('下载评测 CSV',(ev/'metrics.csv').read_bytes(),file_name='evaluation_metrics.csv')
    if (ev/'component_comparison.csv').is_file():st.download_button('下载预测与真值对照 CSV',(ev/'component_comparison.csv').read_bytes(),file_name='component_comparison.csv')
    st.download_button('下载失败记录 CSV',(ev/'failures.csv').read_bytes(),file_name='failures.csv')
    failures=read_json(ev/'failures.json') if (ev/'failures.json').is_file() else []
    if failures:
        idx=st.selectbox('选择问题记录',range(len(failures)),format_func=lambda i:f'{failures[i]["failure_id"]} · {failures[i]["case_id"]} · {failures[i]["failure_type"]}')
        failure=failures[idx]
        if failure.get('screenshot_path'):st.image(str(run/failure['screenshot_path']),width='stretch')
        a,b=st.columns(2)
        with a:st.caption('原始预测');st.json(failure['raw_prediction'])
        with b:st.caption('独立参考');st.json(failure['ground_truth'])
        st.write(failure['root_cause']);st.write(failure['improvement'])
    else:st.caption('本次评测没有检测到构件问题；模型文件校验请在结果页核对。')


def development():
    st.title('开发与评测');st.caption('算法对照、批量样例和课程评测集中在这里。日常使用请到“新建模型”。')
    with st.expander('运行开发批次',expanded=True):
        left,right=st.columns([1.5,1],gap='large')
        with left:
            source=st.selectbox('图纸来源',[*DATASETS,'上传图纸'])
            paths=[];uploads=[]
            if source!='上传图纸':
                samples=discover_inputs(ROOT/'data'/DATASETS[source]);names=[p.parent.name for p in samples]
                selected=st.multiselect('选择样例',names,default=names)
                paths=[p for p in samples if p.parent.name in selected]
            else:uploads=st.file_uploader('上传开发图纸',type=['dxf','dwg','pdf','zip'],accept_multiple_files=True)
        with right:
            modes={'扩展规则基线':'expanded_rules','规则基线':'rules','仅图层基线':'layer_baseline','大模型辅助':'fusion'}
            mode=st.selectbox('识别方案',list(modes));cloud=False
            if mode=='大模型辅助':cloud=st.checkbox('允许发送本次图纸预览、候选图元及文字给配置的模型服务',value=False)
            units=st.selectbox('输入单位',['使用 DXF 声明','mm','cm','m'])
        if st.button('运行开发批次',type='primary'):
            if uploads:paths=uploaded_paths(uploads)
            if not paths:st.warning('请先选择样例或上传文件。')
            elif mode=='大模型辅助' and not cloud:st.warning('大模型方案需要勾选本次发送许可。')
            else:process(paths,mode=modes[mode],allow_cloud=cloud,unit_override=None if units=='使用 DXF 声明' else units,classroom=False)
    runs=stored_runs(include_development=True)
    if not runs:return
    values=[str(p) for p,_ in runs];active=st.session_state.get('active_run')
    chosen=st.selectbox('查看运行记录',values,index=values.index(active) if active in values else 0,format_func=lambda value:Path(value).name)
    run=Path(chosen);manifest=read_json(run/'manifest.json')
    st.dataframe(pd.DataFrame(manifest['cases'])[[k for k in ('case_id','status','ifc_count','unresolved_count','llm_status','elapsed_seconds') if k in manifest['cases'][0]]],hide_index=True,width='stretch')
    if st.button('打开模型结果'):navigate('result',run);st.rerun()
    with st.expander('运行配置与来源记录'):st.json(manifest,expanded=False)
    evaluation(run,manifest)
    human_baseline(run,manifest)

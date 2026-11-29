"""Query actual results and inspect the same object in source CAD and IFC views."""
import json
from pathlib import Path
import pandas as pd
import streamlit as st
from app.model_view import model_chart

from bim_automodel.inspection import LABELS,object_catalog,source_figure,model_focus_figure
from bim_automodel.model_query import ask_model


@st.cache_data(show_spinner=False,max_entries=3)
def source_data(path,stamp):return json.loads(Path(path).read_text(encoding='utf-8'))


def type_basis(item):
    basis=item.get('type_basis','')
    if basis=='source_name':return '原图名称'
    if basis.startswith('symbol_library'):return '符号库推断，需核对'
    if basis.startswith(('compound_layout','contextual_layout')):return '符号与布置推断，需核对'
    if basis.startswith('sanitary_geometry'):return '洁具轮廓特征推断，需核对'
    if basis.startswith('plan_symbol'):return '平面符号特征推断，需核对'
    if basis.startswith('llm'):return '智能推断，需核对'
    if item.get('furniture_kind')=='unknown':return '待确认'
    return '源图几何 / 关联记录'


def workbench(folder,components,meshes,layout,furniture,allow_cloud=False):
    catalog=object_catalog(components,layout,furniture)
    if not catalog:st.info('当前没有可查询的识别对象。');return
    prefix=f'workbench_{folder}';focus_key=prefix+'_object';history_key=prefix+'_queries';filter_key=prefix+'_category';search_key=prefix+'_search'
    if history_key not in st.session_state:
        records=[]
        for path in sorted((folder/'queries').glob('*/query.json'))[-8:]:
            try:
                record=json.loads(path.read_text(encoding='utf-8'))
                if 'result' in record and 'mode' in record:records.append(record)
            except (OSError,ValueError):continue
        st.session_state[history_key]=records
    history=st.session_state[history_key]
    if history and focus_key not in st.session_state:
        latest_focus=history[-1]['result'].get('focus_id')
        if latest_focus in catalog:st.session_state[focus_key]=latest_focus
    st.write('输入问题查数量和位置，或从清单选中对象，对照原图与三维模型。')
    cloud=st.checkbox('使用 DeepSeek 理解问题',value=allow_cloud,key=prefix+'_cloud')
    st.caption('智能查询会发送问题与当前图纸的房间名称；统计和尺寸查询由本地程序计算。关闭后可使用基础查询规则。')
    with st.form(prefix+'_form'):
        question=st.text_input('向模型提问',placeholder='例如：多功能厅有多少把椅子？其中待确认的有哪些？',key=prefix+'_question',max_chars=500)
        submitted=st.form_submit_button('查询并定位',type='primary')
    if submitted and question.strip():
        previous=next((q['plan'] for q in reversed(history) if q.get('plan')),None)
        with st.spinner('正在查询当前模型…'):reply=ask_model(question,catalog,layout,folder,cloud,previous)
        history.append(reply);del history[:-8]
        focus=reply['result'].get('focus_id')
        if focus in catalog:st.session_state[prefix+'_pending']=focus
    if history:
        last=history[-1]
        with st.chat_message('assistant'):
            st.caption('你：'+last['question']);st.write(last['result']['answer'])
            if last.get('fallback'):st.caption(last['fallback'])
            st.caption('DeepSeek 理解问题 · 本地计算结果' if last['mode']=='deepseek_intent_local_calculation' else '本地查询 · 未采用模型回答')
        ids=last['result']['object_ids'];rows=[]
        for cid in ids[:200]:
            item=catalog[cid];rows.append({'对象':item['label'],'类别':LABELS[item['category']],'楼层':item['storey_id'],
                '空间':item.get('space_name') or (item['label'] if item['category']=='space' else '—'),'类型依据':type_basis(item)})
        if rows:
            st.caption('点击查询清单中的一行，联动定位下方原图和三维模型。')
            selected=st.dataframe(pd.DataFrame(rows),hide_index=True,width='stretch',on_select='rerun',selection_mode='single-row',key=prefix+'_table_'+last['query_id'])
            picks=selected.get('selection',{}).get('rows',[])
            token=(last['query_id'],tuple(picks))
            if picks and token!=st.session_state.get(prefix+'_last_row'):
                st.session_state[prefix+'_pending']=ids[picks[0]];st.session_state[prefix+'_last_row']=token
            if len(ids)>200:st.caption(f'共 {len(ids)} 个匹配对象，清单先展示 200 个；完整对象仍可在下方搜索定位。')
        with st.expander('查询依据与记录'):
            st.json({k:last.get(k) for k in ('query_id','mode','read_only','plan','result')},expanded=False)
            if len(history)>1:
                for entry in history[:-1]:st.caption(entry['question']+' → '+entry['result']['answer'])
            st.download_button('下载本次查询记录',json.dumps(last,ensure_ascii=False,indent=2),file_name=last['query_id']+'.json',mime='application/json',key=prefix+'_download_query')
    pending=st.session_state.pop(prefix+'_pending',None)
    if pending in catalog:
        st.session_state[focus_key]=pending;st.session_state[filter_key]='all';st.session_state[search_key]=''
    st.divider()
    categories=['all',*dict.fromkeys(c['category'] for c in catalog.values())]
    category=st.selectbox('按类别筛选定位对象',categories,format_func=lambda x:'全部对象' if x=='all' else LABELS[x],key=filter_key)
    search=st.text_input('搜索定位对象',placeholder='输入名称、房间、楼层或 IFC GUID',key=search_key).strip().casefold()
    options=[key for key,c in catalog.items() if (category=='all' or c['category']==category) and (not search or search in
        ' '.join(str(c.get(k) or '') for k in ('label','storey_id','space_name','source_name','component_id','ifc_guid')).casefold())]
    if not options:st.info('没有匹配对象，可清空搜索或切换类别。');return
    if st.session_state.get(focus_key) not in options:st.session_state[focus_key]=options[0]
    cid=st.selectbox('定位对象',options,format_func=lambda key:f'{catalog[key]["label"]} · {LABELS[catalog[key]["category"]]} · {catalog[key]["storey_id"]}'+
        (' · '+catalog[key]['space_name'] if catalog[key].get('space_name') else ''),key=focus_key)
    item=catalog[cid]
    st.markdown(f'**当前对象：{item["label"]}** · {item["storey_id"]} · {type_basis(item)}')
    with st.expander('查看尺寸与来源'):
        st.caption(f'源文件：{item.get("source_file","未记录")} · IFC GUID：{item.get("ifc_guid") or "尚未生成"}')
        fields=[('length_mm','平面长'),('width_mm','平面宽'),('height_mm','高度')]
        rows=[]
        for field,label in fields:
            evidence=[e for e in item.get('dimension_evidence',[]) if e['field']==field]
            assumed=field=='height_mm' and (item['category'] in ('space','furniture') or any(e['source_type']=='DEMO_PARAMETER' for e in evidence))
            rows.append({'尺寸':label,'数值（mm）':item.get(field),'依据':'演示参数 / 近似值，未核实' if assumed else ('源图几何包络' if field!='height_mm' else ('源对象 / 尺寸标注' if evidence else '未确认'))})
        st.dataframe(pd.DataFrame(rows),hide_index=True,width='stretch')
        st.json({'source_entity_ids':item.get('source_entity_ids',[]),'source_entity_paths':item.get('source_entity_paths',[]),
            'dimension_evidence':item.get('dimension_evidence',[]),'library_evidence':item.get('library_evidence'),
            'modeling_assumptions':item.get('modeling_assumptions',[]),'warnings':item.get('warnings',[])},expanded=False)
    if not item.get('footprint_mm'):st.info('该候选尚无可定位轮廓，保留识别记录供核对。');return
    view,source=st.tabs(['三维定位','原图定位'])
    with view:
        fig=model_focus_figure(meshes,catalog,item)
        model_chart(fig,key=prefix+'_model')
        st.caption('左键拖动旋转 · 右键或 Ctrl＋左键拖动平移 · 滚轮缩放 · 工具栏复位。橙色为选中对象，周边构件透明显示；局部剖切不改变 IFC。')
    with source:
        path=folder/'entities.json'
        if path.is_file():
            drawing=source_data(str(path),path.stat().st_mtime_ns);metadata=drawing.get('architectural_demo')
            fig,evidence=source_figure(drawing,item,metadata,catalog)
            event=st.plotly_chart(fig,width='stretch',key=prefix+'_source_'+cid,config={'displaylogo':False,'scrollZoom':True},on_select='rerun',selection_mode='points')
            picks=event.get('selection',{}).get('points',[])
            picked=next((p.get('customdata',[None])[0] for p in picks if p.get('customdata') and p['customdata'][0] in catalog),None)
            if picked and picked!=cid:st.session_state[prefix+'_pending']=picked;st.rerun()
            st.caption('橙色为来源图元，绿色虚线为模型包络。点击绿色标记可切换对象；空间边界由源墙柱围合推导。')
            if evidence['native_recovery']:st.caption('包含从 DWG 实验恢复的天正源对象线条，需与支持天正的 CAD 核对。')
            if not evidence['matched_source_paths']:st.warning('没有找到可绘制的对应源线条；仅显示模型包络，请核对来源记录。')
            with st.expander('图纸坐标与模型对齐依据'):st.json(evidence,expanded=False)
        else:st.info('这条历史记录没有源图元数据，请重新建模后查看。')
    if item['category']=='space':st.caption(f'净平面面积 {item["area_m2"]:.2f} m²；空间体量高度尚未核实。')
    elif item['category']=='furniture':st.caption('家具平面包络来自 CAD，高度与细部造型为演示模板。')

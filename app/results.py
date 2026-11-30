from collections import Counter
from pathlib import Path
import pandas as pd
import streamlit as st
from app.model_view import model_chart
from bim_automodel.validation import mesh_figure
from app.ui import LABELS,navigate,steps,case_title,read_json,zipped_folder

WARNINGS={'NO_SUPPORTED_DIMENSION_SCHEDULE':'未找到可关联的尺寸表','SCHEDULE_GEOMETRY_MISMATCH':'图形尺寸与尺寸表不一致','CATEGORY_CONFLICT':'图层与尺寸表类别冲突','HOST_WALL_MISSING_OR_AMBIGUOUS':'门窗所属墙未确定','PARALLEL_PAIR_WALL_SOURCE_REQUIRED':'双线候选缺少墙体来源依据','UNSUPPORTED_NON_RECTANGULAR_OR_CURVED_FOOTPRINT':'暂不支持该异形或曲线轮廓'}
WARNINGS.update(DEMO_VERTICAL_DIMENSIONS='高度与底标高使用演示参数',DEMO_OPEN_OUTLINE_CLOSED='开放轮廓按演示规则补闭合，需核对')
WARNINGS.update(CUSTOM_OBJECT_ADAPTER_REQUIRES_REVIEW='天正对象通过实验适配器读取，需与原 CAD 核对',
    CUSTOM_OPENING_FAMILY_UNKNOWN='原门窗对象没有可识别的类型名称',STOREY_ELEVATION_ASSUMED='楼层间高程使用演示层高',
    SEMANTIC_REVIEW_UNCERTAIN='智能复核建议进一步核对源图')
WARNINGS['AI_SOURCE_ROLE_REQUIRES_REVIEW']='源图分类由 AI 推断，需核对'


def warning_text(values):
    return '；'.join(WARNINGS.get(v,v) for v in values) or '请核对原图中的类别与完整尺寸'


def interior_view(folder,predictions,meshes,layout,visible,furniture=None):
    from bim_automodel.interior import plan_figure,clip_storey_meshes
    predictions=[*predictions,*(furniture or {}).get('items',[])]
    levels=[s for s in layout['storeys'] if s['space_count']]
    sid=st.selectbox('查看楼层',[s['storey_id'] for s in levels],key=f'interior_level_{folder}')
    spaces=[s for s in layout['spaces'] if s['storey_id']==sid]
    named=sum(bool(s['source_names']) for s in spaces)
    connections=[d for d in layout['door_connections'] if d['storey_id']==sid and d['status']=='two_spaces']
    st.caption(f'{len(spaces)} 个闭合空间 · {named} 个有原图名称 · {len(connections)} 樘门已关联两侧空间')
    selected=st.selectbox('定位空间',['all',*[s['space_id'] for s in spaces]],
        format_func=lambda value:'查看整层' if value=='all' else next(f'{s["name"]} · {s["area_m2"]:.1f} m² · {i+1:02}' for i,s in enumerate(spaces) if s['space_id']==value),
        key=f'interior_space_{folder}_{sid}')
    plane,cut=st.tabs(['平面布局','单层剖切'])
    with plane:
        names=st.checkbox('显示原图房间名称',value=True,key=f'interior_names_{folder}')
        fig=plan_figure(layout,[p for p in predictions if p['category']!='furniture' or 'furniture' in visible],sid,names,None if selected=='all' else selected)
        st.plotly_chart(fig,width='stretch',key=f'interior_plan_{folder}_{sid}',config={'displaylogo':False,'scrollZoom':True})
        st.caption('浅绿为交通空间，浅灰为房间，米色为设备空间；绿色菱形是门。可缩放查看，悬停核对名称与通行关系。')
    with cut:
        height=st.slider('剖切高度（mm）',min_value=800,max_value=3000,value=1400,step=100,key=f'interior_cut_{folder}')
        clipped=clip_storey_meshes(meshes,predictions,sid,height)
        fig=mesh_figure(clipped,visible)
        for trace in fig.data:
            category=trace.name;trace.name=LABELS.get(category,category)
            if category in ('door','window'):trace.opacity=.35
        fig.update_layout(height=460,showlegend=False,uirevision=f'interior-cut-{sid}',
            scene=dict(xaxis=dict(visible=False),yaxis=dict(visible=False),zaxis=dict(visible=False)))
        model_chart(fig,key=f'interior_cut_view_{folder}_{sid}')
        st.caption('左键拖动旋转 · 右键或 Ctrl＋左键拖动平移 · 滚轮缩放 · 工具栏复位。剖切仅影响显示，IFC 保留完整高度。')
    if selected!='all':
        space=next(s for s in spaces if s['space_id']==selected)
        st.write(f'**{space["name"]}** · 净平面面积 {space["area_m2"]:.1f} m² · 关联门 {len(space["door_ids"])} 樘')
        st.caption('原图名称：'+(' / '.join(space['source_names']) or '未找到名称，使用自动编号'))
        if len(space['source_names'])>1:st.info('这些标注位于同一闭合空间，保留为共享区域；没有自动添加分隔墙。')
    with st.expander('空间清单与识别范围'):
        st.dataframe(pd.DataFrame([{'空间':s['name'],'原图名称':' / '.join(s['source_names']) or '无',
            '净平面面积 (m²)':round(s['area_m2'],1),'关联门':len(s['door_ids']),'名称来源':'原图' if s['source_names'] else '自动编号'} for s in spaces]),hide_index=True,width='stretch')
        st.download_button('下载空间清单 CSV',(folder/'spaces.csv').read_bytes(),file_name=f'{folder.name}_空间.csv',mime='text/csv')
        st.download_button('下载门与空间关系 CSV',(folder/'door_spaces.csv').read_bytes(),file_name=f'{folder.name}_门与空间.csv',mime='text/csv')
        st.caption('仅识别源墙柱围合的基础空间；矮隔断不作为整间分隔墙。“上空”和室外标注区域排除。未命名空间可能是楼梯或管井，房间净高未核实。')
        if layout['summary']['unassociated_label_count']:st.caption(f'整份图另有 {layout["summary"]["unassociated_label_count"]} 条名称未关联到闭合空间，已保留在识别记录中。')


def furniture_view(folder,furniture):
    from bim_automodel.furniture import NAMES
    from app.model_workbench import type_basis
    items=furniture['items'];summary=furniture['summary']
    st.write(f'识别到 {summary["count"]} 个家具符号，其中 {summary["unclassified_count"]} 个类型待确认。')
    st.caption('平面位置和包络尺寸取自源图；桌面、椅座、支腿、靠背和高度使用简化模板，并非恢复了原家具的精细三维造型。')
    sid=st.selectbox('家具所在楼层',['全部楼层',*dict.fromkeys(i['storey_id'] for i in items)],key=f'furniture_floor_{folder}')
    filtered=[i for i in items if sid=='全部楼层' or i['storey_id']==sid]
    st.dataframe(pd.DataFrame([{'家具':i['label'],'类型':NAMES[i['furniture_kind']],'楼层':i['storey_id'],'空间':i.get('space_name') or '未关联',
        '类型依据':type_basis(i),
        '原图符号':i['source_name'],'平面长 (mm)':round(i['length_mm'],1),'平面宽 (mm)':round(i['width_mm'],1),
        '演示高度 (mm)':i['height_mm']} for i in filtered]),hide_index=True,width='stretch')
    st.download_button('下载家具清单 CSV',(folder/'furniture.csv').read_bytes(),file_name=f'{folder.name}_家具.csv',mime='text/csv')
    with st.expander('家具识别依据与遗漏'):
        st.image(str(folder/'furniture-symbols.png'),caption='从源图提取的家具符号分组；图中几何不由模型生成。')
        log=read_json(folder/'furniture_log.json')
        st.caption('家具类型智能复核已完成。' if log['status']=='success' else '本次保留本地识别结果；类型不明确的符号保持待确认。')
        if furniture.get('symbol_library'):
            library=furniture['symbol_library'];st.caption(f'符号库 {library["version"]} · 本地推断 {len(library["decisions"])} 个对象，类型仍需核对。')
            st.json({'library_version':library['version'],'inferred_counts':library['inferred_counts'],'policy':library['policy']},expanded=False)
        st.caption('闭合样条、椭圆和受支持的天正图块已纳入识别；开放曲线和未恢复图块的遗漏见下方记录。未确认类型的家具以通用占位体保留。')
        st.json({'summary':summary,'unsupported':furniture['unsupported'],'rejected':furniture['rejected']},expanded=False)


def result_details(folder,predictions,case,manifest):
    with st.expander('待补充信息',expanded=bool(case['unresolved_count'])):
        unresolved=[p for p in predictions if p['geometry_status']!='resolved']
        if unresolved:
            st.write('以下构件的类别或几何信息需要核对。类型不明但有可靠源几何的洞口已写入 IFC，不猜测它是门还是窗。')
            st.dataframe(pd.DataFrame([{'构件':p['label'],'类别':LABELS.get(p['category'],p['category']),'已写入 IFC':bool(p.get('ifc_guid')),'原因':warning_text(p['warnings'])} for p in unresolved]),hide_index=True,width='stretch')
        elif case.get('architectural_demo'):
            demo=case['architectural_demo']
            st.write(f'当前为简化演示模型；另有 {len(demo["rejected_source_entities"])} 条建筑源图元未建模。家具单独识别与统计；图框及其他图幅不作为建筑构件。门窗和复杂构造需继续核对。')
        else:st.write('当前图纸没有未解决项。仍建议与原图核对构件及尺寸。')
    with st.expander('尺寸与来源'):
        if predictions:
            lookup={p['component_id']:p for p in predictions}
            selected=st.selectbox('选择构件',list(lookup),format_func=lambda key:f'{lookup[key]["label"]} · {LABELS.get(lookup[key]["category"],"待确认")}',key=f'evidence_{folder}')
            p=lookup[selected]
            st.caption(f'来源：{p["source_file"]} · 原图元：{", ".join(p["source_entity_ids"])}')
            fields={'length_mm':'长度 (mm)','width_mm':'宽度 (mm)','height_mm':'高度 (mm)','z_mm':'底标高 (mm)'}
            st.dataframe(pd.DataFrame([{'尺寸':label,'数值':p.get(field)} for field,label in fields.items()]),hide_index=True,width='stretch')
            st.dataframe(pd.DataFrame(p['dimension_evidence']),hide_index=True,width='stretch')
        else:st.write('本图没有可识别的构件候选。')
    with st.expander('模型检查'):
        v=read_json(folder/'validation.json')
        if v['passed']:st.success('IFC 文件、基本属性和几何生成检查通过。')
        else:st.warning('部分模型检查未通过，请查看详细报告。')
        st.caption('文件检查与识别准确率分别核验；检查通过不代表工程正确性已确认。')
        with st.expander('查看详细检查数据'):st.json(v)
        st.download_button('下载检查报告',(folder/'ids_report.html').read_bytes(),file_name=f'{case["case_id"]}_检查报告.html',mime='text/html')
    with st.expander('智能处理记录'):
        log=read_json(folder/'llm_log.json')
        if not manifest.get('allow_cloud') or manifest['mode']!='fusion':
            st.write('本次使用本地建模，没有发送图纸或调用大模型。')
        else:
            st.write(f'模型：{log.get("model","未记录")} · 实际 API 请求：{len(log.get("calls",[]))} 次')
            if log['status']!='success' or any(v=='failed_or_partial' for v in log.get('stages',{}).values()):st.warning('部分智能处理未完成，已保留有效的识别与建模结果。')
            actions=log.get('effective_actions')
            if actions is not None:
                st.write(f'图纸范围判断 {len(actions.get("plan_decisions",[]))} 项 · 建筑类别采纳 {len(actions.get("building_category_changes",[]))} 处 · 家具类型采纳 {len(actions.get("furniture_type_changes",[]))} 处')
                st.caption(f'家具源图元组合采用 {actions.get("source_objects_adopted",0)} 个；楼层分组'+('已采用并通过本地配准' if actions.get('plan_grouping_applied') else '保留源图或本地配准结果')+'。这些数量是实际动作，不是准确率。')
                st.download_button('下载 AI 建模动作记录',__import__('json').dumps(actions,ensure_ascii=False,indent=2),file_name=f'{case["case_id"]}_AI建模动作.json',mime='application/json',key=f'ai_actions_{folder}')
            if (folder/'intake_log.json').exists():
                intake=read_json(folder/'intake_log.json')
                st.write('建模前图纸分析：'+('已完成' if intake['status']=='success' else '未完成，使用本地解析'))
                if intake.get('summary'):st.write(intake['summary'])
                st.caption(f'采用 {len(intake.get("applied",[]))} 组源图分类 · 主动查看源图 {intake.get("tool_call_count",0)} 次；采用分类仍需通过本地几何检查。')
                for concern in intake.get('concerns',[]):st.caption(concern)
                if intake.get('applied'):
                    with st.expander('查看采用的源图分类'):st.json(intake['applied'],expanded=False)
            if (folder/'understanding_log.json').exists():
                understanding=read_json(folder/'understanding_log.json')
                st.write(f'主动工具调用：{understanding.get("tool_call_count",0)} 次')
                repair=understanding.get('repair')
                if repair:
                    st.write('诊断修正：'+('已采用' if repair.get('accepted') else '保留初始方案'))
                    if 'resolved_before' in repair:st.caption(f'本地可建模构件：{repair["resolved_before"]} → {repair["resolved_after"]}')
                events=[(c,e) for c in understanding.get('calls',[]) for e in c.get('tool_events',[])]
                if events:
                    names={'inspect_layers':'查看图层','search_text':'搜索原图文字','inspect_candidate':'查询构件附近证据','view_region':'查看局部图纸','check_plan':'检查关联方案'}
                    idx=st.selectbox('查看一次工具操作',range(len(events)),format_func=lambda i:f'{i+1}. {names.get(events[i][1]["name"],events[i][1]["name"])} · {"成功" if events[i][1]["status"]=="success" else "未通过"}',key=f'tool_{folder}')
                    _,event=events[idx];view=event.get('result',{}).get('image_file')
                    if view and (folder/view).is_file():st.image(str(folder/view),caption='模型主动查看的原图局部')
                    st.json(event,expanded=False)
            st.caption('模型负责关联和判断，尺寸由本地程序依据源图计算；模型调用成功不等于识别完全正确。')
        with st.expander('原始调用日志'):st.json(log,expanded=False)


def conversion_details(folder):
    conversion=folder/'input'/'converted'/'conversion.json'
    if conversion.is_file():
        record=read_json(conversion)
        recovery=record.get('custom_object_recovery',{})
        if recovery.get('recovered_count'):
            with st.expander('DWG 自定义对象读取情况'):
                st.write(f'已从源 DWG 恢复 {recovery["recovered_count"]} 个对象；仍有 {recovery.get("unrecovered_count",0)} 个自定义对象未恢复，包含标注、图块及部分特殊构造。')
                st.caption('受支持的天正对象采用实验适配。梁板可按墙围合与相邻柱轴推导补全，截面和高程等假定会单独标记。源对象 JSON、字段偏移和遗漏清单均随完整结果下载。')
                st.json(recovery,expanded=False)
        elif record.get('skipped_custom_classes'):st.error('DWG 转换遗漏了自定义对象且未能恢复，当前模型不完整。请查看转换日志或使用天正导出标准 DXF。')
        elif record.get('warnings'):st.caption('DWG 转换日志已保留，可在完整结果中核对。')


def model_options(folder,case,manifest,run,selected,demo,native):
    if case.get('building_completion_summary',{}).get('count'):
        st.caption(f'已包含屋顶、楼梯、栏杆等扩展构件。其中 {case.get("inferred_component_count",0)} 个为推导或模板补全，源图依据与假定随 IFC 保存，仍需核对。')
    annotations=case.get('annotation_summary',{})
    if annotations.get('applied_field_count') or annotations.get('changed_floor_count'):
        st.caption(f'已用源标注更新 {annotations.get("applied_field_count",0)} 个尺寸字段、{annotations.get("changed_floor_count",0)} 个楼层高程。')
    if annotations.get('contextual_floor_count'):
        st.caption(f'{annotations["contextual_floor_count"]} 层高程通过跨图幅标高与空间上下文推断，显示单位和补高处理仍需核对。')
    if annotations.get('source_symbols_requiring_review'):
        st.caption(f'另读到 {annotations["source_symbols_requiring_review"]} 个源标高符号，单位与局部范围尚需核对，未强行替换层高。')
    if demo:
        completion_spans=demo.get('completion_spans',{})
        if not completion_spans and (folder/'building_completion.json').is_file():
            completion_spans=read_json(folder/'building_completion.json').get('completion_spans',{})
        completion_height=next((v['height_mm'] for v in completion_spans.values()),None)
        if native:
            st.info(f'当前范围：{demo["selected_region"]["label"]} · 墙、柱、门窗尺寸取自源对象。'+
                (f'梁与屋顶补全高度参考源墙高 {completion_height:g} mm，尚未核实为层高。' if completion_height is not None else
                 (('楼层标高与层高优先采用已关联源标注，剩余假定保存在结果中。' if any(l.get('height_verified') or l.get('elevation_verified') for l in demo['storeys']) else f'层间高度暂按 {demo["parameters"].get("storey_height_mm",demo["parameters"]["wall_height_mm"]):g} mm 演示，可在下方调整。') if demo.get('storeys') else '自定义对象适配结果仍需与原 CAD 核对。')))
            if demo.get('independent_buildings'):
                st.info('各建筑分别建模，同栋楼层按源柱网或墙体配准。重复楼层名的层序及未标注的层间高程属于待核实假定，原始图名保留在建模记录中。')
            elif demo.get('all_independent_plans'):
                st.info('原文件的独立图幅已分别建模；上方可切换预览和下载各自 IFC。各图幅保留原 CAD 位置，没有叠加成同一栋建筑。')
            elif demo.get('independent_plans'):
                st.info(f'原文件包含 {len(demo["available_regions"])} 张独立图幅，部分楼层标题重复。当前仅生成所选图幅；可在“切换建模范围与高度”中选择其他图幅，尚未自动合并为整栋建筑。')
            if completion_height is not None:
                st.caption(f'自动补全的梁和屋顶参考源墙高 {completion_height:g} mm 放置，尚未核实为建筑层高；源构件自身高度保留。')
        else:st.info(f'当前图幅：{demo["selected_region"]["label"]} · 平面轮廓来自 CAD · 墙高 {demo["parameters"]["wall_height_mm"]:g} mm 为演示参数，尚未核实。')
        with st.expander('切换建模范围与高度' if native else '调整演示高度或切换图幅'):
            regions={r['region_id']:r['label'] for r in demo['available_regions']}
            chosen=st.selectbox('选择建模图幅',list(regions),index=list(regions).index(demo['selected_region']['region_id']),format_func=regions.get)
            height=st.number_input('演示层间高度（mm）' if native else '演示墙高（mm）',min_value=500,max_value=20000,
                value=int(completion_height or demo['parameters'].get('storey_height_mm',demo['parameters']['wall_height_mm'])),step=100)
            st.caption('整栋模式用重复柱网匹配图幅；水平对齐依据和未核实的楼层高程会写入 IFC。构件自身高度保留源值。' if native else '各图幅独立建模。墙体轮廓补闭合、演示高度和未建模图元均保留记录；结果不代表完整施工 BIM。')
            if st.button('按当前范围重新建模' if native else '按当前图幅和高度重新建模',type='primary'):
                from app.workspace import process
                process([folder/'input'/case['source_file']],mode=manifest['mode'],allow_cloud=manifest['allow_cloud'],unit_override=manifest.get('unit_override'),
                    demo_options={**manifest.get('architectural_demo_options',{}),'region_id':chosen,('storey_height_mm' if native else 'wall_height_mm'):height})
        with st.expander('演示假定与未建模图元'):
            st.json(demo,expanded=False)
    if case.get('unit_assumptions'):
        with st.expander('调整图纸单位'):
            st.caption('重新处理会生成一条新记录，保留本次结果。')
            unit=st.selectbox('改用图纸单位',['自动（未声明时按毫米）','mm','cm','m'],key=f'rescale_{run.name}_{selected}')
            original=folder/'input'/case['source_file']
            if st.button('按所选单位重新处理',disabled=not original.is_file()):
                from app.workspace import process
                process([original],mode=manifest['mode'],allow_cloud=manifest['allow_cloud'],unit_override=None if unit.startswith('自动') else unit,demo_options={**manifest.get('architectural_demo_options',{}),**({'region_id':demo['selected_region']['region_id']} if demo else {})})


def results():
    run=Path(st.session_state.get('active_run',''))
    if not (run/'manifest.json').is_file():
        st.info('先上传图纸或体验示例，完成后将在这里显示模型。')
        st.button('新建模型',type='primary',on_click=navigate,args=('new',));return
    manifest=read_json(run/'manifest.json');cases=manifest['cases']
    if not cases:st.info('这个批次还没有处理完成，请稍后到历史记录查看。');return
    if len(cases)>1:
        selected=st.selectbox('当前图纸',[c['case_id'] for c in cases],format_func=lambda value:case_title(next(c for c in cases if c['case_id']==value)),key=f'case_{run.name}')
    else:selected=cases[0]['case_id']
    case=next(c for c in cases if c['case_id']==selected);folder=run/'cases'/selected
    a,b=st.columns([4,1],vertical_alignment='center')
    needs_units=case.get('error_code')=='UNIT_REQUIRED' or 'no declared units' in (case.get('error') or '')
    native=case.get('modeling_profile')=='source_architectural'
    heading='建筑模型已生成，部分信息待核对' if native and case['ifc_count'] else ('简化演示模型已生成' if case.get('architectural_demo') and case['ifc_count'] else ('图纸可继续处理' if needs_units else ('模型已生成' if case['ifc_count'] and not case['unresolved_count'] else ('部分构件需要补充' if case['ifc_count'] else '图纸需要进一步处理'))))
    if not case['ifc_count'] and case.get('furniture_summary',{}).get('count'):heading='室内布置已生成'
    if case.get('reference_only'):heading='轮廓参考模型已生成'
    if case.get('recognition_quality',{}).get('missing_source_classes'):heading='模型已导出，部分建筑对象未读取'
    a.title(heading)
    b.button('新建模型',width='stretch',on_click=navigate,args=('new',),key='result_new')
    deep_ai=(manifest['mode']=='fusion' and manifest['allow_cloud'] and (folder/'llm_log.json').is_file()
             and read_json(folder/'llm_log.json').get('effective_actions') is not None)
    label='AI 识图与语义建模' if deep_ai else (('源对象建模 + 智能复核' if manifest['mode']=='fusion' and manifest['allow_cloud'] else '源对象建模') if native else
            ('基础演示建模' if case.get('architectural_demo') else ('智能辅助' if manifest['mode']=='fusion' else '本地建模')))
    st.caption(f'{case_title(case)} · '+('合成示例' if case['dataset_kind'].startswith('synthetic') else '上传图纸')+' · '+label)
    steps(1 if case['status']=='failed' else (3 if case['ifc_count'] else 2))
    if case.get('reference_only'):
        st.warning('已按图纸的实际线条生成可导出的轮廓参考模型。建筑类别和高度尚未可靠识别，这份结果不能视为完整建筑 BIM。')
    if case['status']=='validation_failed':
        st.warning('模型已生成，但部分文件或几何检查未通过；可在下方“识别说明与高级设置”查看报告。')
    if case.get('recognition_quality',{}).get('missing_source_classes'):
        names={'TCH_WALL':'墙体','TCH_COLUMN':'柱','TCH_OPENING':'门窗'}
        missing='、'.join(names.get(c,c) for c in case['recognition_quality']['missing_source_classes'])
        st.warning(f'原图含有{missing}自定义对象，但本次未能读取。当前 IFC 只包含已恢复的内容，文件可打开不代表建筑已完整转换。')
    if case.get('fallback_events') or case.get('export_errors'):
        with st.expander('本次简化与局部遗漏'):
            st.json({'处理记录':case.get('fallback_events',[]),'未导出的对象':case.get('export_errors',[])},expanded=False)
    demo=case.get('architectural_demo')
    if case.get('unit_assumptions'):
        st.warning('PDF 比例未标定：优先采用唯一的印刷比例，否则暂按 1:100；尺寸尚未核实。' if any('mm_per_pt' in a for a in case['unit_assumptions']) else '原图未声明单位，已默认按毫米继续处理（尚未核实）。如尺寸比例不对，可调整单位后重新处理。')
    if case['status']=='failed':
        error=case.get('error') or '';code=case.get('error_code')
        # Older archived batches predate structured error codes.
        if 'DWG conversion unavailable' in error:code='DWG_CONVERTER_MISSING'
        if 'no declared units' in error:code='UNIT_REQUIRED'
        messages={'DWG_CONVERTER_MISSING':'该次读取未找到本地 DWG 转换器，尚未进入图元识别或模型调用。',
            'DWG_CONVERSION_FAILED':'DWG 转换未完成。请在 CAD 中另存为标准 DXF，或查看本地转换日志。',
            'DWG_CONVERSION_TIMEOUT':'本地 DWG 转换超时。可先在 CAD 中另存为 DXF。',
            'DWG_INVALID':'DWG 文件头不完整或格式不正确，请重新导出文件。',
            'UNIT_REQUIRED':'这是旧版因单位缺失而停止的记录。现在可默认按毫米继续处理，并保留单位假定说明。'}
        (st.warning if code=='UNIT_REQUIRED' else st.error)(messages.get(code,'这份图纸没有完成处理，请核对文件格式、单位和详细原因。'))
        from bim_automodel.dwg import conversion_capabilities
        from app.workspace import process
        original=folder/'input'/case['source_file']
        if code=='UNIT_REQUIRED':
            if st.button('默认按毫米继续',type='primary',disabled=not original.is_file()):process([original])
            plan_tab,units_tab=st.tabs(['图纸预览','选择其他单位'])
            with units_tab:
                unit=st.selectbox('原图单位',['毫米（mm）','厘米（cm）','米（m）'])
                if st.button('按所选单位重新读取',disabled=not original.is_file()):
                    process([original],unit_override={'毫米（mm）':'mm','厘米（cm）':'cm','米（m）':'m'}[unit])
            with plan_tab:
                previews=sorted((folder/'input').rglob('source-preview.png'))
                if not previews:st.info('这条旧记录没有原图预览，可重新上传图纸读取。')
                for preview in previews:
                    st.subheader('原始图纸预览')
                    pdf=preview.with_suffix('.pdf')
                    if pdf.is_file():st.download_button('下载清晰预览 PDF',pdf.read_bytes(),file_name=f'{selected}_原图预览.pdf',mime='application/pdf',key=str(pdf))
                    st.caption('可下载 PDF 放大核对。DWG 自定义对象可能存在转换差异，预览需与 CAD 原图对照。')
                    st.image(str(preview),caption='按原图坐标显示，尚未确认实际单位；此处没有生成三维模型。',width='stretch')
        elif code=='DWG_CONVERTER_MISSING' and conversion_capabilities()['available']:
            st.success('本机转换器现已就绪，可以重新读取原文件。')
            if st.button('重新读取这份图纸',type='primary',disabled=not original.is_file()):process([original])
        with st.expander('查看详细原因'):st.code(error,language=None)
        st.button('查看格式帮助',on_click=navigate,args=('help',));return
    predictions=read_json(folder/'predictions.json');meshes=read_json(folder/'meshes.json')
    layout=read_json(folder/'interior.json') if (folder/'interior.json').is_file() else None
    has_interior=bool(layout and layout['spaces'])
    furniture=read_json(folder/'furniture.json') if (folder/'furniture.json').is_file() else {'items':[]}
    has_furniture=bool(furniture['items'])
    independent_plans=[r for r in (demo or {}).get('available_regions',[]) if r.get('model_storey_id')]
    grouped=bool((demo or {}).get('independent_buildings'))
    if grouped:independent_plans=demo['buildings']
    active_plan=None;plan_export=None
    if (demo or {}).get('all_independent_plans') and independent_plans:
        st.info(f'已识别为 {len(independent_plans)} 组建筑，各组楼层分别配准；下方切换建筑，可查看整栋或分层剖切。' if grouped else f'已自动拆分为 {len(independent_plans)} 个独立图幅并分别建模。下方每次只显示选中的图幅，不把它们拼成一栋建筑。')
        plan_ids=[p['region_id'] for p in independent_plans]
        active_id=st.selectbox('查看建筑' if grouped else '查看独立图幅',plan_ids,format_func=lambda rid:next(p['label'] for p in independent_plans if p['region_id']==rid),key=f'split_view_{run.name}_{selected}')
        active_plan=next(p for p in independent_plans if p['region_id']==active_id)
        if grouped and active_plan.get('floor_order_inferred'):st.caption('本组原图楼层名重复，暂按阅读顺序配为一层、二层；层序属于推断，未修改原始图名。')
        plan_export=next((p for p in case.get('split_plans',[]) if p['region_id']==active_id),None)
    left,right=st.columns([2,1],gap='large')
    with right:
        with st.container(key='result-summary'):
            st.subheader('建模结果')
            a,b=st.columns(2)
            a.metric('建筑构件',case['ifc_count'])
            b.metric('家具与洁具',furniture['summary'].get('exported_count',len(furniture['items']))) if has_furniture else b.metric('待补充',case['unresolved_count'])
            if active_plan:st.caption(f'以上为全部 {len(independent_plans)} '+('组建筑' if grouped else '个图幅')+f'的合计；当前查看：{active_plan["label"]}')
            elif has_interior:st.caption(f'{len(layout["storeys"])} 个楼层 · {layout["summary"]["space_count"]} 个空间')
            if case['unresolved_count']:st.caption(f'{case["unresolved_count"]} 个建筑候选待核对，详见下方识别说明。')
            if has_furniture:
                unknown=furniture['summary']['unclassified_count']
                st.caption(f'{unknown} 个家具类型待确认。高度与细部使用简化模板。' if unknown else '家具平面位置来自 CAD，高度与细部使用简化模板。')
            if plan_export and (folder/plan_export['ifc_file']).is_file():
                st.download_button('下载当前建筑 IFC' if grouped else '下载当前图幅 IFC',(folder/plan_export['ifc_file']).read_bytes(),file_name=f'{selected}_{plan_export["region_id"]}.ifc',mime='application/x-step',type='primary',width='stretch')
                st.download_button('下载全部独立模型 ZIP',zipped_folder(str(folder/'plans'),max(p.stat().st_mtime_ns for p in (folder/'plans').rglob('*') if p.is_file())),file_name=f'{selected}_独立图幅.zip',mime='application/zip',width='stretch')
                if not plan_export['validation_passed']:st.warning('当前图幅的部分检查未通过，详情随下载包保存。')
            else:
                if active_plan:st.warning('当前图幅的单独导出未完成，可先下载保留全部图幅的合并 IFC。')
                st.download_button('下载全部图幅 IFC' if active_plan else '下载 IFC 模型',(folder/'model.ifc').read_bytes(),file_name=f'{selected}.ifc',mime='application/x-step',type='primary',width='stretch',disabled=not (case['ifc_count'] or has_furniture))
            with st.expander('更多下载'):
                if active_plan:st.download_button('下载全部图幅合并 IFC',(folder/'model.ifc').read_bytes(),file_name=f'{selected}_全部图幅.ifc',mime='application/x-step')
                st.download_button('下载完整结果',zipped_folder(str(folder),max(p.stat().st_mtime_ns for p in folder.rglob('*') if p.is_file())),file_name=f'{selected}_结果.zip',mime='application/zip',width='stretch')
                if len(cases)>1:st.download_button('下载整批模型与结果',zipped_folder(str(run),(run/'manifest.json').stat().st_mtime_ns),file_name=f'{run.name}_整批结果.zip',mime='application/zip')
            with st.expander('显示与更多工具'):
                counts=Counter(m['category'] for m in meshes)
                visible=[category for category in LABELS if counts[category] and st.checkbox(f'{LABELS[category]}  ·  {counts[category]}',value=True,key=f'visibility_{run.name}_{selected}_{category}')]
                classroom=manifest.get('classroom',False)
                advanced=not classroom or st.checkbox('显示查模与定位工具',value=False,key=f'advanced_{run.name}_{selected}')
            st.caption('左键拖动旋转 · 右键或 Ctrl＋左键拖动平移 · 滚轮缩放 · 工具栏复位')
    with left:
        classroom=manifest.get('classroom',False)
        def supplemental_panel(render):
            try:render()
            except Exception:
                if not classroom:raise
                st.caption('此辅助视图暂不可用；三维主体和 IFC 下载保留，原始清单可在完整结果中查看。')
        labels=['三维模型']+(['内部布局'] if has_interior else [])+['原始图纸','识别清单']+(['查模与定位'] if advanced else [])
        tabs=dict(zip(labels,st.tabs(labels)))
        view,plan,table=tabs['三维模型'],tabs['原始图纸'],tabs['识别清单']
        if has_interior:
            with tabs['内部布局']:supplemental_panel(lambda:interior_view(folder,predictions,meshes,layout,visible,furniture))
        if advanced:
            with tabs['查模与定位']:
                from app.model_workbench import workbench
                supplemental_panel(lambda:workbench(folder,predictions,meshes,layout,furniture,manifest.get('allow_cloud',False)))
        with view:
            if meshes:
                shown=meshes
                mode='完整模型';floor=None
                if active_plan:
                    sids=active_plan['model_storey_ids'] if grouped else [active_plan['model_storey_id']]
                    ids={c['component_id'] for c in [*predictions,*furniture['items']] if c['storey_id'] in sids}
                    ids.update(s['space_id'] for s in (layout or {}).get('spaces',[]) if s['storey_id'] in sids)
                    shown=[m for m in meshes if m['component_id'] in ids]
                if has_interior or active_plan:
                    a,b=st.columns([1.5,1])
                    mode=a.radio('查看方式',['内部剖切','完整模型'],index=1 if grouped else 0,horizontal=True,label_visibility='collapsed',key=f'model_view_{run.name}_{selected}')
                    levels=[s['storey_id'] for s in (layout or {}).get('storeys',[]) if s['space_count']]
                    if mode=='内部剖切':
                        if grouped:floor=b.selectbox('当前楼层',active_plan['model_storey_ids'],label_visibility='collapsed',key=f'model_floor_{run.name}_{selected}_{active_plan["region_id"]}')
                        else:floor=active_plan['model_storey_id'] if active_plan else (b.selectbox('当前楼层',levels,label_visibility='collapsed',key=f'model_floor_{run.name}_{selected}') if len(levels)>1 else levels[0])
                        from bim_automodel.interior import clip_storey_meshes
                        shown=clip_storey_meshes(shown,[*predictions,*furniture['items']],floor,1400)
                fig=mesh_figure(shown,visible)
                for trace in fig.data:
                    category=trace.name
                    trace.name=LABELS.get(category,category)
                    trace.color={'wall':'#6fa9a3','column':'#4385b7','beam':'#d99b55','slab':'#dbe3e9','door':'#219b83','window':'#77bdd6'}.get(category,trace.color)
                    if category=='wall':trace.opacity=.65
                fig.update_layout(height=520,showlegend=False,margin=dict(l=0,r=0,t=0,b=0),uirevision=f'viewer-{run.name}-{selected}-{active_plan["region_id"] if active_plan else "building"}')
                model_chart(fig,key=f'viewer_{run.name}_{selected}')
                if mode=='内部剖切':st.caption('当前按 1.4 米剖切查看内部布置；导出的 IFC 保留完整高度。')
                if not visible:st.caption('所有类别已隐藏。勾选右侧类别重新显示模型。')
            else:st.info('当前没有可显示的完整几何，请展开“待补充信息”查看原因。')
        with plan:
            if plan_export and (folder/plan_export['preview_file']).is_file():
                st.image(str(folder/plan_export['preview_file']),caption='当前建筑各层的源图线条与文字' if grouped else '当前独立图幅的原图线条与文字',width='stretch')
            comparison_path=folder/'source-ifc-comparison.json'
            if comparison_path.is_file():
                comparison=read_json(comparison_path)
                floors=comparison.get('floors',[])
                if floors:
                    chosen=st.selectbox('按楼层核对原图与 IFC',[f['storey_id'] for f in floors],key=f'overlay_{run.name}_{selected}')
                    floor=next(f for f in floors if f['storey_id']==chosen)
                    st.image(str(folder/floor['image']),caption='灰色为源 CAD 线条，彩色为导出 IFC 的实际俯视投影；仅覆盖可读取图元。',width='stretch')
            previews=sorted((folder/'input').rglob('source-preview.png'))
            if previews:
                for preview in previews:
                    pdf=preview.with_suffix('.pdf')
                    if pdf.is_file():st.download_button('下载原图预览 PDF',pdf.read_bytes(),file_name=f'{selected}_原图预览.pdf',mime='application/pdf',key=str(pdf))
                    st.image(str(preview),caption='原始 CAD 线条预览；建模尺寸按当前单位设置换算。',width='stretch')
            else:st.image(str(folder/'plan.png'),caption='由实际解析图元生成的预览',width='stretch')
        with table:
            listing=st.radio('清单内容',['建筑构件','家具与洁具'] if has_furniture else ['建筑构件'],horizontal=True,key=f'listing_{folder}')
            if listing=='家具与洁具':supplemental_panel(lambda:furniture_view(folder,furniture))
            else:
                st.dataframe(pd.DataFrame([{'编号':p['label'],'类别':LABELS.get(p['category'],'待确认'),'状态':'已生成' if p.get('ifc_guid') else '待补充','长度 (mm)':p.get('length_mm'),'宽度 (mm)':p.get('width_mm'),'高度 (mm)':p.get('height_mm')} for p in predictions]),hide_index=True,width='stretch')
                st.download_button('下载构件清单 CSV',(folder/'predictions.csv').read_bytes(),file_name=f'{selected}_构件.csv',mime='text/csv')
    with st.expander('识别说明与高级设置',expanded=False):
        conversion_details(folder)
        model_options(folder,case,manifest,run,selected,demo,native)
        result_details(folder,predictions,case,manifest)
    if case['dataset_kind'].startswith('synthetic'):st.caption('合成示例仅用于演示；真实图纸请核对建模结果。')

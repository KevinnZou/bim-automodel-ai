"""Explicit paid six-case experiment: fresh local vs DeepSeek-assisted IFC.

Uses the saved local key; never writes credentials. Resume skips finished pairs.
"""
import argparse
import csv
from collections import Counter
from datetime import datetime
import html
import json
from pathlib import Path
import shutil
from zoneinfo import ZoneInfo

import ifcopenshell
from bim_automodel.common import dump_json,sha256
from bim_automodel.llm_config import model_scope
from bim_automodel.local_credentials import saved_model_config
from bim_automodel.pipeline import ROOT,run_batch
from handoff_viewer import build


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))


def metrics(folder):
    summary=read(folder/'summary.json');llm=read(folder/'llm_log.json')
    furniture=read(folder/'furniture.json')['items'];predictions=read(folder/'predictions.json')
    calls=llm.get('calls',[]);model=ifcopenshell.open(str(folder/'model.ifc'))
    return dict(status=summary['status'],validation_passed=summary['validation_passed'],
        architecture=summary['ifc_count'],furniture=sum(bool(c.get('ifc_guid')) for c in furniture),
        spaces=len(model.by_type('IfcSpace')),buildings=len(model.by_type('IfcBuilding')),
        storeys=len(model.by_type('IfcBuildingStorey')),furniture_types=dict(Counter(c['furniture_kind'] for c in furniture)),
        reviewed_building_components=sum(bool(c.get('semantic_review')) for c in predictions),
        reviewed_furniture=sum(bool(c.get('semantic_review')) for c in furniture),
        ai_typed_furniture=sum(c.get('type_basis')=='llm_source_symbol_inference_not_calibrated' for c in furniture),
        intake_evidenced_items=sum(bool(c.get('intake_semantic_evidence')) for c in predictions+furniture),
        stages=llm.get('stages',{}),llm_status=llm['status'],api_attempts=len(calls),
        api_successes=sum(c.get('status')=='success' for c in calls),
        api_http_successes=sum(c.get('http_status')==200 for c in calls),
        tool_calls=sum(len(c.get('tool_events',[])) for c in calls),
        failed_calls=[{k:c.get(k) for k in ('stage','http_status','error_type','validation_error','failure_hint')} for c in calls if c['status']=='failed'],
        prompt_tokens=sum((c.get('usage') or {}).get('prompt_tokens',0) for c in calls),
        completion_tokens=sum((c.get('usage') or {}).get('completion_tokens',0) for c in calls),
        estimated_usd_upper=sum(c.get('estimated_usd') or 0 for c in calls),
        fallback_events=summary.get('fallback_events',[]),export_errors=summary.get('export_errors',[]),
        elapsed_seconds=summary['elapsed_seconds'],ifc_sha256=sha256(folder/'model.ifc'))


def compare(a,b):
    fields=('category','footprint_mm','x_mm','y_mm','z_mm','length_mm','width_mm','height_mm','rotation_deg')
    def index(folder,name,key):
        rows=read(folder/name)
        if isinstance(rows,dict):rows=rows['items']
        return {c[key]:c for c in rows}
    p,q=index(a,'predictions.json','component_id'),index(b,'predictions.json','component_id')
    f,g=index(a,'furniture.json','component_id'),index(b,'furniture.json','component_id')
    return dict(added_building_ids=sorted(q.keys()-p.keys()),removed_building_ids=sorted(p.keys()-q.keys()),
        changed_building_geometry_ids=sorted(k for k in p.keys()&q.keys() if any(p[k].get(v)!=q[k].get(v) for v in fields)),
        added_furniture_ids=sorted(g.keys()-f.keys()),removed_furniture_ids=sorted(f.keys()-g.keys()),
        furniture_type_changes=[dict(component_id=k,before=f[k]['furniture_kind'],after=g[k]['furniture_kind'],
            reason=g[k].get('semantic_review',{}).get('reason')) for k in sorted(f.keys()&g.keys()) if f[k]['furniture_kind']!=g[k]['furniture_kind']])


def publish(root):
    results=[read(f) for f in sorted(root.glob('*/comparison.json'))]
    dump_json(root/'comparison.json',dict(created_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),cases=results,
        note='Actual paired experiment. Counts and self-reported confidence are not measured accuracy. Same CAD, geometry settings and code for both arms; cloud time budgets use ai-comparison.yaml.'))
    columns=['案例','本地建筑洞口','AI建筑洞口','本地家具洁具','AI家具洁具','本地空间','AI空间','AI复核建筑数','AI复核家具数','家具类型改变数','API请求数含工具','有效终答数','失败请求数','输入token','输出token','估算费用上限USD','本地秒','AI秒','前置读图状态','建筑复核状态','家具复核状态']
    with (root/'六案例对照.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(columns)
        for r in results:
            a,b=r['rules'],r['fusion'];stages=b['stages']
            writer.writerow([r['case_id'],a['architecture'],b['architecture'],a['furniture'],b['furniture'],a['spaces'],b['spaces'],b['reviewed_building_components'],b['reviewed_furniture'],len(r['differences']['furniture_type_changes']),b['api_attempts'],b['api_successes'],len(b['failed_calls']),b['prompt_tokens'],b['completion_tokens'],round(b['estimated_usd_upper'],6),a['elapsed_seconds'],b['elapsed_seconds'],stages.get('drawing_intake'),stages.get('drawing_understanding'),stages.get('furniture_semantics')])
    with (root/'全部尝试用量.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['案例','尝试序号','模式','API请求数含工具','有效终答','失败请求','输入token','输出token','估算费用上限USD','处理秒','AI阶段状态'])
        for r in results:
            for i,attempt in enumerate([*r.get('previous_attempts',[]),r],1):
                for mode in ('rules','fusion'):
                    m=attempt[mode];writer.writerow([r['case_id'],i,mode,m['api_attempts'],m['api_successes'],len(m['failed_calls']),m['prompt_tokens'],m['completion_tokens'],round(m['estimated_usd_upper'],6),m['elapsed_seconds'],json.dumps(m['stages'],ensure_ascii=False)])
    rows=[]
    for r in results:
        cid=r['case_id'];a=r['rules'];b=r['fusion'];d=r['differences']
        state_names={'success':'完成','failed_or_partial':'未完成','not_run':'无需调用'}
        stage_text='<br>'.join(label+'：'+state_names.get(b['stages'].get(stage),str(b['stages'].get(stage))) for stage,label in [('drawing_intake','前置读图'),('drawing_understanding','建筑复核'),('furniture_semantics','家具复核')])
        rows.append(f'<tr><td>{html.escape(cid)}</td><td>{a["architecture"]} / {a["furniture"]} / {a["spaces"]}</td><td>{b["architecture"]} / {b["furniture"]} / {b["spaces"]}</td><td>{b["api_successes"]}/{b["api_attempts"]}<br>{stage_text}</td><td>{len(d["furniture_type_changes"])}</td><td><a href="{cid}/rules/viewer.html">本地三维</a> · <a href="{cid}/fusion/viewer.html">AI 三维</a><br><a href="{cid}/rules/model.ifc">本地 IFC</a> · <a href="{cid}/fusion/model.ifc">AI IFC</a><br><a href="{cid}/comparison.json">详细记录</a></td></tr>')
    (root/'00_大模型对照.html').write_text('''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>六案例大模型辅助对照</title><style>body{font-family:system-ui,sans-serif;margin:32px;color:#243746;line-height:1.7}table{border-collapse:collapse;width:100%}td,th{padding:12px;border-bottom:1px solid #ddd;text-align:left}a{color:#007c7c}</style><h1>六案例：本地算法与 DeepSeek 辅助对照</h1><p>数量顺序：建筑/洞口、家具/洁具、空间。大模型参与源图分组、构件语义复核及未知家具分类；几何尺寸由本地程序计算。调用成功不代表分类正确，数量变化不代表准确率提升。两版均保留假定与未确认项。</p><p><a href="六案例对照.csv">六案例对照 CSV</a> · <a href="全部尝试用量.csv">包含复跑的用量 CSV</a></p><div style="overflow-x:auto"><table><tr><th>案例</th><th>纯本地</th><th>大模型辅助</th><th>有效终答/全部请求（含工具轮次）与阶段状态</th><th>已有家具类型变化</th><th>查看</th></tr>'''+''.join(rows)+'</table></div><p>有效终答指通过本地校验的最终 JSON；全部请求还包含正常的工具轮次与自动重试，不等于失败次数。各目录含实际 API 返回、请求ID、token用量、工具记录与IFC验证；不包含API密钥。失败调用与未采用建议也保留。没有独立人工真值，不能报告识别准确率。</p></html>',encoding='utf-8')
    columns=['案例','本地建筑洞口','AI建筑洞口','本地家具洁具','AI家具洁具','本地空间','AI空间','AI复核建筑数','AI复核家具数','家具类型变化数','前置读图','建筑复核','家具语义','API请求数','HTTP成功数','有效终答数','本地秒','AI秒','API估算上限美元']
    with (root/'对照汇总.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f);writer.writerow(columns)
        for r in results:
            a,b=r['rules'],r['fusion'];stages=b['stages']
            writer.writerow([r['case_id'],a['architecture'],b['architecture'],a['furniture'],b['furniture'],a['spaces'],b['spaces'],b['reviewed_building_components'],b['reviewed_furniture'],len(r['differences']['furniture_type_changes']),stages.get('drawing_intake'),stages.get('drawing_understanding'),stages.get('furniture_semantics'),b['api_attempts'],b.get('api_http_successes',''),b['api_successes'],a['elapsed_seconds'],b['elapsed_seconds'],round(b['estimated_usd_upper'],6)])
    return results


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case');parser.add_argument('--output-root',type=Path,default=ROOT/'交接资料/大模型对照实验')
    args=parser.parse_args();config=saved_model_config(ROOT/'.env')
    if config is None or not config.configured:parser.error('Save a local DeepSeek key in the platform first.')
    if config.base_url.rstrip('/')!='https://api.deepseek.com':parser.error('This experiment uses the official DeepSeek API only.')
    cases=read(ROOT/'samples/handoff/manifest.json')['cases']
    if args.case:cases=[c for c in cases if c['case_id']==args.case]
    if not cases:parser.error('Unknown case')
    root=args.output_root.resolve();root.mkdir(parents=True,exist_ok=True)
    for c in cases:
        cid=c['case_id'];pair=root/cid;pair.mkdir(exist_ok=True)
        source=ROOT/'samples/handoff'/c['drawing'];folders={}
        if (pair/'comparison.json').exists():
            previous=read(pair/'comparison.json')
            if previous['source_sha256']!=sha256(source) or previous['model']!=config.model or previous['endpoint']!=config.base_url:
                raise RuntimeError(f'{cid}: source/model changed; choose a new --output-root for a fresh experiment')
            print(cid,'already complete; skipped',flush=True);continue
        for mode in ('rules','fusion'):
            pointer=pair/(mode+'-run.txt')
            if pointer.exists():run=Path(pointer.read_text(encoding='utf-8').strip())
            else:
                print(cid,mode,'starting',flush=True)
                with model_scope(config):
                    run=run_batch([source],output_root=ROOT/'outputs/ai-comparison'/cid/mode,mode=mode,
                        allow_cloud=mode=='fusion',classroom=True,config_path=ROOT/'configs/ai-comparison.yaml',
                        demo_options={'split_independent_plans':True})
                pointer.write_text(str(run),encoding='utf-8')
            manifest=read(run/'manifest.json');summary=manifest['cases'][0];folder=run/'cases'/summary['case_id']
            if summary['status']!='completed' or not summary.get('validation_passed'):raise RuntimeError(f'{cid} {mode}: inspect {run}')
            dest=pair/mode;dest.mkdir(exist_ok=True);folders[mode]=folder
            names=('model.ifc','summary.json','validation.json','llm_log.json','intake_log.json','intake_context.json',
                'intake_prompt.txt','understanding_log.json','architectural-understanding-plan.json','architectural-understanding-context.json',
                'furniture_log.json','furniture-context.json','furniture-prompt.txt','furniture-symbols.png','fallback_log.json','plan.png',
                'predictions.csv','furniture.csv','spaces.csv','recognition_quality.json','source-ifc-comparison.json')
            for name in names:
                if (folder/name).exists():shutil.copy2(folder/name,dest/name)
            # The pipeline plan contains a registered recognition overlay.
            # Keep it distinct from the actual source preview used by the viewer.
            if (dest/'plan.png').exists():shutil.copy2(dest/'plan.png',dest/'recognition-plan.png')
            shutil.copy2(ROOT/'samples/handoff'/cid/'plan.png',dest/'plan.png')
            for name in ('intake_views','source_views'):
                if (folder/name).exists():shutil.copytree(folder/name,dest/name,dirs_exist_ok=True)
            shutil.copy2(run/'manifest.json',dest/'run-manifest.json')
            shutil.copy2(run/'config.yaml',dest/'config.yaml')
            from bim_automodel.architectural_ai import PROMPT as architectural_prompt
            (dest/'architectural-prompt.txt').write_text(architectural_prompt,encoding='utf-8')
            build(folder,dest/'viewer.html',c['label']+(' · 本地算法' if mode=='rules' else ' · DeepSeek 辅助'))
            print(cid,mode,'completed',summary['ifc_count'],summary['llm_status'],flush=True)
        provenance=[read(pair/mode/'run-manifest.json') for mode in ('rules','fusion')]
        if provenance[0]['code_hashes']!=provenance[1]['code_hashes'] or provenance[0]['config_sha256']!=provenance[1]['config_sha256']:
            raise RuntimeError(f'{cid}: code/config changed between paired runs; start a fresh output directory')
        report=dict(case_id=cid,source_sha256=sha256(source),model=config.model,endpoint=config.base_url,
            rules=metrics(folders['rules']),fusion=metrics(folders['fusion']),differences=compare(folders['rules'],folders['fusion']))
        intake=folders['fusion']/'intake_log.json'
        if intake.exists():report['intake']={k:v for k,v in read(intake).items() if k not in ('calls',)}
        dump_json(pair/'comparison.json',report);publish(root)
        print(cid,'PAIR SAVED',flush=True)
    results=publish(root)
    print('Report:',root/'00_大模型对照.html',flush=True)
    if any(not r['fusion']['api_successes'] for r in results):raise SystemExit('One or more cases had no successful API response; see comparison.json.')


if __name__=='__main__':main()

"""Reproduce coursework software acceptance; Word/PPT are intentionally deferred."""
from pathlib import Path
from datetime import datetime
import argparse,csv,json,subprocess,zipfile
from uuid import uuid4
from bim_automodel.pipeline import ROOT,run_batch
from bim_automodel.ingestion import discover_inputs
from bim_automodel.evaluation import evaluate_run
from bim_automodel.comparison import compare
from bim_automodel.failure_catalog import build_catalog
from bim_automodel.common import dump_json


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def overall(path):
    with Path(path).open(encoding='utf-8-sig') as stream:return next(r for r in csv.DictReader(stream) if r['category']=='overall')


def run_acceptance(output_root=None,allow_cloud=False,real_drawing=None):
    out=Path(output_root or ROOT/'outputs')/f'technical_acceptance_{datetime.now().strftime("%Y%m%d_%H%M%S")}_{uuid4().hex[:6]}'
    out.mkdir(parents=True)
    record=dict(software_acceptance=True,formal_engineering_evaluation=False,cloud_enabled=allow_cloud,
        word_ppt='deferred_by_user',checks=[],real_drawing_run=None)
    def save():dump_json(out/'acceptance.json',record)
    print('1/4: three complete six-class construction-style cases',flush=True)
    run=run_batch(discover_inputs(ROOT/'data/course_dev'),out/'course_runs',mode='expanded_rules')
    evaluation=evaluate_run(run,(ROOT/'data/course_dev').rglob('reference.json'))
    manifest=read(run/'manifest.json');score=overall(evaluation/'metrics.csv')
    record.update(course_run=str(run.resolve()),course_evaluation=str(evaluation.resolve()))
    record['checks'].append(dict(name='three_synthetic_cases_six_classes_IFC_IDS',
        passed=len(manifest['cases'])==3 and all(c['validation_passed'] and c['ifc_count']==13 and len(c['categories'])==6 for c in manifest['cases']),
        generated_components=sum(c['ifc_count'] for c in manifest['cases']),overall_metrics=score));save()
    print('2/4: matched-input algorithm comparison and actual model calls if enabled',flush=True)
    inputs=[*discover_inputs(ROOT/'data/ai_dev'),*discover_inputs(ROOT/'data/tool_dev')]
    refs=[*(ROOT/'data/ai_dev').rglob('reference.json'),*(ROOT/'data/tool_dev').rglob('reference.json')]
    comp=compare(inputs,refs,output_root=out,allow_cloud=allow_cloud)
    experiments=read(comp/'comparison.json')['experiments']
    record['comparison']=str(comp.resolve())
    record['checks'].append(dict(name='reproducible_same_input_baselines',passed=all(e['status']=='completed' for e in experiments if e['mode']!='fusion')))
    if allow_cloud:record['checks'].append(dict(name='real_deepseek_fusion_calls',passed=next(e for e in experiments if e['mode']=='fusion')['status']=='completed'))
    save()
    print('3/4: actual observed negative scenarios with source, screenshots and causes',flush=True)
    stress=run_batch(discover_inputs(ROOT/'data/stress_dev'),out/'stress_runs',mode='rules')
    ev=evaluate_run(stress,(ROOT/'data/stress_dev').rglob('reference.json'))
    catalog=build_catalog(stress,ev,ROOT/'data/stress_dev')
    found=read(catalog/'catalog.json')['observed_synthetic_scenarios']
    record.update(stress_run=str(stress.resolve()),failure_catalog=str(catalog.resolve()))
    record['checks'].append(dict(name='at_least_ten_observed_controlled_scenarios',passed=found>=10,observed=found,formal_engineering_failures=0));save()
    if real_drawing:
        print('4/4: actual supplied DWG → native recovery → building IFC → geometry and IDS',flush=True)
        actual=run_batch([real_drawing],out/'real_drawing_runs',mode='fusion' if allow_cloud else 'expanded_rules',allow_cloud=allow_cloud)
        case=read(actual/'manifest.json')['cases'][0]
        record['real_drawing_run']=str(actual.resolve())
        record['checks'].append(dict(name='supplied_DWG_building',passed=case['status']=='completed' and case['ifc_count']>0,
            modeled=case['ifc_count'],unresolved=case['unresolved_count'],modeling_profile=case.get('modeling_profile'),
            source_adapter_experimental=True,assumptions=case.get('unit_assumptions'),llm_status=case['llm_status']))
    else:print('4/4: no supplied real drawing requested; synthetic acceptance only',flush=True)
    record['passed']=all(c['passed'] for c in record['checks'])
    record['remaining_materials']=['Independent real engineering annotations and additional real projects have not been supplied.',
        'Actual human modeling time/correctness must be recorded by the person doing the work.',
        'Tianzheng adapter covers the tested AC1024/v6 layouts experimentally; source omission inventory is retained.',
        'Unannotated units and inter-storey elevations remain explicit assumptions.',
        'Word, PPT and personal contribution statements are deferred.']
    save()
    (out/'READ_ME.txt').write_text('技术验收包（不含 Word/PPT）\n\n先查看 acceptance.json，全部指标均链接实际运行。\n'
        'course_runs：3份独立合成测试输入、6类IFC、预测与参考对照。\n'
        'comparison_*：相同输入的算法对照，调用与费用记录按实际保存。\n'
        'stress_runs：至少10个实际观察到的受控合成失败场景，含输入/截图/归因。\n'
        'real_drawing_runs：如提供，包含真实DWG恢复、IFC、三维与遗漏清单。\n'
        '合成数据不计作3套真实工程；未提供的人工工时与真值不会虚构。\n'
        '重跑：source/.venv 创建与安装按 source/README.md；然后运行 scripts/technical_acceptance.py。\n',encoding='utf-8')
    print(out,flush=True)
    return out


def bundle(out):
    archive=out.with_suffix('.zip')
    names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard'],cwd=ROOT,text=True).splitlines()
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as target:
        for path in sorted(out.rglob('*')):
            if path.is_file():target.write(path,'results/'+str(path.relative_to(out)))
        for name in names:
            p=ROOT/name
            if not p.is_file() or name.startswith(('outputs/','.venv/','.git/')) or (p.name.startswith('.env') and p.name!='.env.example'):continue
            target.write(p,'source/'+name)
    return archive


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-cloud',action='store_true')
    parser.add_argument('--real-drawing',type=Path)
    parser.add_argument('--output-root',type=Path)
    parser.add_argument('--bundle',action='store_true')
    args=parser.parse_args()
    out=run_acceptance(args.output_root,args.allow_cloud,args.real_drawing)
    if args.bundle:print(bundle(out),flush=True)
    if not read(out/'acceptance.json')['passed']:raise SystemExit(1)

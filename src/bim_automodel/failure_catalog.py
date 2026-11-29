"""Catalogue observed synthetic robustness failures, not invented grading evidence."""
from pathlib import Path
import json,shutil
from .common import dump_json,write_csv,sha256


def build_catalog(run,evaluation,scenarios,out=None):
    run,evaluation,scenarios=map(Path,(run,evaluation,scenarios))
    out=Path(out or run/'failure_catalog');out.mkdir(parents=True,exist_ok=False)
    failures=json.loads((evaluation/'failures.json').read_text(encoding='utf-8'))
    records=[]
    priority={'host_relation_error':0,'category_confusion':1,'false_negative':2,'false_positive':3,'unresolved_geometry':4,'dimension_error':0}
    for case_id in sorted({f['case_id'] for f in failures}):
        metadata=scenarios/case_id/'scenario.json'
        if not metadata.exists():continue
        meta=json.loads(metadata.read_text(encoding='utf-8'))
        options=[f for f in failures if f['case_id']==case_id]
        chosen=min(options,key=lambda f:priority.get(f['failure_type'],9))
        folder=out/case_id;folder.mkdir()
        screenshot=run/chosen['screenshot_path']
        shutil.copy2(screenshot,folder/'observed_failure.png')
        shutil.copytree(run/'cases'/case_id/'input',folder/'raw_input')
        dump_json(folder/'prediction_and_reference.json',{'prediction':chosen['raw_prediction'],'reference':chosen['ground_truth']})
        record=dict(scenario_id=case_id,run_id=chosen['run_id'],failure_id=chosen['failure_id'],
            dataset_kind='synthetic_stress',real_engineering_case=False,
            observed_failure_type=chosen['failure_type'],observed_problem_records=len(options),
            source_input_change=meta['controlled_input_change'],root_cause='受控输入变化：'+meta['controlled_input_change'],
            improvement=meta['improvement'],screenshot_path=f'{case_id}/observed_failure.png',
            input_hashes={str(p.relative_to(folder/'raw_input')):sha256(p) for p in (folder/'raw_input').rglob('*') if p.is_file()})
        records.append(record)
    write_csv(out/'catalog.csv',records)
    dump_json(out/'catalog.json',{'observed_synthetic_scenarios':len(records),'formal_engineering_failure_count':0,
        'note':'Each entry links an actually observed pipeline/evaluation problem to a documented synthetic input perturbation. Not a claim of real engineering evaluation.',
        'scenarios':records})
    lines=['# 合成压力测试实际问题集','',f'实际有问题的独立输入场景：{len(records)}。正式工程失败案例数量：0。',
           '本集通过受控缺陷输入检查软件边界；输入缺陷导致的问题不等同于正常工程图上的识别错误率。','']
    for r in records:
        lines.extend([f'## {r["scenario_id"]}',r['root_cause'],f'实际观察：{r["observed_failure_type"]}，相关问题记录 {r["observed_problem_records"]} 条。',
                      f'改进：{r["improvement"]}',f'![实际问题截图]({r["screenshot_path"]})',''])
    (out/'catalog.md').write_text('\n'.join(lines),encoding='utf-8')
    return out

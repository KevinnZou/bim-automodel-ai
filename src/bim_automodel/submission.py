"""Assemble reviewable course materials from actual run artifacts, without credentials."""
from __future__ import annotations
from datetime import datetime
import csv,json,shutil,subprocess,zipfile
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo
from .pipeline import ROOT
from .common import dump_json,write_csv,sha256


def assemble(run,comparison=None,stress=None,output_root=None):
    run=Path(run).resolve()
    manifest=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
    out=Path(output_root or ROOT/'outputs')/f'submission_{datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d_%H%M%S")}_{uuid4().hex[:6]}'
    out.mkdir(parents=True)
    shutil.copytree(run,out/'runs/main')
    evals=sorted(run.glob('evaluation*/metrics.csv'),key=lambda p:p.stat().st_mtime)
    metrics=[]
    if evals:
        with evals[-1].open(encoding='utf-8-sig') as f:metrics=list(csv.DictReader(f))
    comparisons=[]
    if comparison:
        comparison=Path(comparison)
        shutil.copytree(comparison,out/'runs/comparison')
        with (comparison/'comparison.csv').open(encoding='utf-8-sig') as f:comparisons=list(csv.DictReader(f))
    stress_summary={'observed_synthetic_scenarios':0,'formal_engineering_failure_count':0,'scenarios':[]}
    if stress:
        stress=Path(stress)
        shutil.copytree(stress,out/'failure_catalog')
        stress_summary=json.loads((stress/'catalog.json').read_text(encoding='utf-8'))
    # Export tracked and newly created project files, never .git/.venv/.env/output artifacts.
    names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard'],cwd=ROOT,text=True).splitlines()
    for name in names:
        path=ROOT/name
        if not path.is_file() or '.git' in path.parts or '.venv' in path.parts or (path.name.startswith('.env') and path.name!='.env.example') or path.is_relative_to(ROOT/'outputs'):continue
        target=out/'source'/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,target)
    source_hashes={str(p.relative_to(out/'source')):sha256(p) for p in (out/'source').rglob('*') if p.is_file()}
    validations={c['case_id']:json.loads((run/'cases'/c['case_id']/'validation.json').read_text(encoding='utf-8')) for c in manifest['cases'] if (run/'cases'/c['case_id']/'validation.json').exists()}
    requirements=[
        dict(requirement='3至4套房屋建筑工程施工图',status='pending',evidence='当前为合成开发图，正式工程案例尚未核实'),
        dict(requirement='不少于5类构件识别与IFC',status='prototype_complete',evidence='主批次支持6类，见 runs/main'),
        dict(requirement='整批自动处理与可复跑源码',status='prototype_complete',evidence='批次输入、代码哈希、参数、Prompt及日志已保存'),
        dict(requirement='位置尺寸有原图或几何依据',status='prototype_complete',evidence='predictions.json dimension_evidence 与输入图元'),
        dict(requirement='IFC与合规报告及三维查看',status='prototype_complete',evidence='IFC、IDS、几何报告和离线 viewer.html'),
        dict(requirement='准确率尺寸误差与同口径对照',status='partial',evidence='已完成合成参考与确定性算法对照，大模型及工程实验待完成'),
        dict(requirement='人工翻模工时及成本对照',status='pending',evidence='仅提供空记录模板，未编造人工工时'),
        dict(requirement='至少10个实际失败案例',status='partial',evidence=f'有{stress_summary["observed_synthetic_scenarios"]}个受控合成问题场景，正式工程失败案例仍为0'),
        dict(requirement='Word PPT与20分钟演示',status='draft',evidence='依据当前实测结果生成草稿，正式数据待替换'),
        dict(requirement='个人贡献与每人提交压缩包',status='pending',evidence='贡献需要三位成员据实填写，当前为开发审阅包')]
    write_csv(out/'submission_checklist.csv',requirements)
    payload=dict(title='CAD施工图识别与IFC翻模课程原型',document_status='开发阶段报告草稿',run_id=manifest['run_id'],
        git_commit=manifest['git_commit'],git_dirty=manifest['git_dirty'],dataset_kind='synthetic_development',
        real_engineering_cases=0,formal_engineering_failure_count=0,
        cases=manifest['cases'],metrics=metrics,comparisons=comparisons,
        validation=validations,stress=stress_summary,requirements=requirements,
        limitations=['真实工程图、独立人工标注和人工翻模记录待补。','没有模型密钥，未进行真实大模型实验。',
                     '扫描PDF、曲线构件、多层联动及未经核验的跨图对齐不支持。',
                     '合成参考来自设计参数，合成高F1不能推断真实工程识别能力。'])
    dump_json(out/'report_data.json',payload)
    dump_json(out/'source_hashes.json',source_hashes)
    shutil.copytree(ROOT/'report_templates',out/'human_records')
    (out/'README.txt').write_text('课程原型开发审阅包\n\n本包不是已完成正式实验的课程终稿。先查看 submission_checklist.csv。\n'
        'source/ 包含源码和可复跑开发样例。runs/main/ 保存实际输入、预测、IFC及评测。\n'
        'runs/comparison/ 保存同口径算法对照；未运行的大模型组不会填写指标。\n'
        'failure_catalog/ 为受控合成压力测试问题集，正式工程失败案例数量仍为0。\n'
        'human_records/ 需三位组员据实填写，禁止将模板空值冒充已完成实验。\n'
        '安装和启动按 source/README.md 执行。真实密钥不包含在包内。\n',encoding='utf-8')
    return out


def zip_submission(folder):
    folder=Path(folder)
    archive=folder.with_suffix('.zip')
    if archive.exists():raise FileExistsError(archive)
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in folder.rglob('*'):
            if p.is_file():z.write(p,folder.name+'/'+str(p.relative_to(folder)))
    return archive


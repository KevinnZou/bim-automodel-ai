"""Export six source DXFs, then pair with newly reproduced IFCs (maintainer tool)."""
import argparse, hashlib, json, shutil
from pathlib import Path
from bim_automodel.portable_cad import export_source_dxf


def read(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def write(p, obj): Path(p).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def prepare(base_run, villa_run, villa_source, destination):
    destination.mkdir(parents=True,exist_ok=True)
    originals=destination/'originals';originals.mkdir(exist_ok=True)
    cases=[]
    base=read(base_run/'manifest.json')
    labels=['邻里中心','幼儿园','社区公服楼']
    for i,(c,label) in enumerate(zip(base['cases'],labels),1):
        folder=base_run/'cases'/c['case_id'];source=next((folder/'input').glob('*.dwg'))
        cases.append((f'{i:02d}_{label}',label,folder,source,None))
    vf=villa_run/'cases'/'20190820别墅平面2'
    buildings=read(vf/'architectural_demo.json')['buildings']
    for i,b in enumerate(buildings,4):
        label=['州长别墅','客房别墅A','客房别墅B'][i-4]
        cases.append((f'{i:02d}_{label}',label,vf,villa_source,b))
    index=[]
    for cid,label,folder,source,b in cases:
        out=destination/cid;out.mkdir(exist_ok=True)
        drawing=read(folder/'entities.json')
        digest=sha(source);shutil.copy2(source,originals/source.name)
        report=export_source_dxf(drawing,out/(cid+'.dxf'),source_hash=digest,
            region_ids=b['source_region_ids'] if b else None,
            heading_id=b['heading_entity_id'] if b else None,group_label=b['label'] if b else None)
        if report['omitted_visible_entities']: raise RuntimeError(f'Export omissions: {cid}')
        entry=dict(case_id=cid,label=label,drawing=f'{cid}/{cid}.dxf',model=f'{cid}/model.ifc',
            original=f'originals/{source.name}',original_sha256=digest,
            source_region_ids=b['source_region_ids'] if b else [],source_group=b['label'] if b else None,
            portable_export=report)
        index.append(entry);print(cid,report,flush=True)
    write(destination/'manifest.json',dict(version=1,cases=index,
        note='Six modeling scopes from four original DWG files. Last three are separate two-storey villa groups, not verified independent projects. Portable DXF contains parsed source vectors/attributes, not model answers.'))


def pair(destination,run):
    index=read(destination/'manifest.json');results=read(run/'manifest.json')
    for entry in index['cases']:
        c=next(c for c in results['cases'] if c['case_id']==entry['case_id'])
        if c['status']!='completed' or not c['validation_passed'] or c['reference_only'] or c['fallback_events'] or c['export_errors']:
            raise RuntimeError(f'Case needs review: {entry["case_id"]}: {c["status"]} {c.get("fallback_events")}')
        folder=run/'cases'/c['case_id'];out=destination/entry['case_id']
        for name in ['model.ifc','source-ifc-comparison.json','recognition_quality.json']:
            if (folder/name).exists():shutil.copy2(folder/name,out/name)
        shutil.copy2(folder/'plan.png',out/'recognition-plan.png')
        from handoff_viewer import build,source_preview
        source_preview(out/Path(entry['drawing']).name,out/'plan.png')
        build(folder,out/'viewer.html',entry['label'])
        stats={k:c.get(k) for k in ['status','validation_passed','ifc_count','categories','furniture_summary','interior_summary','inferred_component_count','unit_assumptions','annotation_summary','limitation']}
        stats.update(drawing_sha256=sha(out/Path(entry['drawing']).name),ifc_sha256=sha(out/'model.ifc'),api_used=False)
        write(out/'verification.json',stats);entry['verification']=stats
        (out/'README.md').write_text(f'# {entry["label"]}\n\n本目录的 `{Path(entry["drawing"]).name}` 与 `model.ifc` 一一对应。双击 `viewer.html` 可离线查看模型；`plan.png` 是拆分范围的原始源线条预览，`recognition-plan.png` 是识别叠图。\n\n模型由本目录 DXF 在无 API、无 DWG 转换器的本地路径重新生成。`verification.json` 记录导出数量及检查结果，数量不代表准确率。原始 DWG 见上层 originals 目录。\n\nDXF 是已解析源几何和属性的可移植快照，保留图块来源、源对象高度与楼梯参数，曲线采用源采样；不是天正对象的无损另存。修改可见线条或文字后快照失效，程序改用当前 DXF 线条解析。缺失竖向尺寸、部分家具类型和推导梁板/屋顶仍包含假定。\n',encoding='utf-8')
    write(destination/'manifest.json',index)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--destination',type=Path,default=Path('samples/handoff'))
    p.add_argument('--base-run',type=Path);p.add_argument('--villa-run',type=Path);p.add_argument('--villa-source',type=Path)
    p.add_argument('--pair-run',type=Path);a=p.parse_args()
    if a.pair_run:pair(a.destination,a.pair_run)
    else:
        if not all((a.base_run,a.villa_run,a.villa_source)):p.error('Provide --base-run --villa-run --villa-source')
        prepare(a.base_run,a.villa_run,a.villa_source,a.destination)

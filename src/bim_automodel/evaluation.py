"""Independent reference matching; prediction pipeline never imports references."""
from __future__ import annotations
from collections import Counter
import csv
import json
from pathlib import Path
import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.geometry import Polygon
import yaml
from .common import CATEGORIES, EXTENDED_CATEGORIES, MEASURABLE_CATEGORIES, dump_json, write_csv, finite_number, sha256
from .preview import render_plan

FIELDS = ('length_mm', 'width_mm', 'height_mm', 'z_mm')


def measured_value(row,field):
    if row.get('modeling_basis','').startswith(('inferred_','assumed_')):return None
    if any(e.get('field')==field and e.get('source_type')=='DEMO_PARAMETER' for e in row.get('dimension_evidence',[])):
        return None
    return row.get(field)


def polygon(row):
    points = row.get('footprint_mm')
    if isinstance(points, str):
        points = json.loads(points) if points else None
    if points:
        holes=row.get('footprint_holes_mm',[])
        if isinstance(holes,str):holes=json.loads(holes) if holes else []
        p = Polygon(points,holes)
        if p.is_valid and p.area > 0:
            return p
    # CSV references may omit vertices: rebuild from documented local origin and angle.
    import math
    x, y, l, w = [row.get(k) for k in ('x_mm','y_mm','length_mm','width_mm')]
    if not all(finite_number(v) for v in (x,y,l,w)) or l <= 0 or w <= 0:
        return None
    t = math.radians(row.get('rotation_deg') or 0)
    return Polygon([(x + a*math.cos(t)-b*math.sin(t), y+a*math.sin(t)+b*math.cos(t)) for a,b in [(0,0),(l,0),(l,w),(0,w)]])


def match(predictions, truth, minimum_iou=.5):
    matches = []
    unmatched_p, unmatched_t = set(range(len(predictions))), set(range(len(truth)))
    for category in (*MEASURABLE_CATEGORIES, 'unknown'):
        pi = [i for i, p in enumerate(predictions) if p['category'] == category]
        ti = [i for i, t in enumerate(truth) if t['category'] == category]
        if not pi or not ti:
            continue
        scores = np.zeros((len(pi),len(ti)))
        valid = np.zeros_like(scores,dtype=bool)
        for a,i in enumerate(pi):
            p = predictions[i]
            ppoly = polygon(p)
            for b,j in enumerate(ti):
                t = truth[j]
                if p.get('case_id') != t.get('case_id') or p.get('storey_id') != t.get('storey_id'):
                    continue
                tpoly = polygon(t)
                if ppoly is None or tpoly is None:
                    continue
                overlap = ppoly.intersection(tpoly).area / ppoly.union(tpoly).area
                if overlap >= minimum_iou:
                    valid[a,b] = True
                    scores[a,b] = min(len(pi),len(ti)) + 1 + overlap  # cardinality before overlap
        for a,b in zip(*linear_sum_assignment(-scores)):
            if valid[a,b]:
                i,j=pi[a],ti[b]
                matches.append((i,j,float(scores[a,b]-(min(len(pi),len(ti))+1))))
                unmatched_p.remove(i); unmatched_t.remove(j)
    return matches, sorted(unmatched_p), sorted(unmatched_t)


def metrics(predictions, truth, minimum_iou=.5):
    matched, fp, fn = match(predictions, truth, minimum_iou)
    rows=[]
    extra=[c for c in EXTENDED_CATEGORIES if any(p['category']==c for p in [*predictions,*truth])]
    for category in (*CATEGORIES, *extra, 'overall'):
        good=[(i,j,s) for i,j,s in matched if category=='overall' or truth[j]['category']==category]
        nfp=sum(category=='overall' or predictions[i]['category']==category for i in fp)
        nfn=sum(category=='overall' or truth[j]['category']==category for j in fn)
        tp=len(good)
        precision=tp/(tp+nfp) if tp+nfp else None
        recall=tp/(tp+nfn) if tp+nfn else None
        f1=2*tp/(2*tp+nfp+nfn) if 2*tp+nfp+nfn else None
        row=dict(category=category,tp=tp,fp=nfp,fn=nfn,precision=precision,recall=recall,f1=f1,
                 low_f1_analysis_required=f1 is not None and f1<.6)
        for field in FIELDS:
            errors=[abs(measured_value(predictions[i],field)-truth[j][field]) for i,j,_ in good
                    if finite_number(measured_value(predictions[i],field)) and finite_number(truth[j].get(field))]
            denominator=sum(finite_number(t.get(field)) and (category=='overall' or t['category']==category) for t in truth)
            row[field+'_mae']=sum(errors)/len(errors) if errors else None
            row[field+'_coverage']=len(errors)/denominator if denominator else None
        eligible=sum(finite_number(t.get(field)) and (category=='overall' or t['category']==category) for t in truth for field in FIELDS)
        correct=sum(finite_number(measured_value(predictions[i],field)) and finite_number(truth[j].get(field)) and abs(measured_value(predictions[i],field)-truth[j][field])<=2
                    for i,j,_ in good for field in FIELDS)
        row['information_fields_evaluable']=eligible
        row['information_fields_correct_within_2mm']=correct
        row['information_extraction_accuracy']=correct/eligible if eligible else None
        rows.append(row)
    return rows,matched,fp,fn


def load_reference(path):
    path=Path(path)
    if path.suffix.lower()=='.json':
        rows=json.loads(path.read_text(encoding='utf-8'))
    else:
        with path.open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.DictReader(f))
        for row in rows:
            for k in (*FIELDS,'x_mm','y_mm','rotation_deg'):
                row[k]=float(row[k]) if row.get(k) else None
    if not isinstance(rows,list):
        raise ValueError('Reference must be an array of components')
    for row in rows:
        if not row.get('case_id') or not row.get('storey_id') or row.get('category') not in MEASURABLE_CATEGORIES or polygon(row) is None:
            raise ValueError('Reference requires case_id, storey_id, known category and valid footprint')
    return rows


def evaluate_run(run, references):
    run=Path(run)
    manifest=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
    cfg=yaml.safe_load((run/'evaluation.yaml').read_text(encoding='utf-8'))
    out=run/'evaluation'
    if out.exists():
        # Preserve repeated evaluations rather than overwrite previous reports.
        from uuid import uuid4
        out=run/f'evaluation_{uuid4().hex[:8]}'
    out.mkdir()
    all_pred, all_truth, failures, match_rows, ref_manifest = [],[],[],[],[]
    for path in references:
        loaded=load_reference(path)
        all_truth.extend(loaded)
        ref_manifest.append(dict(path=str(Path(path).resolve()),sha256=sha256(path)))
    dump_json(out/'reference_snapshot.json',all_truth)
    supplied={t['case_id'] for t in all_truth}
    for case in manifest['cases']:
        p=run/'cases'/case['case_id']/'predictions.json'
        if case['case_id'] in supplied and p.exists():
            all_pred.extend(json.loads(p.read_text(encoding='utf-8')))
    run_cases={c['case_id'] for c in manifest['cases']}
    if supplied-run_cases:
        raise ValueError(f'Reference cases not in run: {supplied-run_cases}')
    rows, matched, fp, fn=metrics(all_pred,all_truth,float(cfg['minimum_iou']))
    def failure(kind,pred=None,truth=None,detail=''):
        c=pred or truth
        case_id=c['case_id']
        item=dict(failure_id=f'F{len(failures)+1:04d}',case_id=case_id,run_id=manifest['run_id'],
            sheet_id=c.get('source_file',''),component_id=c['component_id'],category=c['category'],failure_type=kind,
            raw_prediction=pred,ground_truth=truth,root_cause='待人工复核：'+detail,
            improvement='依据原始图纸核验后填写；不可修改原预测冒充自动结果。',screenshot_path='')
        case_dir=run/'cases'/case_id
        if (case_dir/'entities.json').exists():
            drawing=json.loads((case_dir/'entities.json').read_text(encoding='utf-8'))
            image=out/f'{item["failure_id"]}.png'
            render_plan(drawing,[p for p in all_pred if p['case_id']==case_id],image,focus=c)
            item['screenshot_path']=str(image.relative_to(run))
        failures.append(item)
    truth_to_pred={(all_truth[j]['case_id'],all_truth[j]['storey_id'],all_truth[j]['component_id']):all_pred[i]['component_id'] for i,j,_ in matched}
    for i,j,score in matched:
        p,t=all_pred[i],all_truth[j]
        match_rows.append(dict(prediction_id=p['component_id'],reference_id=t['component_id'],case_id=t['case_id'],category=t['category'],iou=score))
        for field in FIELDS:
            if finite_number(measured_value(p,field)) and finite_number(t.get(field)) and abs(p[field]-t[field])>cfg['failure_dimension_threshold_mm']:
                failure('dimension_error',p,t,f'{field} 超过冻结阈值')
        if p['geometry_status']!='resolved':
            failure('unresolved_geometry',p,t,','.join(p.get('warnings',[])) or '输入尺寸不完整')
        if p['category'] in ('door','window') and t.get('host_id'):
            expected_host=truth_to_pred.get((t['case_id'],t['storey_id'],t['host_id']))
            if p.get('host_id')!=expected_host or expected_host is None:
                failure('host_relation_error',p,t,'所属墙与参考不符')
    confusion_p,confusion_t=set(),set()
    for i in fp:
        p=all_pred[i];pp=polygon(p)
        if pp is None:continue
        candidates=[]
        for j in fn:
            t=all_truth[j];tp=polygon(t)
            if j in confusion_t or p['category']==t['category'] or (p['case_id'],p['storey_id'])!=(t['case_id'],t['storey_id']) or tp is None:continue
            iou=pp.intersection(tp).area/pp.union(tp).area
            if iou>=cfg['minimum_iou']:candidates.append((iou,j))
        if candidates:
            _,j=max(candidates);confusion_p.add(i);confusion_t.add(j)
            failure('category_confusion',p,all_truth[j],'空间重叠但类别不一致；指标仍按 FP 和 FN 统计')
    for i in fp:
        if i in confusion_p:continue
        failure('false_positive',pred=all_pred[i],detail='类别或空间匹配未通过')
    for j in fn:
        if j in confusion_t:continue
        failure('false_negative',truth=all_truth[j],detail='未找到同类同层的空间匹配预测')
    for case in manifest['cases']:
        if case['case_id'] not in supplied:continue
        validation=run/'cases'/case['case_id']/'validation.json'
        if validation.exists() and not json.loads(validation.read_text(encoding='utf-8'))['passed']:
            # Validation report is separate, never manufactured as component failures.
            pass
    for row in rows: row['run_id']=manifest['run_id']
    write_csv(out/'metrics.csv',rows)
    write_csv(out/'matches.csv',match_rows,fields=['prediction_id','reference_id','case_id','category','iou'])
    comparison=[]
    for i,j,score in [*matched,*[(i,None,None) for i in fp],*[(None,j,None) for j in fn]]:
        pred=all_pred[i] if i is not None else {};truth=all_truth[j] if j is not None else {};source=pred or truth
        row=dict(case_id=source['case_id'],storey_id=source['storey_id'],category=source['category'],
            match_status='TP' if i is not None and j is not None else ('FP' if i is not None else 'FN'),
            prediction_id=pred.get('component_id'),reference_id=truth.get('component_id'),iou=score,
            confidence=pred.get('semantic_confidence'),confidence_basis=pred.get('confidence_basis'),
            geometry_status=pred.get('geometry_status'),ifc_guid=pred.get('ifc_guid'),
            predicted_host=pred.get('host_id'),reference_host=truth.get('host_id'))
        for field in ('x_mm','y_mm',*FIELDS,'rotation_deg'):
            pv,tv=measured_value(pred,field),truth.get(field)
            row.update({f'prediction_{field}':pred.get(field),f'reference_{field}':tv,
                f'absolute_error_{field}':abs(pv-tv) if finite_number(pv) and finite_number(tv) else None,
                f'assumed_{field}':pred.get(field) is not None and pv is None})
        comparison.append(row)
    write_csv(out/'component_comparison.csv',comparison)
    write_csv(out/'failures.csv',failures,fields=['failure_id','case_id','run_id','sheet_id','component_id','category','failure_type','screenshot_path','raw_prediction','ground_truth','root_cause','improvement'])
    dump_json(out/'failures.json',failures)
    synthetic=any(str(t.get('dataset_kind','')).startswith('synthetic') for t in all_truth) or any(str(c['dataset_kind']).startswith('synthetic') for c in manifest['cases'] if c['case_id'] in supplied)
    dump_json(out/'evaluation_manifest.json',dict(run_id=manifest['run_id'],reference_sources=ref_manifest,
        matched_case_ids=sorted(supplied),unevaluated_case_ids=sorted(run_cases-supplied),
        synthetic_reference=synthetic,formal_evaluation=False,thresholds=cfg,
        limitations=['2D one-to-one same-category IoU matching; no engineering correctness certification.',
        'Dimension coverage denominator includes all known reference values, not just successful predictions.',
        'Confidence is a rule score or model self-report, not calibrated probability.',
        'Demonstration parameters are excluded from dimension errors and correctness; their missing coverage remains visible.']))
    lines=['# 自动评测报告', '', f'运行：{manifest["run_id"]}',
        '数据：合成开发样例，不能计作真实工程识别结果。' if synthetic else '数据：用户提供参考；来源及独立标注情况需人工确认。',
        '', '| 类别 | TP | FP | FN | F1 | 高度误差 mm | 高度覆盖率 |', '|---|---:|---:|---:|---:|---:|---:|']
    for r in rows:
        lines.append(f'| {r["category"]} | {r["tp"]} | {r["fp"]} | {r["fn"]} | {r["f1"]} | {r["height_mm_mae"]} | {r["height_mm_coverage"]} |')
    low=[]
    for row in rows:
        if not row['low_f1_analysis_required']:continue
        problems=[f for f in failures if row['category']=='overall' or f['category']==row['category']]
        warnings=Counter(w for f in problems for w in (f.get('raw_prediction') or {}).get('warnings',[]))
        entry=dict(category=row['category'],f1=row['f1'],tp=row['tp'],fp=row['fp'],fn=row['fn'],
            observed_failure_types=dict(Counter(f['failure_type'] for f in problems)),observed_warnings=dict(warnings),
            analysis='实际匹配失败包含上述误报/漏报及源图检查提示；请结合失败截图核查类别、标注归属和几何覆盖。'
                '该自动归因只是可复核线索，不冒充已完成的人工工程诊断。')
        low.append(entry)
        lines.extend(['',f'F1 < 0.6：{row["category"]}，TP={row["tp"]}、FP={row["fp"]}、FN={row["fn"]}。',
            f'实际问题类型：{entry["observed_failure_types"]}；源图检查提示：{dict(warnings)}。',entry['analysis']])
    write_csv(out/'low_f1_analysis.csv',low)
    lines.extend(['',f'本次检测到 {len(failures)} 条待分析问题记录。同一构件可有不同问题；记录数不等于独立失败场景数。',
        '失败截图由解析图元绘制；归因和改进栏需要人工复核。',
        '未凑满 10 例时如实保留数量；压力样例名称不作为已发生失败的证据。',
        '演示假定不计为原图尺寸提取成功。工程参考来源及实际人工基线需单独核实；调用情况以本次 llm_log.json 为准。'])
    (out/'report.md').write_text('\n'.join(lines),encoding='utf-8')
    return out

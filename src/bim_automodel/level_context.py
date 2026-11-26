"""Contextual elevation hypotheses, independent of drawing names/coordinates.

CAD XY units and elevation display units are separate. A unitless value is used
only when multiple floor sheets support one monotone, physically plausible
sequence. All such decisions remain inferred, with local datums kept separately.
"""
from collections import Counter
from itertools import product
import math
import re
import unicodedata
from shapely.geometry import Point, Polygon

LOCAL = re.compile(r'室外|屋面|屋顶|屋脊|檐口|露台|平台|台阶|梁底|吊顶|OUTDOOR|TERRACE|RIDGE|EAVE|ROOF', re.I)
ELEVATION = re.compile(r'(?:标高|ELEVATION|FLOOR\s*LEVEL)\s*[:=：]?\s*([+±−-]?\d+(?:\.\d+)?)\s*(mm|cm|m|毫米|厘米|米)?', re.I)


def positioned_datums(drawing, metadata):
    regions = [r for r in [*metadata.get('available_regions', []), *metadata.get('ignored_regions', [])] if r.get('boundary_mm')]
    texts = [e for e in drawing['entities'] if e.get('text') and e.get('points_mm') and not e.get('native_elevation')]
    rows = []
    for e in drawing['entities']:
        if not e.get('points_mm'): continue
        text = unicodedata.normalize('NFKC', e.get('text', '')).replace('\\P', ' ')
        match = ELEVATION.search(text)
        if not match or re.search(r'示例|图例|EXAMPLE|LEGEND', text, re.I): continue
        value = float(match[1].replace('±', '').replace('−', '-'))
        if not math.isfinite(value): continue
        point = e['points_mm'][0][:2]
        scopes = [r for r in regions if Polygon(r['boundary_mm']).covers(Point(point))]
        sid = scopes[0]['label'] if len(scopes) == 1 else e.get('storey_id')
        if not sid and len(metadata.get('storeys', [])) == 1: sid = metadata['storeys'][0]['label']
        if not sid: continue
        # A nearby outdoor label qualifies only if it is competitive with the
        # closest meaningful room label, within a bounded local neighborhood.
        nearby = sorted((math.dist(point, t['points_mm'][0][:2]), t['text']) for t in texts
                        if t['entity_id'] != e['entity_id'] and
                        t.get('source_file',drawing['source_file']) == e.get('source_file',drawing['source_file']) and
                        (not t.get('storey_id') or t['storey_id']==sid) and
                        re.search(r'室|厅|廊|屋面|屋顶|平台|露台|ROOM|HALL|ROOF|TERRACE', t['text'], re.I))
        local = bool(LOCAL.search(text))
        context = []
        if nearby:
            radius=4000. if LOCAL.search(nearby[0][1]) else 10000.
            context = [t for distance, t in nearby if distance <= min(radius, nearby[0][0] * 1.25 + 100.)]
            local = local or any(LOCAL.search(t) for t in context)
        unit = match[2]
        factor = {'mm': 1., 'cm': 10., 'm': 1000., '毫米': 1., '厘米': 10., '米': 1000.}.get((unit or '').lower())
        rows.append(dict(entity_id=e['entity_id'], uid=e['uid'], source_file=e.get('source_file', drawing['source_file']),
                         text=text, position_mm=point, floor_label=sid, raw_value=value,
                         explicit_factor=factor, local=local, nearby_labels=context))
    return rows


def infer_floor_datums(drawing, metadata, floor_key):
    rows = positioned_datums(drawing, metadata)
    levels = [l for l in metadata.get('storeys', []) if isinstance(floor_key(l['label']), int)]
    levels.sort(key=lambda l: floor_key(l['label']))
    report = dict(version='contextual-elevations-v1', datums=rows, accepted=[], reason=None, verified=False)
    if len(levels) < 3:
        report['reason'] = 'At least three named floors required for unitless sequence inference.'
        return report
    candidates = []
    for level in levels:
        local = [r for r in rows if r['floor_label'] == level['label'] and not r['local']]
        counts = Counter(r['raw_value'] for r in local)
        if not counts:
            report['reason'] = 'No unambiguous indoor elevation on every floor.'
            return report
        # Repeated independent annotations beat an isolated entrance/local zero.
        best = max(counts.values())
        candidates.append([next(r for r in local if r['raw_value']==value) for value in counts if counts[value]==best])
    if math.prod(len(c) for c in candidates) > 512:
        report['reason'] = 'Elevation alternatives exceed bounded search budget.'
        return report
    solutions = {}
    for selected in product(*candidates):
        for factor in (1., 10., 1000.):
            values = tuple(r['raw_value'] * (r['explicit_factor'] or factor) for r in selected)
            rises = [b-a for a, b in zip(values, values[1:])]
            if not all(1500 <= rise <= 12000 for rise in rises): continue
            if not all(-100000 <= v <= 300000 for v in values): continue
            solutions.setdefault(values, (factor, selected))
    if len(solutions) != 1:
        report['reason'] = 'Ambiguous or implausible floor sequence; defaults retained.'
        return report
    values, (factor, selected) = next(iter(solutions.items()))
    for level, value, chosen in zip(levels, values, selected):
        refs = [r for r in rows if r['floor_label'] == level['label'] and not r['local'] and
                abs(r['raw_value'] * (r['explicit_factor'] or factor) - value) < 1.]
        report['accepted'].append(dict(field='elevation_mm', value_mm=value, floor_key=floor_key(level['label']), all_floors=False,
            source_file=chosen['source_file'], entity_ids=sorted({r['entity_id'] for r in refs}), source_entity_paths=sorted({r['uid'] for r in refs}),
            text='; '.join(r['text'] for r in refs), source_type='CONTEXTUAL_ANNOTATION', independently_verified=False,
            inferred=True, display_factor_to_mm=factor, matched_text=chosen['text'],
            association_basis='Unique monotone sequence across at least three named floor sheets; outdoor/roof datums excluded. Display unit remains a convention hypothesis.'))
    report.update(reason='Unique cross-floor sequence', display_factor_to_mm=factor)
    return report


def reconcile_full_height_members(components, metadata):
    """Classroom extension of repeated nominal full-height members only.

The source dimension is preserved in evidence; a repeated short partition, a
schedule dimension, and members on local Z offsets are never stretched.
"""
    decisions = []
    for level in metadata.get('storeys', []):
        if not level.get('height_evidence') and not level.get('height_inferred'): continue
        members = [c for c in components if c['storey_id'] == level['label'] and c['category'] in ('wall', 'column') and
                   abs(c['z_mm'] - level['elevation_mm']) < 1.]
        heights = Counter(round(c['height_mm'], 1) for c in members)
        if not heights or len(members) < 5: continue
        nominal, count = heights.most_common(1)[0]
        target = level['height_mm']
        if count < len(members)*.65 or nominal < 2400 or not nominal+100 < target <= nominal*1.8: continue
        for c in members:
            if abs(c['height_mm']-nominal) > 1: continue
            refs = [e for e in c['dimension_evidence'] if e['field'] == 'height_mm']
            if any(e['source_type'] not in ('CUSTOM_OBJECT', 'DEMO_PARAMETER') for e in refs): continue
            c['source_height_mm'] = nominal
            c.setdefault('source_dimension_evidence', []).extend(refs)
            c['height_mm'] = target
            c['dimension_evidence'] = [e for e in c['dimension_evidence'] if e['field'] != 'height_mm'] + [dict(
                field='height_mm', value=target, source_type='DEMO_PARAMETER', source_file=c['source_file'], entity_ids=[],
                calculation='Repeated nominal full-height member extended to annotated floor span; original source height archived. Layout hypothesis, not measured member height.')]
            c.setdefault('modeling_assumptions', []).append(dict(parameter='full_height_extension_mm', value=target,
                original_source_value_mm=nominal, verified=False, reason='repeated_nominal_members_and_annotated_floor_span'))
            c['warnings'].append('SOURCE_HEIGHT_EXTENDED_TO_FLOOR_SPAN_REQUIRES_REVIEW')
            decisions.append(dict(component_id=c['component_id'], source_height_mm=nominal, assumed_height_mm=target, verified=False))
    metadata['full_height_reconciliation'] = decisions
    return decisions

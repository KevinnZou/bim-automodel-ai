"""Measured pillow/cover and repeated backrest symbols, independent of names.

These are plan hypotheses, not calibrated classifications. Source XY is retained;
incomplete or conflicting symbols stay unknown. All vertical sizes are assumed.
"""
from collections import Counter
import math

from shapely.geometry import LineString, Polygon
from shapely.ops import split


def rectangular_features(item):
    from .interior import polygon_of
    outline = polygon_of(item)
    if outline.is_empty or not outline.is_valid:
        return None
    rect = outline.minimum_rotated_rectangle
    if outline.area / rect.area < .975:
        return None
    xy = list(rect.exterior.coords)
    length, a, b = max((math.dist(a, b), a, b) for a, b in zip(xy, xy[1:]))
    width = min(math.dist(a, b) for a, b in zip(xy, xy[1:]))
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    center = rect.centroid

    def local(p):
        x, y = p[0] - center.x, p[1] - center.y
        return x * ux + y * uy, -x * uy + y * ux

    segments = []
    for line in item.get('symbol_lines_mm', []):
        for p, q in zip(line, line[1:]):
            if math.dist(p, q) > 2:
                segments.append((local(p), local(q), p, q))
    return dict(outline=outline, rect=rect, length=length, width=width,
                ux=ux, uy=uy, center=center, local=local, segments=segments)


def bed_symbol(item):
    f = rectangular_features(item)
    if not f:
        return None
    length, width = f['length'], f['width']
    if not 1100 <= length <= 2400 or not 450 <= width <= 1800 or not 1.6 <= length / width <= 4:
        return None
    tolerance = max(3., width * .025)
    chords = []
    for a, b, p, q in f['segments']:
        # A transverse pillow band must end at both sides of the outer bed.
        if abs(a[0] - b[0]) > tolerance:
            continue
        if abs(abs(a[1] - b[1]) - width) > tolerance * 2:
            continue
        t = (a[0] + b[0]) / 2
        head_fraction = .5 - abs(t) / length
        if .07 <= head_fraction <= .32:
            chords.append((t, p, q))
    matches = []
    for t, p, q in chords:
        head_sign = 1 if t > 0 else -1
        for a, b, _, _ in f['segments']:
            if abs(a[0] - b[0]) < length * .5 or abs(a[1] - b[1]) < width * .75:
                continue
            near, far = sorted((a, b), key=lambda v: abs(v[0] - t))
            if abs(near[0] - t) > tolerance * 3 or abs(far[0] + head_sign * length / 2) > length * .1:
                continue
            if any(abs(abs(v[1]) - width / 2) > tolerance * 2 for v in (near, far)):
                continue
            # Keep the head side only: the source chord establishes its location.
            dx, dy = q[0] - p[0], q[1] - p[1]
            cut = LineString([(p[0] - dx, p[1] - dy), (q[0] + dx, q[1] + dy)])
            pieces = list(split(f['outline'], cut).geoms)
            pillow = [part for part in pieces if .06 < part.area / f['outline'].area < .34
                      and f['local'](part.centroid.coords[0])[0] * head_sign > abs(t)]
            if len(pillow) != 1:
                continue
            head = []
            for v in f['rect'].exterior.coords[:-1]:
                if f['local'](v)[0] * head_sign > length * .49:
                    head.append(list(v))
            if len(head) == 2:
                matches.append((pillow[0], head))
    if len(matches) != 1:
        return None
    pillow, head = matches[0]
    return dict(rule='pillow_band_and_diagonal_bed_cover',
                measured_length_mm=round(length, 2), measured_width_mm=round(width, 2),
                pillow_outline_mm=[list(p) for p in pillow.exterior.coords[:-1]], head_edge_mm=head,
                verified=False)


def backrest_symbol(item):
    f = rectangular_features(item)
    if not f:
        return None
    length, width = f['length'], f['width']
    if not 250 <= width <= 650 or length > 750 or length / width > 1.4:
        return None
    interior = []
    for a, b, p, q in f['segments']:
        line = LineString([p, q])
        if line.difference(f['outline'].boundary.buffer(3)).length < width * .5:
            continue
        # Both axis choices are needed for square seats, rotations and mirrors.
        for axis, span, across in ((0, width, length), (1, length, width)):
            t = (a[axis] + b[axis]) / 2
            if abs(a[axis] - b[axis]) > 3 or abs(abs(a[1-axis] - b[1-axis]) - span) > 6:
                continue
            inset = across / 2 - abs(t)
            if across * .04 <= inset <= across * .2:
                interior.append((line, f))
    # A bare rectangle, an X, or a cabinet full of dividers has no unique back.
    if len(interior) != 1:
        return None
    line, f = interior[0]
    ink = [LineString(l) for l in item.get('symbol_lines_mm', []) if len(l) > 1]
    from shapely.ops import unary_union
    extra = unary_union(ink).difference(f['outline'].boundary.buffer(3).union(line.buffer(3)))
    if extra.length > length * .1:
        return None
    return dict(back_edge_mm=[list(p) for p in line.coords], verified=False)


def apply_plan_symbols(result):
    items = result['items']
    decisions = []

    def infer(item, kind, evidence):
        evidence = dict(evidence, source_entity_ids=item['source_entity_ids'])
        item.update(furniture_kind=kind, type_basis='plan_symbol_inference_requires_review',
                    plan_symbol_evidence=evidence)
        item['warnings'] = [w for w in item['warnings'] if w != 'FURNITURE_TYPE_UNCERTAIN']
        item['warnings'].append('FURNITURE_TYPE_INFERRED_REQUIRES_REVIEW')
        decisions.append(dict(component_id=item['component_id'], kind=kind, **evidence))

    for item in items:
        if item['furniture_kind'] == 'unknown':
            evidence = bed_symbol(item)
            if evidence:
                infer(item, 'bed', evidence)
    seats = [(i, backrest_symbol(i)) for i in items if i['furniture_kind'] == 'unknown']
    seats = [(i, e) for i, e in seats if e]
    # Repetition is local to the same floor and source room. No isolated small
    # drawer box is promoted solely because it resembles a square chair.
    from shapely import STRtree
    features = [rectangular_features(item) for item, _ in seats]
    tree = STRtree([f['center'] for f in features])
    for index, (item, evidence) in enumerate(seats):
        f = features[index]
        peers = []
        for neighbor in tree.query(f['center'].buffer(2500)):
            other, _ = seats[neighbor]
            if other['storey_id'] != item['storey_id'] or other.get('space_id') != item.get('space_id'):
                continue
            g = features[neighbor]
            if abs(f['length'] - g['length']) > 20 or abs(f['width'] - g['width']) > 20:
                continue
            distance = f['center'].distance(g['center'])
            if .9 * f['width'] <= distance <= 2500:
                peers.append(other['component_id'])
        if len(peers) >= 3:
            infer(item, 'chair', dict(evidence, rule='repeated_small_seat_with_unique_backrest',
                                      nearby_matching_seat_ids=sorted(peers)))
    result['plan_symbol_refinement'] = dict(version='plan-symbols-v1', decisions=decisions,
        inferred_counts=dict(Counter(d['kind'] for d in decisions)), confidence_is_calibrated=False)

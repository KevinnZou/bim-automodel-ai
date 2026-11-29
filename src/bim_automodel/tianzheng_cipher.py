"""Bounded Tianzheng v10 string-field reader.

Pair encoding and field order were cross-checked against ACadSharp PR #1310
(TgDataEncrypt/TchWall/TchOpening, revision d63a207). This implementation reads
LibreDWG's archived object bits, validates every field, and never uses a file
name or a drawing-specific GUID/key/coordinate table.
https://github.com/DomCR/ACadSharp/pull/1310
"""
from __future__ import annotations
import math
import re
from shapely.geometry import Polygon
from .tianzheng import Bits, _finite
from .recognition import rectangle


def text(bits):
    size = bits.bs()
    if not 0 <= size <= 4096:
        raise ValueError('Oversized Tianzheng string')
    return bits.raw(size * 2).decode('utf-16le')


def scalar(value, xor):
    # The two padding characters are at original indices 0 and 2.
    if len(value) < 6 or len(value) % 2 or any(not 223 <= ord(c) < 249 for c in value):
        raise ValueError('Unsupported Tianzheng scalar alphabet')
    decoded = ''.join(chr(((ord(value[i])-223)*26+ord(value[i+1])-223)^xor)
                      for i in range(0, len(value), 2))
    number = decoded[1:2] + decoded[3:]
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?', number):
        raise ValueError('Invalid Tianzheng numeric string')
    result = float(number)
    if not math.isfinite(result):
        raise ValueError('Nonfinite Tianzheng scalar')
    return result


def fields(raw):
    b = Bits(raw)
    if not raw.upper().startswith('0A11'):
        raise ValueError('Unsupported Tianzheng string-field header')
    marker = ''.join(f'{c:08b}' for c in 'TDBXDATAMAP_BLOCK_END_'.encode('utf-16le'))
    if b.data.count(marker) != 1:
        raise ValueError('Missing or ambiguous Tianzheng property boundary')
    b.offset = b.data.index(marker) + len(marker)
    values = []
    # Class identifier, then the class's sequential numeric/text fields.
    guid = text(b)
    if not re.fullmatch(r'\{[0-9A-Fa-f-]{36}\}', guid):
        raise ValueError('Invalid Tianzheng class identifier')
    for _ in range(64):
        at = b.offset
        try:
            value = text(b)
        except (ValueError, UnicodeError):
            break  # The trailing handle section is not a string field.
        values.append((at, value))
    return values


def numbers(values, indices):
    matches = []
    for xor in (9, 10):
        try:
            decoded = [scalar(values[i][1], xor) for i in indices]
            matches.append((decoded, xor))
        except (ValueError, IndexError):
            pass
    if len(matches) != 1:
        raise ValueError('Ambiguous or unsupported Tianzheng numeric context')
    return matches[0]


def stream_start(raw):
    b = Bits(raw)
    # The inline geometry ends exactly at the first framed class GUID.
    for offset in range(16, min(len(b.data)-618, 1200)):
        b.offset = offset
        if b.bs() != 38:
            continue
        if re.fullmatch(r'\{[0-9A-Fa-f-]{36}\}', b.raw(76).decode('utf-16le', errors='replace')):
            return offset
    raise ValueError('Tianzheng inline/string boundary not found')


def inline_points(raw, count, starts):
    end = stream_start(raw)
    b = Bits(raw)
    matches = []
    # Versioned class headers have fixed bit lengths. A free search can also
    # match inside a negative coordinate's last byte (false y=1), so only class
    # header boundaries are permitted, even when several runs end correctly.
    for offset in starts:
        b.offset = offset
        try:
            result = []
            for _ in range(count):
                y, z, x = (b.bd() for _ in range(3))
                result.append([x, y, z])
            if b.offset != end or not _finite(v for p in result for v in p):
                continue
            if any(0 < abs(v) < 1e-100 for p in result for v in p) or any(abs(p[2])>100000 for p in result):
                continue
            matches.append((offset, result))
        except ValueError:
            continue
    if len(matches) != 1:
        raise ValueError('Ambiguous Tianzheng inline geometry')
    return matches[0]


def decode_wall(raw):
    values = fields(raw)
    (left, right, height), xor = numbers(values, (3, 4, 5))
    offset, (start, end) = inline_points(raw, 2, (34,))
    x, y, z = start
    ex, ey, ez = end
    length = math.hypot(ex-x, ey-y)
    if not (1<=length<=2_000_000 and abs(z-ez)<.01 and 0<=left<=1000 and
            0<=right<=1000 and 5<=left+right<=2000 and 50<=height<=20000):
        raise ValueError('Invalid v10 wall dimensions')
    nx, ny = -(ey-y)/length, (ex-x)/length
    points = [[x-nx*right, y-ny*right, z], [ex-nx*right, ey-ny*right, z],
              [ex+nx*left, ey+ny*left, z], [x+nx*left, y+ny*left, z]]
    return dict(category='wall', points=points, height=height, z=z, axis=[start,end],
                layout=f'v10-cipher-axis-widths-xor{xor}', field_offsets=dict(axis=offset,
                left_width=values[3][0], right_width=values[4][0], height=values[5][0]))


def decode_opening(raw):
    values = fields(raw)
    (length, half, height, angle), xor = numbers(values, (1, 2, 3, 4))
    offset, points = inline_points(raw, 2, (34,52))
    x, y, z = points[0]
    if not (50<=length<=20000 and 2.5<=half<=1000 and 50<=height<=20000 and abs(angle)<=2*math.pi+.001):
        raise ValueError('Invalid v10 opening dimensions')
    b = Bits(raw)
    terms = {'普通窗':'window','平开窗':'window','推拉窗':'window','凸窗':'window',
             '普通门':'door','防火门':'door','隔断门':'door','电梯门':'door','推拉门':'door'}
    found = [(term, cat) for term,cat in terms.items() if b.contains(term)]
    categories = {cat for _,cat in found}
    category = next(iter(categories)) if len(categories)==1 else 'unknown'
    ux, uy = math.cos(angle), math.sin(angle)
    footprint = [[x+ux*a-uy*c, y+uy*a+ux*c, z] for a,c in
                 [(-length/2,-half),(length/2,-half),(length/2,half),(-length/2,half)]]
    return dict(category=category, points=footprint, height=height, z=z,
                layout=f'opening-v10-cipher-xor{xor}', family=';'.join(term for term,_ in found),
                field_offsets=dict(center=offset, length=values[1][0], half_depth=values[2][0],
                                   height=values[3][0], angle=values[4][0]))


def decode_column(raw):
    values = fields(raw)
    (height,), xor = numbers(values, (1,))
    end = stream_start(raw)
    b = Bits(raw)
    matches = []
    # Four source vertices: raw x/y and BitDouble bulge. No inferred rectangle.
    for offset in range(max(16,end-4*194), end-4*130+1):
        b.offset = offset
        try:
            points = [[b.rd(), b.rd(), b.bd()] for _ in range(4)]
            if b.offset!=end or not _finite(v for p in points for v in p) or any(abs(p[2])>1e-9 for p in points):
                continue
            geometry = rectangle(points)
            if geometry and 25<=min(geometry['length_mm'],geometry['width_mm']) and max(geometry['length_mm'],geometry['width_mm'])<=10000:
                matches.append((offset,points))
        except (ValueError, OverflowError):
            continue
    if len(matches)!=1 or not 50<=height<=20000:
        raise ValueError('Unsupported v10 column profile')
    offset, points = matches[0]
    return dict(category='column',points=points,height=height,z=0.,layout=f'rectangle-v10-cipher-xor{xor}',
                field_offsets=dict(profile=offset,height=values[1][0]))


def decode_text(raw, title=False):
    values = fields(raw)
    offset, (point,) = inline_points(raw,1,(42,) if title else (34,))
    value = values[1][1]
    if not value or len(value)>4096 or any(ord(c)<32 and c not in '\n\t\r' for c in value):
        raise ValueError('Invalid v10 text content')
    return dict(text=value, point=point, subtitle=values[2][1] if title else '',
                layout='v10-unicode-text',field_offsets=dict(anchor=offset,text=values[1][0]))


def decode_stair(raw):
    values = fields(raw)
    (angle,riser,tread,width,landing), xor = numbers(values,(1,2,3,4,5))
    offset,(point,) = inline_points(raw,1,(50,))
    if not (abs(angle)<=2*math.pi+.001 and 60<=riser<=250 and 150<=tread<=500 and
            500<=width<=4000 and 500<=landing<=5000):
        raise ValueError('Invalid v10 stair dimensions')
    return dict(insert_mm=point,rotation_deg=math.degrees(angle),riser_mm=riser,tread_mm=tread,
                flight_width_mm=width,landing_mm=landing,verified=False,
                layout=f'tch-v10-cipher-stair-xor{xor}',field_offsets=dict(anchor=offset,
                angle=values[1][0],riser=values[2][0],tread=values[3][0],width=values[4][0],landing=values[5][0]))

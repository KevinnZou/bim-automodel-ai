"""Technical drawing previews rendered from parsed geometry, never reference files."""
from __future__ import annotations
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from .common import COLORS


def font(size=18):
    for p in ['/Library/Fonts/Arial Unicode.ttf','/System/Library/Fonts/Supplemental/Arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def render_plan(drawing, components, path, focus=None, bounds_mm=None, show_source_text=False):
    points = [p for c in components for p in c.get('footprint_mm', [])]
    if not points:
        points = [p[:2] for e in drawing['entities'] for p in e.get('points_mm', [])]
    if not points:
        points = [(0, 0), (1, 1)]
    if focus and focus.get('footprint_mm'):
        points = focus['footprint_mm']
    xmin, xmax = min(p[0] for p in points), max(p[0] for p in points)
    ymin, ymax = min(p[1] for p in points), max(p[1] for p in points)
    pad = max(xmax - xmin, ymax - ymin, 500) * (.25 if focus else .08)
    xmin, xmax, ymin, ymax = xmin - pad, xmax + pad, ymin - pad, ymax + pad
    if bounds_mm is not None:
        xmin,ymin,xmax,ymax=bounds_mm
    size = (1400, 1000)
    scale = min(1300 / max(xmax - xmin, 1), 820 / max(ymax - ymin, 1))
    image = Image.new('RGB', size, '#ffffff')
    pen = ImageDraw.Draw(image)

    def xy(p):
        return (50 + (p[0] - xmin) * scale, 100 + (ymax - p[1]) * scale)

    pen.text((30, 20), f'Parsed DXF / {drawing["source_file"]} / {drawing["dataset_kind"]}', fill='#253848', font=font(23))
    pen.text((30, 53), 'Coordinates and outlines from input entities; labels show current predictions.', fill='#627480', font=font(17))
    for e in drawing['entities']:
        if e.get('type') in ('LINE', 'LWPOLYLINE', 'POLYLINE'):
            pts = [xy(p) for p in e.get('points_mm', [])]
            if len(pts) >= 2:
                if e.get('closed'):
                    pts.append(pts[0])
                pen.line(pts, fill='#b7c4cd', width=1)
        if show_source_text and e.get('text') and e.get('points_mm'):
            p=e['points_mm'][0]
            if xmin<=p[0]<=xmax and ymin<=p[1]<=ymax:
                pen.text(xy(p),e['text'],fill='#253848',font=font(16))
    for c in sorted(components, key=lambda x: x['category'] != 'slab'):
        pts = [xy(p) for p in c.get('footprint_mm', [])]
        if len(pts) < 3:
            continue
        color = COLORS.get(c['category'], '#bd4052')
        pen.line(pts + [pts[0]], fill=color, width=5 if focus and c['component_id'] == focus['component_id'] else 3)
        x, y = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        pen.text((x + 3, y + 3), c['label'], fill=color, font=font(17))
    legend = '  '.join(f'{category}' for category in COLORS)
    pen.text((30, 945), legend, fill='#33485c', font=font(18))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return path

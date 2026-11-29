"""Technical drawing previews rendered from parsed geometry, never reference files."""
from __future__ import annotations
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from .common import COLORS


def render_source_preview(source, output_dir):
    """Render raw CAD coordinates without assigning a physical drawing unit.

    Page dimensions control display resolution only; they do not calibrate CAD.
    Use the direct PDF backend: MuPDF's SVG reader does not render SVG CSS reliably.
    """
    import ezdxf
    from ezdxf.addons.drawing import Frontend, RenderContext, layout, pymupdf
    from ezdxf.addons.drawing.config import Configuration, BackgroundPolicy, ColorPolicy
    output_dir=Path(output_dir);output_dir.mkdir(parents=True,exist_ok=True)
    document=ezdxf.readfile(source)
    backend=pymupdf.PyMuPdfBackend()
    config=Configuration(background_policy=BackgroundPolicy.WHITE,
        color_policy=ColorPolicy.BLACK,lineweight_scaling=0,hatching_timeout=2)
    Frontend(RenderContext(document),backend,config=config).draw_layout(document.modelspace())
    page=layout.Page(180,540)
    settings=layout.Settings(min_stroke_width=.1)
    pdf=backend.get_pdf_bytes(page,settings=settings)
    (output_dir/'source-preview.pdf').write_bytes(pdf)
    target=output_dir/'source-preview.png'
    # Backend export transforms its recorder in place; rasterize the saved PDF,
    # rather than exporting the same recorder a second time at another scale.
    import pymupdf as fitz
    with fitz.open(stream=pdf,filetype='pdf') as rendered:
        factor=min(140/72,3000/max(rendered[0].rect.width,rendered[0].rect.height,1))
        rendered[0].get_pixmap(matrix=fitz.Matrix(factor,factor),alpha=False).save(target)
    return target


def font(size=18):
    for p in ['C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/arial.ttf', '/Library/Fonts/Arial Unicode.ttf','/System/Library/Fonts/Supplemental/Arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def render_plan(drawing, components, path, focus=None, bounds_mm=None, show_source_text=False):
    points = [p for c in components for p in c.get('footprint_mm', [])]
    if not points:
        points = [p[:2] for e in drawing['entities'] for p in (e.get('curve_points_mm') or e.get('points_mm', []))]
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

    def draw_path(points,color,width):
        if len(points)<2:return
        if bounds_mm is None:
            pen.line([xy(p) for p in points],fill=color,width=width)
            return
        # Fitting the selected bounds alone does not clip adjacent plans: on
        # a tall view they can still land in the unused image width.
        from shapely.geometry import LineString,box
        clipped=LineString([p[:2] for p in points]).intersection(box(xmin,ymin,xmax,ymax))
        parts=[clipped] if clipped.geom_type=='LineString' else getattr(clipped,'geoms',[])
        for part in parts:
            if part.geom_type=='LineString' and not part.is_empty:
                pen.line([xy(p) for p in part.coords],fill=color,width=width)

    pen.text((30, 20), f'Parsed DXF / {drawing["source_file"]} / {drawing["dataset_kind"]}', fill='#253848', font=font(23))
    pen.text((30, 53), 'Coordinates and outlines from input entities; labels show current predictions.', fill='#627480', font=font(17))
    for e in drawing['entities']:
        if e.get('type') in ('LINE', 'LWPOLYLINE', 'POLYLINE', 'ARC', 'CIRCLE', 'ELLIPSE', 'SPLINE'):
            pts = list(e.get('curve_points_mm') or e.get('points_mm', []))
            if len(pts) >= 2:
                if e.get('closed'):
                    pts.append(pts[0])
                draw_path(pts,'#b7c4cd',1)
        if show_source_text and e.get('text') and e.get('points_mm'):
            p=e['points_mm'][0]
            if xmin<=p[0]<=xmax and ymin<=p[1]<=ymax:
                pen.text(xy(p),e['text'],fill='#253848',font=font(16))
    for c in sorted(components, key=lambda x: x['category'] != 'slab'):
        pts = [xy(p) for p in c.get('footprint_mm', [])]
        if len(pts) < 3:
            continue
        color = COLORS.get(c['category'], '#bd4052')
        draw_path([*c['footprint_mm'],c['footprint_mm'][0]],color,5 if focus and c['component_id']==focus['component_id'] else 3)
        x, y = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        if len(components)<=80 or c.get('geometry_status')=='unresolved':
            pen.text((x + 3, y + 3), c['label'], fill=color, font=font(17))
    legend = '  '.join(f'{category}' for category in COLORS)
    pen.text((30, 945), legend, fill='#33485c', font=font(18))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return path

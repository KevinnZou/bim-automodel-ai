"""Link explicit opening schedules to plan tags; never derive sizes from codes.

Column axes follow the measured table header positions, so rotated/reflected
tables work. Header/value units are required. Width checks protect association;
only assumed heights/sills may be replaced, never measured/native dimensions.
"""
from collections import defaultdict
import math
import re
import unicodedata
from shapely.geometry import Point,Polygon

CODE=re.compile(r'(?:门|窗)?([A-Z][A-Z0-9_-]{0,19})',re.I)


def clean(text):return re.sub(r'\s+','',unicodedata.normalize('NFKC',text)).upper()


def header(text):
    t=clean(text)
    if re.fullmatch(r'门窗编号|编号|代号|型号|MARK|CODE|TYPE',t):return 'code'
    if re.match(r'窗台高|SILL',t):return 'sill'
    if re.match(r'(?:洞口|门|窗)?(?:宽度|宽|WIDTH)',t):return 'width'
    if re.match(r'(?:洞口|门|窗)?(?:高度|高|HEIGHT)',t):return 'height'


def factor(text):
    m=re.search(r'MM|CM|毫米|厘米|米|(?<![A-Z])M(?![A-Z])',clean(text))
    return {'MM':1.,'CM':10.,'M':1000.,'毫米':1.,'厘米':10.,'米':1000.}.get(m[0]) if m else None


def collect_opening_schedules(drawing):
    groups=defaultdict(list);report=dict(version='opening-schedule-v1',rows=[],conflicts=[],rejected=[],applied=[],retained=[])
    for e in drawing['entities']:
        if e.get('text') and e.get('points_mm') and not re.search(r'图例|LEGEND|EXAMPLE',e['text'],re.I):groups[e.get('source_file',drawing['source_file'])].append(e)
    found=[]
    for source,texts in groups.items():
        for anchor in (e for e in texts if header(e['text'])=='code'):
            ax,ay=anchor['points_mm'][0][:2]
            for width in (e for e in texts if header(e['text'])=='width'):
                wx,wy=width['points_mm'][0][:2];gap=math.hypot(wx-ax,wy-ay)
                if not 150<=gap<=8000:continue
                ux,uy=(wx-ax)/gap,(wy-ay)/gap
                def uv(e):
                    x,y=e['points_mm'][0][:2];x-=ax;y-=ay
                    return (x*ux+y*uy,-x*uy+y*ux)
                cols={'code':(0.,anchor),'width':(gap,width)}
                for e in texts:
                    kind=header(e['text']);x,y=uv(e)
                    if kind in ('height','sill') and abs(y)<=max(3,gap*.025) and 100<x<gap*5:
                        if kind in cols:cols[kind]=None
                        else:cols[kind]=(x,e)
                if not cols.get('height'):continue
                cols={k:v for k,v in cols.items() if v is not None};xs=sorted(v[0] for v in cols.values())
                spacing=min(b-a for a,b in zip(xs,xs[1:]))
                if spacing<100:continue
                rows=[]
                for e in texts:
                    if header(e['text']):continue
                    x,y=uv(e)
                    if abs(y)<30 or abs(y)>25000 or x<-.3*spacing or x>max(xs)+.35*spacing:continue
                    kind=min(cols,key=lambda k:abs(cols[k][0]-x))
                    if abs(cols[kind][0]-x)>.3*spacing:continue
                    row=next((r for r in rows if abs(r['y']-y)<=max(3,spacing*.02)),None)
                    if row is None:row=dict(y=y,cells=defaultdict(list));rows.append(row)
                    row['cells'][kind].append(e)
                for r in rows:
                    cells=r['cells']
                    if any(len(es)!=1 for es in cells.values()) or not all(k in cells for k in ('code','width','height')):continue
                    cells={k:es[0] for k,es in cells.items()};code=clean(cells['code']['text']);match=CODE.fullmatch(code)
                    if not match:continue
                    code=match[1];values={};evidence={}
                    for field in ('width','height','sill'):
                        if field not in cells:continue
                        value=clean(cells[field]['text']);m=re.fullmatch(r'([+\-]?\d+(?:\.\d+)?)(MM|CM|M|毫米|厘米|米)?',value)
                        unit=factor(value) or factor(cols[field][1]['text'])
                        if not m or unit is None:continue
                        number=float(m[1])*unit
                        if (field=='sill' and 0<=number<=4000) or (field!='sill' and 100<=number<=12000):
                            values[field]=number;evidence[field]=[cols[field][1]['entity_id'],cells[field]['entity_id']]
                    if not all(k in values for k in ('width','height')):
                        report['rejected'].append(dict(code=code,reason='MISSING_EXPLICIT_SCHEDULE_UNITS_OR_VALUES'));continue
                    category='door' if re.match(r'^(?:FM|LM|M|D)\d',code) else ('window' if re.match(r'^(?:LC|C|W)\d',code) else None)
                    found.append(dict(code=code,category=category,source_file=source,values_mm=values,field_entities=evidence,
                                      code_entity_id=cells['code']['entity_id'],header_entity_id=anchor['entity_id']))
    by_code=defaultdict(list)
    for row in found:by_code[(row['source_file'],row['code'])].append(row)
    for _,rows in by_code.items():
        if any(any(abs(a['values_mm'][k]-b['values_mm'][k])>1 for k in set(a['values_mm'])&set(b['values_mm'])) for a in rows for b in rows):
            report['conflicts'].append(dict(reason='CONFLICTING_OPENING_SCHEDULE',rows=rows));continue
        # Duplicate detections are harmless; collect the source references.
        report['rows'].append(rows[0])
    return report


def apply_opening_schedules(components,drawing,metadata=None):
    report=collect_opening_schedules(drawing);metadata=metadata or {}
    levels={l['label']:l for l in metadata.get('storeys',[])}
    regions={r['region_id']:Polygon(r['boundary_mm']) for r in metadata.get('available_regions',[]) if r.get('boundary_mm')}
    texts=[e for e in drawing['entities'] if e.get('text') and e.get('points_mm') and CODE.fullmatch(clean(e['text']))]
    for c in components:
        if c['category'] not in ('door','window') or c['geometry_status']!='resolved':continue
        rows=[r for r in report['rows'] if r['source_file']==c['source_file'] and r['category'] in (None,c['category'])]
        if not rows:continue
        level=levels.get(c['storey_id'],{});tx,ty=level.get('alignment',{}).get('translation_mm',[0,0]);scope=regions.get(level.get('region_id'))
        poly=Polygon(c['footprint_mm']);center=poly.centroid;hits=[]
        for row in rows:
            for e in texts:
                if e.get('source_file',drawing['source_file'])!=c['source_file'] or CODE.fullmatch(clean(e['text']))[1]!=row['code']:continue
                if e.get('storey_id') and e['storey_id']!=c['storey_id']:continue
                p=Point(e['points_mm'][0][:2])
                if scope is not None and not scope.covers(p):continue
                distance=Point(p.x+tx,p.y+ty).distance(center)
                if distance<=max(500.,max(c['length_mm'],c['width_mm'])*.75):hits.append((distance,row,e))
            if clean(c.get('label',''))==row['code']:hits.append((0.,row,None))
        if not hits:continue
        hits.sort(key=lambda h:h[0]);distance,row,tag=hits[0]
        if any(abs(other[0]-distance)<5 and other[1]['code']!=row['code'] for other in hits[1:]):
            report['retained'].append(dict(component_id=c['component_id'],reason='AMBIGUOUS_NEARBY_OPENING_TAGS'));continue
        if abs(max(c['length_mm'],c['width_mm'])-row['values_mm']['width'])>max(20,row['values_mm']['width']*.02):
            report['retained'].append(dict(component_id=c['component_id'],code=row['code'],reason='SOURCE_PLAN_WIDTH_DISAGREES_WITH_SCHEDULE'));continue
        for field,key in [('height_mm','height'),('z_mm','sill')]:
            if key not in row['values_mm'] or (key=='sill' and c['category']!='window'):continue
            value=row['values_mm'][key]+(c.get('storey_elevation_mm',0) if field=='z_mm' else 0.)
            prior=[e for e in c['dimension_evidence'] if e['field']==field]
            if any(e['source_type']!='DEMO_PARAMETER' for e in prior):
                if abs(c[field]-value)>1:report['retained'].append(dict(component_id=c['component_id'],field=field,reason='EXISTING_SOURCED_DIMENSION_RETAINED',schedule_value_mm=value,source_value_mm=c[field]))
                continue
            ids=[*row['field_entities'][key],row['code_entity_id']]+([tag['entity_id']] if tag else [])
            c[field]=value;c['dimension_evidence']=[e for e in c['dimension_evidence'] if e['field']!=field]
            c['dimension_evidence'].append(dict(field=field,value=value,source_type='SCHEDULE',source_file=row['source_file'],entity_ids=sorted(set(ids)),
                calculation=f"Explicit opening schedule {row['code']}; tag distance {distance:g} mm; plan width independently checked."))
            c.setdefault('opening_schedule_evidence',[]).append(dict(code=row['code'],field=field,source_entity_ids=ids))
            report['applied'].append(dict(component_id=c['component_id'],code=row['code'],field=field,value_mm=value,entity_ids=ids))
    return report

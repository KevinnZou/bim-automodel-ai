"""Associate explicit vertical annotations; never accept model-generated numbers.

Annotations must state a quantity and resolve to one floor (or explicitly all
floors). Competing values are archived and left unapplied. Source custom-object
and schedule dimensions take priority over text defaults.
"""
from collections import defaultdict
from copy import deepcopy
import math
import re
import unicodedata
from shapely.geometry import Point,Polygon

FLOOR=r'(?:地下[一二三四五六七八九十\d]+层|[首一二三四五六七八九十\d]+层|(?:B?\d+)F|F\d+|L\d+|屋顶|屋面|ROOF)'
NUM=r'[+−±-]?\d+(?:\.\d+)?'
UNIT=r'(?:毫米|厘米|mm|cm|米|m)'
KINDS={
    'storey_height_mm':(r'层高|层间高(?:度)?|STOREY\s*HEIGHT|FLOOR\s*HEIGHT',500,20000),
    'elevation_mm':(r'(?:楼面|楼层|完成面)?标高|ELEVATION|FLOOR\s*LEVEL',-100000,300000),
    'plate_thickness_mm':(r'(?:楼)?板厚(?:度)?|SLAB\s*THICKNESS',50,1000),
    'window_sill_mm':(r'窗台高(?:度)?|WINDOW\s*SILL',0,3000),
    'wall_height_mm':(r'墙高(?:度)?|WALL\s*HEIGHT',500,20000),
    'column_height_mm':(r'柱高(?:度)?|COLUMN\s*HEIGHT',500,20000),
    'door_height_mm':(r'门高(?:度)?|DOOR\s*HEIGHT',500,10000),
    'window_height_mm':(r'窗高(?:度)?|WINDOW\s*HEIGHT',100,10000),
    'stair_riser_mm':(r'踏步高(?:度)?|踢面高|RISER',60,250),
    'stair_tread_mm':(r'踏步宽(?:度)?|踏面宽|TREAD',150,500),
}
CN={'零':0,'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10}


def floor_key(text):
    text=unicodedata.normalize('NFKC',text).upper()
    if re.search(r'屋顶|屋面|ROOF',text):return 'roof'
    if '首层' in text:return 1
    m=re.search(r'地下([一二三四五六七八九十\d]+)层|([一二三四五六七八九十\d]+)层|B(\d+)F|(\d+)F|[FL](\d+)',text)
    if not m:return None
    s=next(v for v in m.groups() if v is not None)
    if s.isdigit():value=int(s)
    elif '十' in s:
        a,b=s.split('十');value=(CN.get(a,1) if a else 1)*10+(CN.get(b,0) if b else 0)
    else:value=CN.get(s)
    return -value if m.group(1) or m.group(3) else value


def _value(number,unit,field):
    value=float(number.replace('−','-').replace('±',''))
    if unit:
        value*=dict(mm=1.,cm=10.,m=1000.,毫米=1.,厘米=10.,米=1000.)[unit.lower()]
    elif '.' in number or (field=='elevation_mm' and value!=0):
        # A decimal elevation convention without a declared unit is ambiguous.
        return None
    if not math.isfinite(value):return None
    bounds=KINDS.get(field,(None,1,20000))[1:]
    return value if bounds[0]<=value<=bounds[1] else None


def collect_annotations(drawing,metadata=None):
    metadata=metadata or {};regions=[r for r in metadata.get('available_regions',[]) if r.get('boundary_mm')]
    result=dict(version='vertical-annotations-v1',candidates=[],accepted=[],conflicts=[],rejected=[])
    for e in drawing['entities']:
        text=e.get('text','') or e.get('override_text','')
        if e['type']=='DIMENSION' and e.get('measurement_mm') is not None:
            text=text.replace('<>',f"{e['measurement_mm']:g}mm")
        if not text:continue
        text=unicodedata.normalize('NFKC',text).replace('\\P',' ')
        if e.get('native_elevation') and not e['native_elevation'].get('unit_verified'):
            result['rejected'].append(dict(entity_id=e['entity_id'],source_file=e.get('source_file'),text=text,source_anchor_mm=e.get('points_mm'),display_value=e['native_elevation']['display_text'],
                reason='NATIVE_ELEVATION_UNIT_AND_LOCAL_SCOPE_REQUIRE_REVIEW'));continue
        if re.search(r'图例|示例|EXAMPLE|LEGEND',text,re.I):continue
        key=floor_key(text)
        all_floors=bool(re.search(r'各层|所有楼层|全部楼层|ALL\s*FLOORS|DEFAULT',text,re.I))
        if key is None and not all_floors:
            if e.get('storey_id') not in (None,'UNASSIGNED'):key=floor_key(e['storey_id']) or e['storey_id']
            scopes=[r for r in regions if e.get('points_mm') and Polygon(r['boundary_mm']).covers(Point(e['points_mm'][0][:2]))]
            if key is None and len(scopes)==1:key=floor_key(scopes[0]['label']) or scopes[0]['label']
        def add(field,value,raw):
            if value is None:
                result['rejected'].append(dict(entity_id=e['entity_id'],text=text,field=field,reason='MISSING_OR_IMPLAUSIBLE_UNIT_OR_VALUE'));return
            result['candidates'].append(dict(field=field,value_mm=value,floor_key=key,all_floors=all_floors,source_file=e.get('source_file',drawing['source_file']),
                entity_ids=[e['entity_id']],source_entity_paths=[e['uid']],text=text,matched_text=raw,source_type='ANNOTATION',independently_verified=False))
        for field,(word,_,_) in KINDS.items():
            if field=='elevation_mm' and re.search(r'室外|檐口|屋脊|梁底|梁顶|窗台|门顶|吊顶|台阶|设备',text):continue
            pattern=rf'(?:{word})\s*[:=：]?\s*({NUM})\s*({UNIT})?(?![\d.])'
            for m in re.finditer(pattern,text,re.I):add(field,_value(m[1],m[2],field),m[0])
        m=re.search(rf'(?:各梁|默认梁|梁截面|BEAM\s*SECTION)\s*[:=：]?\s*({NUM})\s*[xX×*]\s*({NUM})\s*({UNIT})?',text,re.I)
        if m:
            if re.search(r'\b[A-Z]+\d+\b',text[:m.start()],re.I):
                result['rejected'].append(dict(entity_id=e['entity_id'],text=text,reason='COMPONENT_SPECIFIC_SECTION_NOT_A_GLOBAL_DEFAULT'));continue
            for field,number in [('beam_width_mm',m[1]),('beam_depth_mm',m[2])]:
                value=_value(number,m[3],field);add(field,value if value is not None and 100<=value<=2000 else None,m[0])
        m=re.search(r'(?:踏步数|踏步数量|RISER\s*COUNT)\s*[:=：]?\s*(\d+)',text,re.I)
        if m:add('stair_riser_count',int(m[1]) if 6<=int(m[1])<=60 and int(m[1])%2==0 else None,m[0])
    groups=defaultdict(list)
    for row in result['candidates']:groups[(str(row['floor_key']),row['all_floors'],row['field'])].append(row)
    for _,rows in groups.items():
        values=[r['value_mm'] for r in rows]
        if max(values)-min(values)>1:
            result['conflicts'].append(dict(reason='CONFLICTING_SOURCE_ANNOTATIONS',candidates=rows));continue
        merged={**rows[0],'entity_ids':sorted({v for r in rows for v in r['entity_ids']}),'source_entity_paths':sorted({v for r in rows for v in r['source_entity_paths']}),'sources':rows}
        result['accepted'].append(merged)
    return result


def apply_vertical_annotations(components,drawing,metadata=None):
    """Update only defaults and floor placement; preserve native local dimensions."""
    metadata={} if metadata is None else metadata
    if metadata.get('all_independent_plans'):
        # Several unrelated plans may all say "首层". Associate quantities
        # inside each source cell, and never accumulate their floor heights.
        regions={r['region_id']:r for r in metadata['available_regions'] if r.get('boundary_mm')}
        merged=dict(version='independent-plan-annotations-v1',levels=[],independent_plan_reports={},
                    contextual_elevations=dict(accepted=[],datums=[],reason='Independent plans; no cross-plan elevation sequence.'))
        for key in ('candidates','accepted','conflicts','rejected','applied','level_changes','unassociated'):merged[key]=[]
        params={}
        for level in metadata['storeys']:
            region=regions[level['region_id']];scope=Polygon(region['boundary_mm'])
            items=[c for c in components if c['storey_id']==level['label']]
            sources={c['source_file'] for c in items}
            entities=[e for e in drawing['entities'] if e.get('points_mm') and
                      e.get('source_file',drawing['source_file']) in sources and
                      scope.covers(Point(e['points_mm'][0][:2]))]
            local={**metadata,'all_independent_plans':False,'storeys':[deepcopy(level)],
                   'available_regions':[region],'selected_region':region,'ignored_regions':[]}
            if level.get('building_id'):
                local['parameters']={**metadata.get('parameters',{}),'storey_height_mm':level['height_mm']}
                local['available_regions']=[{**region,'label':level['label']}]
                local['selected_region']=local['available_regions'][0]
            report=apply_vertical_annotations(items,{**drawing,'entities':entities},local)
            merged['independent_plan_reports'][region['region_id']]=report
            for key in ('candidates','accepted','conflicts','rejected','applied','level_changes','unassociated'):
                merged[key].extend({**row,'region_id':region['region_id']} for row in report[key])
            merged['levels'].extend(local['storeys']);params.update(local['annotation_parameters'])
            merged['contextual_elevations']['datums'].extend(report['contextual_elevations'].get('datums',[]))
        metadata.update(storeys=merged['levels'],annotation_parameters=params)
        if metadata.get('independent_buildings'):
            by_label={l['label']:l for l in metadata['storeys']}
            for building in metadata['buildings']:
                previous=None
                for sid in building['model_storey_ids']:
                    level=by_label[sid]
                    if previous and not level.get('elevation_evidence'):
                        base=previous['elevation_mm']+previous['height_mm'];delta=base-level['elevation_mm']
                        for c in components:
                            if c['storey_id']!=sid:continue
                            c['z_mm']+=delta;c['storey_elevation_mm']=base
                            for assumption in c['modeling_assumptions']:
                                if assumption['parameter']=='grouped_floor_placement':assumption['value']['elevation_mm']=base
                            for evidence in c['dimension_evidence']:
                                if evidence['field']=='z_mm':evidence['value']=c['z_mm']
                        level['elevation_mm']=base
                    previous=level
        return merged
    report=collect_annotations(drawing,metadata);report.update(applied=[],level_changes=[],unassociated=[])
    from .level_context import infer_floor_datums
    contextual=infer_floor_datums(drawing,metadata,floor_key)
    report['contextual_elevations']=contextual
    if contextual.get('accepted'):metadata['elevation_display_factor_to_mm']=contextual['display_factor_to_mm']
    # Explicit quantities have priority. Never replace an explicit conflict by
    # a contextual guess, or override a named source floor annotation.
    for row in contextual['accepted']:
        if any(r['field']=='elevation_mm' and r['floor_key']==row['floor_key'] for r in report['candidates']):continue
        report['accepted'].append(row)
    contextual_ids={h for row in report['accepted'] if row.get('inferred') for h in row['entity_ids']}
    report['rejected']=[r for r in report['rejected'] if not (r.get('entity_id') in contextual_ids and r.get('reason')=='NATIVE_ELEVATION_UNIT_AND_LOCAL_SCOPE_REQUIRE_REVIEW')]
    levels=metadata.get('storeys') or [dict(label=sid,elevation_mm=next((c.get('storey_elevation_mm',0.) for c in components if c['storey_id']==sid),0.),region_id=metadata.get('selected_region',{}).get('region_id'),alignment={'translation_mm':[0.,0.]}) for sid in dict.fromkeys(c['storey_id'] for c in components)]
    if levels and all(isinstance(floor_key(l['label']),int) for l in levels):levels=sorted(levels,key=lambda l:floor_key(l['label']))
    params={};floor_rows={}
    for level in levels:
        label=level['label'];key=floor_key(label) or label;values={}
        explicit_keys={r['floor_key'] for r in report['accepted'] if r['floor_key'] is not None}
        if len(levels)==1 and floor_key(label) is None and len(explicit_keys)==1:key=next(iter(explicit_keys))
        for field in {r['field'] for r in report['accepted']}:
            specific=[r for r in report['accepted'] if r['field']==field and r['floor_key']==key]
            global_rows=[r for r in report['accepted'] if r['field']==field and r['floor_key'] is None and (r['all_floors'] or len(levels)==1)]
            rows=specific or global_rows
            if len(rows)==1:values[field]=rows[0]
        params[label]=values
    # Explicit elevations beat accumulated heights; a known lower floor plus
    # explicit height may establish the next elevation. No unnamed number does.
    previous=None
    for level in levels:
        label=level['label'];values=params[label];old=level['elevation_mm'];level['old_elevation_mm']=old;row=values.get('elevation_mm')
        if row:
            level.update(elevation_mm=row['value_mm'],elevation_verified=not row.get('inferred',False),
                elevation_inferred=row.get('inferred',False),elevation_evidence=[row])
        elif previous:
            prior,prior_values=previous;height=prior_values.get('storey_height_mm')
            if height:
                level.update(elevation_mm=prior['elevation_mm']+height['value_mm'],elevation_verified=prior.get('elevation_verified',False),
                    elevation_evidence=[*prior.get('elevation_evidence',[]),height])
        level['old_elevation_mm']=old;previous=(level,values)
    for index,level in enumerate(levels):
        values=params[level['label']];row=values.get('storey_height_mm');height=row['value_mm'] if row else metadata.get('parameters',{}).get('storey_height_mm',3000.)
        evidence=[row] if row else []
        if index+1<len(levels):
            other=levels[index+1];delta=other['elevation_mm']-level['elevation_mm']
            if level.get('elevation_verified') and other.get('elevation_verified') and 500<=delta<=20000:
                if row and abs(delta-height)>1:report['conflicts'].append(dict(reason='ELEVATION_HEIGHT_CONFLICT',storey_id=level['label'],height=row,delta_mm=delta))
                height=delta;evidence=[*level.get('elevation_evidence',[]),*other.get('elevation_evidence',[])]
        if index+1<len(levels) and not row:
            other=levels[index+1];delta=other['elevation_mm']-level['elevation_mm']
            if level.get('elevation_evidence') and other.get('elevation_evidence') and 500<=delta<=20000:
                height=delta;evidence=[*level['elevation_evidence'],*other['elevation_evidence']]
        inherited=False
        if index==len(levels)-1 and index and not row and not evidence and levels[index-1].get('height_evidence'):
            # Top floor has no next-floor datum; preserve this as an explicit
            # repeated-storey assumption rather than pretending it is measured.
            height=levels[index-1]['height_mm'];inherited=True
        level.update(height_mm=height,height_verified=bool(evidence) and not any(e.get('inferred') for e in evidence),
            height_inferred=inherited or any(e.get('inferred') for e in evidence),height_evidence=evidence)
        if abs(level['old_elevation_mm']-level['elevation_mm'])>1:
            report['level_changes'].append(dict(storey_id=level['label'],old_elevation_mm=level['old_elevation_mm'],elevation_mm=level['elevation_mm'],inferred=level.get('elevation_inferred',False)))
        floor_rows[level['label']]=level
    for c in components:
        label=c['storey_id'];level=floor_rows.get(label)
        if not level or not isinstance(c.get('z_mm'),(int,float)):continue
        values=params[label];base=level['elevation_mm'];old_base=level['old_elevation_mm']
        local_z=c.get('source_z_mm',c.get('z_mm',0.)-old_base)
        c['storey_elevation_mm']=base;c['z_mm']=local_z+base
        if base!=old_base or level.get('elevation_verified'):
            evidence=level.get('elevation_evidence',[])
            local_sourced='source_z_mm' in c or any(e['field']=='z_mm' and e['source_type']!='DEMO_PARAMETER' for e in c['dimension_evidence'])
            c['dimension_evidence']=[e for e in c['dimension_evidence'] if e['field']!='z_mm']
            c['dimension_evidence'].append(dict(field='z_mm',value=c['z_mm'],source_type='DERIVED' if level.get('elevation_verified') and local_sourced else 'DEMO_PARAMETER',source_file=c['source_file'],
                entity_ids=sorted({h for r in evidence for h in r['entity_ids']}) if level.get('elevation_verified') and local_sourced else [],calculation=f'Local Z {local_z:g} plus floor elevation {base:g}; local offset may remain assumed; annotation references in vertical_annotations.json'))
            if level.get('elevation_verified'):
                c['warnings']=[w for w in c['warnings'] if w!='STOREY_ELEVATION_ASSUMED']
                c['modeling_assumptions']=[a for a in c.get('modeling_assumptions',[]) if a.get('parameter')!='storey_elevation_mm']
        height_key={'beam':'beam_depth_mm','slab':'plate_thickness_mm'}.get(c['category'],f"{c['category']}_height_mm")
        for field,key in [('height_mm',height_key),('z_mm','window_sill_mm')]:
            if field=='z_mm' and c['category']!='window':continue
            row=values.get(key)
            if row is None and field=='height_mm' and c['category'] in ('wall','column'):
                row=values.get('storey_height_mm')
                if row is None and level.get('height_evidence'):
                    refs=level['height_evidence']
                    row=dict(value_mm=level['height_mm'],source_file=c['source_file'],entity_ids=sorted({h for r in refs for h in r['entity_ids']}),
                        text='Difference between scoped floor elevation annotations',inferred=any(r.get('inferred') for r in refs))
            if row is None:continue
            old_evidence=[e for e in c['dimension_evidence'] if e['field']==field]
            # Never overwrite measured schedule/custom geometry with a note.
            if old_evidence and any(e['source_type']!='DEMO_PARAMETER' for e in old_evidence):continue
            new=row['value_mm']+(base if field=='z_mm' else 0.)
            c[field]=new;c['dimension_evidence']=[e for e in c['dimension_evidence'] if e['field']!=field]
            c['dimension_evidence'].append(dict(field=field,value=new,source_type='DEMO_PARAMETER' if row.get('inferred') else 'ANNOTATION',source_file=row['source_file'],entity_ids=[] if row.get('inferred') else row['entity_ids'],calculation=row['text']+'; see annotation association evidence; not independently verified.'))
            c['modeling_assumptions']=[a for a in c.get('modeling_assumptions',[]) if a.get('parameter') not in (field,key,f"{c['category']}_{field}")]
            report['applied'].append(dict(component_id=c['component_id'],field=field,value_mm=new,annotation=row))
        if c['category'] in ('slab','beam') and all(e['source_type']=='DEMO_PARAMETER' for e in c['dimension_evidence'] if e['field']=='z_mm'):
            c['z_mm']=base-c['height_mm'] if c['category']=='slab' else base+level['height_mm']-c['height_mm']
            for e in c['dimension_evidence']:
                if e['field']=='z_mm':e.update(value=c['z_mm'],calculation='Explicit layout assumption: slab top at floor, beam top at next floor; source annotations only supply available heights.')
    # These are the only values the extension stage may use as sourced inputs.
    metadata['storeys']=levels
    metadata['annotation_parameters']={label:{key:row for key,row in values.items()} for label,values in params.items()}
    report['levels']=levels
    used={p for rows in params.values() for row in rows.values() for p in row['source_entity_paths']}
    report['unassociated']=[r for r in report['accepted'] if not set(r['source_entity_paths'])<=used]
    return report

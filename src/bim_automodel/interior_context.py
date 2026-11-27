"""Fixture-supported room names and source low-partition subdivisions.

No gender/accessibility labels or missing walls are invented. Partial-height
compartments are plan metadata, not additional full-height rooms or floor area.
"""
from collections import Counter
import hashlib
from shapely import set_precision
from shapely.geometry import Polygon
from shapely.ops import unary_union
from .interior import polygon_of,polygons

SANITARY={'toilet','squat_toilet','urinal','washbasin','sanitary'}
WC={'toilet','squat_toilet','urinal'}


def complete_interior_context(interior,furniture,components):
    report=dict(names=[],partitions=[],compartments=[],verified=False)
    for space in interior['spaces']:
        items=[i for i in furniture['items'] if i.get('space_id')==space['space_id']]
        fixtures=[i for i in items if i['furniture_kind'] in SANITARY]
        counts=Counter(i['furniture_kind'] for i in fixtures)
        space['fixture_component_ids']=[i['component_id'] for i in fixtures]
        if not space['source_names'] and space.get('name_basis')!='fixture_context_inference':
            name='卫生间' if any(counts[k] for k in WC) and space['area_m2']<=40 else ('盥洗区' if counts['washbasin']>=2 and space['area_m2']<=20 else None)
            if name:
                space.update(name=name,name_basis='fixture_context_inference',kind='room',
                             name_evidence=dict(rule='contained_source_sanitary_fixtures',component_ids=space['fixture_component_ids'],verified=False))
                space['warnings'].append('SPACE_NAME_INFERRED_FROM_FIXTURES')
                report['names'].append(dict(space_id=space['space_id'],name=name,**space['name_evidence']))
        elif space.get('name_basis')=='fixture_context_inference':
            report['names'].append(dict(space_id=space['space_id'],name=space['name'],**space['name_evidence']))
        for item in items:item['space_name']=space['name']
        low=[c for c in components if c['storey_id']==space['storey_id'] and c['category']=='wall' and c['geometry_status']=='resolved'
             and 1000<=c['height_mm']<2200 and 0<=c['z_mm']-space['z_mm']<=600 and polygon_of(space).buffer(2).intersection(polygon_of(c)).area>100]
        space['internal_partition_component_ids']=[c['component_id'] for c in low]
        if low:report['partitions'].append(dict(space_id=space['space_id'],source_component_ids=space['internal_partition_component_ids']))
    for sid in dict.fromkeys(s['storey_id'] for s in interior['spaces']):
        spaces=[s for s in interior['spaces'] if s['storey_id']==sid]
        base=spaces[0]['z_mm'];barriers=[c for c in components if c['storey_id']==sid and c['category'] in ('wall','column')
            and c['geometry_status']=='resolved' and c['height_mm']>=1000 and 0<=c['z_mm']-base<=600]
        if not any(c['height_mm']<2200 for c in barriers):continue
        union=unary_union([set_precision(polygon_of(c),.1) for c in barriers])
        enclosed=unary_union([Polygon(r) for shell in polygons(union) for r in shell.interiors])
        for p in polygons(enclosed.difference(union)):
            if not .5e6<=p.area<=5e6:continue
            parents=[s for s in spaces if polygon_of(s).buffer(2).covers(p) and p.area<polygon_of(s).area*.9]
            if len(parents)!=1:continue
            parent=parents[0];fixtures=[i for i in furniture['items'] if i['storey_id']==sid and i['furniture_kind'] in WC and p.covers(polygon_of(i).centroid)]
            if not fixtures:continue
            low=[c for c in barriers if c['height_mm']<2200 and p.boundary.intersection(polygon_of(c).buffer(.2)).length>=20]
            if not low:continue
            key=hashlib.sha256((sid+p.normalize().wkt).encode()).hexdigest()[:12]
            child=dict(compartment_id=f'{sid}:partition-{key}',parent_space_id=parent['space_id'],storey_id=sid,
                       footprint_mm=[list(v) for v in p.exterior.coords[:-1]],area_m2=p.area/1e6,
                       partition_component_ids=[c['component_id'] for c in low],fixture_component_ids=[i['component_id'] for i in fixtures],
                       height_mm=min(c['height_mm'] for c in low),basis='closed_source_partial_height_partitions',verified=False)
            report['compartments'].append(child)
            for item in fixtures:item['compartment_id']=child['compartment_id']
    interior['fixture_context']=report
    interior['summary']['context_named_space_count']=sum(s.get('name_basis')=='fixture_context_inference' for s in interior['spaces'])
    interior['summary']['partition_compartment_count']=len(report['compartments'])
    return report

"""Group titled plan rows only when source geometry supports floor alignment."""
from collections import Counter,defaultdict
import math
import re
from shapely import set_precision
from shapely.affinity import translate
from shapely.geometry import Polygon


def wall_translation(reference,target):
    """Fallback for upper plans lacking columns: many identical distributed walls."""
    a=[c for c in reference if c['category']=='wall'];b=[c for c in target if c['category']=='wall']
    if min(len(a),len(b))<8 or len(a)*len(b)>250000:return None
    def signature(c):
        p=Polygon(c['footprint_mm']);x,y,*_=p.bounds
        return set_precision(translate(p,-x,-y),1.).normalize().wkt
    lookup=defaultdict(list)
    for c in a:lookup[signature(c)].append(c)
    votes=defaultdict(list)
    for c in b:
        for ref in lookup[signature(c)]:
            rb=Polygon(ref['footprint_mm']).bounds;cb=Polygon(c['footprint_mm']).bounds
            delta=(rb[0]-cb[0],rb[1]-cb[1])
            votes[tuple(round(v/2)*2 for v in delta)].append((ref,c,delta))
    ranked=sorted(votes.values(),key=len,reverse=True)
    if not ranked:return None
    pairs=ranked[0]
    if len(pairs)<max(8,math.ceil(.5*min(len(a),len(b)))):return None
    if len(ranked)>1 and len(ranked[1])>=len(pairs)-max(2,math.ceil(len(pairs)*.1)):return None
    if len({p[0]['component_id'] for p in pairs})!=len(pairs) or len({p[1]['component_id'] for p in pairs})!=len(pairs):return None
    dx=sum(p[2][0] for p in pairs)/len(pairs);dy=sum(p[2][1] for p in pairs)/len(pairs)
    if max(math.dist(p[2],(dx,dy)) for p in pairs)>2:return None
    ps=[Polygon(p[0]['footprint_mm']) for p in pairs]
    centers=[p.centroid for p in ps]
    if max(p.x for p in centers)-min(p.x for p in centers)<2000 or max(p.y for p in centers)-min(p.y for p in centers)<2000:return None
    angles=set()
    for p in ps:
        ring=list(p.minimum_rotated_rectangle.exterior.coords)
        a,b=max(zip(ring,ring[1:]),key=lambda edge:math.dist(*edge))
        angles.add(round(math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))/5)*5%180)
    if len(angles)<2:return None
    return dict(translation_mm=[dx,dy],matched_walls=len(pairs),
                source_entity_pairs=[[p[0]['source_entity_ids'],p[1]['source_entity_ids']] for p in pairs],
                method='unique repeated wall shapes distributed in two axes',verified=False)


def group_buildings(components,metadata,drawing,options):
    """Semantic row headings + geometric registration; never just pair neighbors."""
    if not metadata.get('all_independent_plans') or options.get('group_buildings') is False:return
    from .plan_semantics import group_registered_plans
    if group_registered_plans(components,metadata,drawing,options):return
    from .architectural import column_translation
    from .vertical_annotations import floor_key
    entities={e['entity_id']:e for e in drawing['entities']}
    regions={r['region_id']:r for r in metadata['available_regions'] if r.get('model_storey_id')}
    if any(r.get('title_entity_id') not in entities or not entities[r['title_entity_id']].get('points_mm') for r in regions.values()):return
    rows=[]
    for level in sorted(metadata['storeys'],key=lambda l:-entities[regions[l['region_id']]['title_entity_id']]['points_mm'][0][1]):
        title=entities[regions[level['region_id']]['title_entity_id']]
        if not rows or abs(title['points_mm'][0][1]-rows[-1][0][1]['points_mm'][0][1])>5000:rows.append([])
        rows[-1].append((level,title))
    minimum_rows=1 if drawing.get('portable_source',{}).get('building_group') else 2
    if len(rows)<minimum_rows or any(len(r)<2 or len(r)>8 for r in rows):return
    anchors=[e for e in drawing['entities'] if e.get('points_mm') and
             re.fullmatch(r'.{0,30}(?:别墅|住宅楼|办公楼|教学楼|宿舍楼|公寓楼|号楼|栋)',e.get('text','').strip())]
    assigned=defaultdict(list)
    for e in anchors:
        y=e['points_mm'][0][1]
        distances=sorted((abs(y-sum(t['points_mm'][0][1] for _,t in row)/len(row)),i) for i,row in enumerate(rows))
        i=distances[0][1]
        if e['points_mm'][0][0]>=min(t['points_mm'][0][0] for _,t in rows[i]):continue
        if len(distances)>1 and distances[0][0]>=distances[1][0]*.8:continue
        assigned[i].append(e)
    if any(len(assigned[i])!=1 for i in range(len(rows))):return
    staged=[]
    for i,row in enumerate(rows):
        row=sorted(row,key=lambda pair:pair[1]['points_mm'][0][0])
        keys=[floor_key(t['text']) for _,t in row]
        inferred=len(set(keys))!=len(keys) or any(not isinstance(k,int) for k in keys)
        if not inferred:row=sorted(row,key=lambda pair:floor_key(pair[1]['text']))
        reference=[c for c in components if c['storey_id']==row[0][0]['label']]
        aligns=[dict(translation_mm=[0.,0.],reference_plan=True,verified=False)]
        for level,_ in row[1:]:
            target=[c for c in components if c['storey_id']==level['label']]
            alignment=column_translation(reference,target) or wall_translation(reference,target)
            if alignment is None:return
            aligns.append(alignment)
        staged.append((row,assigned[i][0],aligns,inferred))
    buildings=[];name_counts=Counter(a['text'].strip() for _,a,_,_ in staged)
    for i,(row,anchor,alignments,inferred) in enumerate(staged,1):
        name=anchor['text'].strip();name=f'{name}（组 {i}）' if name_counts[name]>1 else name
        bid=f'building_{i}';sids=[];base=0.
        for index,((level,title),alignment) in enumerate(zip(row,alignments),1):
            old=level['label'];label=f'{name} · {index}层';sids.append(label)
            items=[c for c in components if c['storey_id']==old]
            counts=Counter(round(c['height_mm'],1) for c in items if c['category']=='wall' and c['height_mm']>=2200)
            dominant=counts.most_common(1)[0] if counts else (3000.,0)
            span=float(options.get('storey_height_mm',dominant[0] if dominant[1]>=max(2,sum(counts.values())*.6) else 3000.))
            dx,dy=alignment['translation_mm']
            for c in items:
                c.update(storey_id=label,building_id=bid,source_footprint_mm=c['footprint_mm'],source_z_mm=c['z_mm'],storey_elevation_mm=base)
                c['footprint_mm']=[[x+dx,y+dy] for x,y in c['footprint_mm']]
                c['footprint_holes_mm']=[[[x+dx,y+dy] for x,y in ring] for ring in c.get('footprint_holes_mm',[])]
                c['x_mm']+=dx;c['y_mm']+=dy;c['z_mm']+=base
                c['modeling_assumptions'].append(dict(parameter='grouped_floor_placement',value=dict(building=bid,source_title=title['text'],floor_order_inferred=inferred,elevation_mm=base),verified=False))
                for evidence in c['dimension_evidence']:
                    if evidence['field'] in ('x_mm','y_mm','z_mm'):
                        evidence['value']=c[evidence['field']]
                        if evidence['field']=='z_mm' and base:
                            evidence.update(source_type='DEMO_PARAMETER',entity_ids=[])
                        elif evidence['field']!='z_mm' and evidence['source_type']!='DEMO_PARAMETER':evidence['source_type']='DERIVED'
                        evidence['calculation']+='; registered within titled building group; floor elevation remains an assumption.'
            level.update(label=label,building_id=bid,elevation_mm=base,height_mm=span,alignment=alignment,independent_plan=False,
                         original_title=title['text'],floor_order_inferred=inferred,elevation_verified=False)
            regions[level['region_id']]['model_storey_id']=label
            base+=span
        scopes=[regions[l['region_id']] for l,_ in row]
        bounds=[min(r['bounds'][0] for r in scopes),min(r['bounds'][1] for r in scopes),max(r['bounds'][2] for r in scopes),max(r['bounds'][3] for r in scopes)]
        buildings.append(dict(region_id=bid,label=name,model_storey_ids=sids,source_region_ids=[l['region_id'] for l,_ in row],
                              heading_entity_id=anchor['entity_id'],bounds=bounds,floor_order_inferred=inferred))
    metadata.update(buildings=buildings,independent_buildings=True,
                    note='Titled building groups registered by repeated source columns/walls. Repeated floor titles use inferred reading order; elevations remain explicit assumptions.')
    metadata['selected_region']['label']='多栋建筑（逐栋建模）'

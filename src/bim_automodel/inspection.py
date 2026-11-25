"""Shared object catalog and linked views; reads result data without editing it."""
import math
import plotly.graph_objects as go
from shapely.geometry import LineString,Point,box
from .interior import polygon_of,clip_storey_meshes
from .validation import mesh_figure

LABELS=dict(wall='墙体',column='柱',beam='梁',slab='楼板',door='门',window='窗',furniture='家具',space='空间',unknown='未定类型洞口')


def object_catalog(components,layout=None,furniture=None):
    objects=[dict(c) for c in [*components,*(furniture or {}).get('items',[])]]
    for s in (layout or {}).get('spaces',[]):
        objects.append(dict(s,component_id=s['space_id'],category='space',label=s['name'],geometry_status='resolved'))
    return {c['component_id']:c for c in objects}


def focus_bounds(item,padding=None):
    xmin,ymin,xmax,ymax=polygon_of(item).bounds
    pad=padding if padding is not None else max(800,min(2000,max(xmax-xmin,ymax-ymin)*.12))
    return [xmin-pad,ymin-pad,xmax+pad,ymax+pad]


def source_translation(item,metadata=None):
    for level in (metadata or {}).get('storeys',[]):
        if level['label']==item['storey_id']:return level['alignment']['translation_mm']
    # Source/model footprints are also retained for independent non-native inputs.
    if item.get('source_footprint_mm') and item.get('footprint_mm'):
        return [item['footprint_mm'][0][j]-item['source_footprint_mm'][0][j] for j in (0,1)]
    return [0,0]


def source_figure(drawing,item,metadata=None,catalog=None):
    tx,ty=source_translation(item,metadata);model_bounds=focus_bounds(item)
    bounds=[model_bounds[0]-tx,model_bounds[1]-ty,model_bounds[2]-tx,model_bounds[3]-ty];domain=box(*bounds)
    source_ids=set(item.get('source_entity_ids',[]));paths=set(item.get('source_entity_paths',[]));background=[];highlight=[];matched=[];texts=[]
    # File + full block path prevents a repeated block handle on another insert
    # or another sheet from being highlighted as this object.
    entities=[e for e in drawing['entities'] if e.get('source_file',drawing['source_file'])==item.get('source_file',drawing['source_file'])]
    use_paths=bool(paths and any(e['uid'] in paths for e in entities))
    for e in entities:
        if e.get('status')=='parse_error':continue
        points=e.get('curve_points_mm') or e.get('points_mm') or []
        if not points:continue
        selected=e['uid'] in paths if use_paths else e['entity_id'] in source_ids
        if e.get('text'):
            if domain.covers(Point(points[0][:2])):texts.append((points[0],e['text']))
            continue
        if e['type'] not in ('LINE','LWPOLYLINE','POLYLINE','ARC','CIRCLE'):continue
        pts=[p[:2] for p in points]
        if e.get('closed') and pts and pts[-1]!=pts[0]:pts.append(pts[0])
        if len(pts)<2 or not domain.intersects(LineString(pts)):continue
        (highlight if selected else background).append(pts)
        if selected:matched.append(e['uid'])
    fig=go.Figure()
    for lines,name,color,width in [(background,'周边源图线条','#b4c1cb',1),(highlight,'选中对象的源图元','#d68225',3)]:
        xs=[];ys=[]
        for line in lines:xs.extend([p[0]/1000 for p in line]+[None]);ys.extend([p[1]/1000 for p in line]+[None])
        if xs:fig.add_trace(go.Scatter(x=xs,y=ys,mode='lines',line=dict(color=color,width=width),name=name,hoverinfo='skip'))
    poly=polygon_of(item);pts=[[x-tx,y-ty] for x,y in poly.exterior.coords]
    fig.add_trace(go.Scatter(x=[p[0]/1000 for p in pts],y=[p[1]/1000 for p in pts],mode='lines',
        line=dict(color='#00877e',width=2,dash='dot'),name='推导的空间边界' if item['category']=='space' else '模型平面包络',hoverinfo='skip'))
    if texts:fig.add_trace(go.Scatter(x=[p[0]/1000 for p,t in texts],y=[p[1]/1000 for p,t in texts],text=[t for p,t in texts],
        mode='text',textfont=dict(size=10,color='#4d6466'),showlegend=False,hoverinfo='skip'))
    picks=[]
    for c in (catalog or {}).values():
        if c['storey_id']!=item['storey_id'] or c.get('source_file')!=item.get('source_file'):continue
        p=polygon_of(c).representative_point();point=Point(p.x-tx,p.y-ty)
        if domain.covers(point):picks.append((point,c))
    if picks:fig.add_trace(go.Scatter(x=[p.x/1000 for p,c in picks],y=[p.y/1000 for p,c in picks],mode='markers',
        marker=dict(size=6,color='#00877e',opacity=.35),customdata=[[c['component_id']] for p,c in picks],
        text=[c['label'] for p,c in picks],hovertemplate='%{text}<extra>点击标记定位</extra>',showlegend=False))
    fig.update_layout(height=460,margin=dict(l=0,r=0,t=5,b=25),paper_bgcolor='white',plot_bgcolor='white',dragmode='pan',
        legend=dict(orientation='h',font=dict(size=11)),clickmode='event+select',uirevision='source-'+item['component_id'])
    fig.update_xaxes(visible=False,range=[bounds[0]/1000,bounds[2]/1000]);fig.update_yaxes(visible=False,range=[bounds[1]/1000,bounds[3]/1000],scaleanchor='x',scaleratio=1)
    return fig,dict(matched_source_paths=matched,translation_mm=[tx,ty],source_bounds_mm=bounds,
        native_recovery=any(e.get('custom_class') for e in entities if e['uid'] in matched))


def model_focus_figure(meshes,catalog,item,cut_height_mm=1400):
    bounds=focus_bounds(item);cs=list(catalog.values());clipped=clip_storey_meshes(meshes,cs,item['storey_id'],cut_height_mm,bounds)
    chosen=[m for m in clipped if m['component_id']==item['component_id']];others=[m for m in clipped if m['component_id']!=item['component_id']]
    fig=mesh_figure(others)
    for trace in fig.data:
        category=trace.name;trace.name=LABELS.get(category,category);trace.opacity=.22 if category in ('door','window') else .5
    for trace in mesh_figure(chosen).data:trace.name='当前选中';trace.color='#d68225';trace.opacity=1.;fig.add_trace(trace)
    if item['category']=='space':
        p=polygon_of(item);z=item['z_mm']/1000+.02
        fig.add_trace(go.Scatter3d(x=[x/1000 for x,y in p.exterior.coords],y=[y/1000 for x,y in p.exterior.coords],z=[z]*len(p.exterior.coords),
            mode='lines',line=dict(color='#d68225',width=7),name='当前空间边界'))
    vertices=[v for m in clipped for v in m['vertices_m']]
    spans=[max(v[j] for v in vertices)-min(v[j] for v in vertices) for j in range(3)] if vertices else [bounds[2]-bounds[0],bounds[3]-bounds[1],1400]
    extent=max(max(spans),.001)
    fig.update_layout(height=460,showlegend=False,uirevision='focus-'+item['component_id'],
        scene=dict(aspectmode='manual',aspectratio=dict(zip(('x','y','z'),[max(1.9*s/extent,.001) for s in spans])),
            xaxis=dict(visible=False),yaxis=dict(visible=False),zaxis=dict(visible=False)),
        scene_camera=dict(eye=dict(x=.9,y=-1.2,z=1.4),projection=dict(type='orthographic')))
    return fig

"""Self-contained, floor-cut viewer made from actual validated IFC meshes."""
import html,json
from pathlib import Path
import plotly.graph_objects as go
from bim_automodel.validation import mesh_figure, fitted_mesh_aspect
from bim_automodel.interior import clip_storey_meshes


def build(folder,target,title):
    read=lambda name:json.loads((Path(folder)/name).read_text(encoding='utf-8'))
    meshes=read('meshes.json');items=read('predictions.json')+read('furniture.json')['items']
    levels=list(dict.fromkeys(c['storey_id'] for c in sorted(items,key=lambda c:c.get('z_mm',0)) if c.get('storey_id')))
    groups=[(sid,clip_storey_meshes(meshes,items,sid,1400)) for sid in levels]
    groups=[(sid,ms) for sid,ms in groups if ms]+[('完整模型',meshes)]
    figure=go.Figure();ranges=[]
    for name,subset in groups:
        start=len(figure.data)
        for trace in mesh_figure(subset).data:
            trace.visible=(not ranges);trace.customdata=None;trace.hovertemplate=trace.name+'<extra></extra>'
            figure.add_trace(trace)
        ranges.append((start,len(figure.data)))
    camera=dict(eye=dict(x=1.,y=-1.35,z=1.55),projection=dict(type='perspective'))
    buttons=[dict(label=name,method='update',args=[dict(visible=[a<=i<b for i in range(len(figure.data))]),
        {'scene.aspectratio':fitted_mesh_aspect(subset),'scene.camera':camera,'uirevision':name}])
        for (name,subset),(a,b) in zip(groups,ranges)]
    figure.update_layout(height=720,autosize=True,paper_bgcolor='white',margin=dict(l=12,r=12,t=65,b=85,autoexpand=False),
        scene=dict(domain=dict(x=[0,1],y=[0,1]),dragmode='orbit',aspectmode='manual',aspectratio=fitted_mesh_aspect(groups[0][1]),camera=camera,
                   xaxis=dict(visible=False),yaxis=dict(visible=False),zaxis=dict(visible=False)),
        legend=dict(orientation='h',x=0,xanchor='left',y=-.04,yanchor='top'),
        modebar=dict(remove=['zoom3d','pan3d','orbitRotation','tableRotation','resetCameraLastSave3d']),
        updatemenus=[dict(type='dropdown',x=0,xanchor='left',y=1.04,yanchor='bottom',buttons=buttons)],uirevision=groups[0][0])
    plot=figure.to_html(full_html=False,include_plotlyjs=True,config=dict(displaylogo=False,scrollZoom=True,responsive=True),div_id='ifc-view')
    Path(target).write_text(f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>body{{font-family:system-ui,"Microsoft YaHei",sans-serif;margin:0;color:#243746;background:#f4f6f8}}main{{max-width:1120px;margin:24px auto;background:white;padding:24px}}h1{{font-size:25px}}p{{line-height:1.7}}.note{{background:#edf4f5;padding:12px}}#ifc-view{{width:100%}}</style><main><h1>{html.escape(title)} · 离线三维</h1><p class="note">选择楼层查看 1.4 米剖切，或查看完整模型。左键拖动旋转，右键平移，滚轮缩放。此页来自实际 IFC 网格，不需要服务器或 API，不能上传新图建模。</p>{plot}<p>原图见同目录 DXF / plan.png，模型见 model.ifc。家具外形、缺失高度及推导结构含假定；导出数量与几何检查不代表准确率。切层仅改变预览，IFC 保留完整高度。</p></main></html>''',encoding='utf-8')


def source_preview(source,target):
    """Render visible DXF at its own aspect ratio, without model registration."""
    import ezdxf
    import pymupdf as fitz
    from ezdxf.addons.drawing import Frontend,RenderContext,layout,pymupdf
    from ezdxf.addons.drawing.config import Configuration,BackgroundPolicy,ColorPolicy
    doc=ezdxf.readfile(source);backend=pymupdf.PyMuPdfBackend()
    config=Configuration(background_policy=BackgroundPolicy.WHITE,color_policy=ColorPolicy.BLACK,lineweight_scaling=0)
    Frontend(RenderContext(doc),backend,config=config).draw_layout(doc.modelspace())
    from ezdxf import bbox
    extents=bbox.extents(doc.modelspace(),fast=True)
    span=extents.size
    height=max(70.,min(500.,320.*span.y/max(span.x,1.)))
    pdf=backend.get_pdf_bytes(layout.Page(320,height),settings=layout.Settings(min_stroke_width=.1))
    target=Path(target);target.with_suffix('.pdf').write_bytes(pdf)
    with fitz.open(stream=pdf,filetype='pdf') as document:
        page=document[0];scale=min(2800/page.rect.width,2800/page.rect.height)
        page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False).save(target)

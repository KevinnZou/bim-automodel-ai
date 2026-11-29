"""Render actual IFC mesh artifacts with an orthographic depth buffer for QA.

Usage: python scripts/render_furniture_check.py CASE_FOLDER [--storey LABEL]
This never regenerates furniture geometry from templates or changes the IFC.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from bim_automodel.preview import font


def render(meshes,items,path,title):
    if not meshes:return
    width,height=1200,820
    vertices=np.concatenate([np.asarray(m['vertices_m']) for m in meshes])
    center=(vertices.min(axis=0)+vertices.max(axis=0))/2
    towards=np.array([1.,-1.7,1.7]);towards/=np.linalg.norm(towards)
    right=np.cross([0,0,1],towards);right/=np.linalg.norm(right)
    up=np.cross(towards,right);matrix=np.stack([right,up,towards],axis=1)
    projected=(vertices-center)@matrix;low=projected.min(axis=0);high=projected.max(axis=0)
    scale=min((width-140)/max(high[0]-low[0],.01),(height-200)/max(high[1]-low[1],.01))
    middle=(low+high)/2
    depth=np.full((height,width),-np.inf);rgb=np.full((height,width,3),250,dtype=np.uint8)
    palette={'table':[190,129,67],'chair':[45,117,143],'unknown':[135,137,139],
             'squat_toilet':[190,215,220],'toilet':[220,230,228],'washbasin':[220,230,228],'urinal':[168,201,212]}
    light=np.array([-.3,-.5,1.]);light/=np.linalg.norm(light)
    for mesh in meshes:
        xyz=np.asarray(mesh['vertices_m'])-center;proj=xyz@matrix
        screen=np.column_stack([width/2+(proj[:,0]-middle[0])*scale,height/2+20-(proj[:,1]-middle[1])*scale,proj[:,2]])
        color=np.array(palette.get(items[mesh['component_id']]['furniture_kind'],[170,180,185]))
        for face in mesh['faces']:
            tri=screen[face];a,b,c=tri
            xmin=max(0,int(np.floor(tri[:,0].min())));xmax=min(width-1,int(np.ceil(tri[:,0].max())))
            ymin=max(65,int(np.floor(tri[:,1].min())));ymax=min(height-65,int(np.ceil(tri[:,1].max())))
            if xmin>xmax or ymin>ymax:continue
            den=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
            if abs(den)<1e-8:continue
            y,x=np.mgrid[ymin:ymax+1,xmin:xmax+1];x=x+.5;y=y+.5
            w0=((b[1]-c[1])*(x-c[0])+(c[0]-b[0])*(y-c[1]))/den
            w1=((c[1]-a[1])*(x-c[0])+(a[0]-c[0])*(y-c[1]))/den;w2=1-w0-w1
            z=w0*a[2]+w1*b[2]+w2*c[2]
            target=depth[ymin:ymax+1,xmin:xmax+1];mask=(w0>=-1e-8)&(w1>=-1e-8)&(w2>=-1e-8)&(z>target)
            if not mask.any():continue
            va,vb,vc=xyz[face];normal=np.cross(vb-va,vc-va);length=np.linalg.norm(normal)
            shade=.60+.40*abs(np.dot(normal,light))/length if length else .7
            rgb[ymin:ymax+1,xmin:xmax+1][mask]=np.clip(color*shade,0,255).astype(np.uint8);target[mask]=z[mask]
    image=Image.fromarray(rgb);pen=ImageDraw.Draw(image)
    pen.text((35,20),title,font=font(28),fill='#263b4b')
    pen.text((35,height-50),'实际 IFC 三角网格 · 仅显示家具/洁具 · 高度与构造使用演示参数',font=font(20),fill='#546473')
    image.save(path)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('case',type=Path);parser.add_argument('--storey');args=parser.parse_args()
    items=json.loads((args.case/'furniture.json').read_text(encoding='utf-8'))['items'];meshes=json.loads((args.case/'meshes.json').read_text(encoding='utf-8'))
    storeys=list(dict.fromkeys(i['storey_id'] for i in items))
    for n,sid in enumerate(storeys,1):
        if args.storey and sid!=args.storey:continue
        floor=[i for i in items if i['storey_id']==sid]
        groups={
            'sanitary':[i for i in floor if i['furniture_kind'] in ('sanitary','washbasin','toilet','squat_toilet','urinal')],
            'seating':[i for i in floor if i.get('compound_evidence',{}).get('rule')=='closed_tabletop_with_balanced_detailed_seats'],
        }
        for name,selected in groups.items():
            lookup={i['component_id']:i for i in selected}
            path=args.case/f'{name}-ifc-floor-{n}.png'
            render([m for m in meshes if m['component_id'] in lookup],lookup,path,sid+('  卫生洁具' if name=='sanitary' else '  组合桌椅'))
            if lookup:print(path)


if __name__=='__main__':main()

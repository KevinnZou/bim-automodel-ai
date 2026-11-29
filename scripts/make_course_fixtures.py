"""Construction-style synthetic cases: LINE outlines, separate Chinese tables, PDF.

These are controlled test inputs, not the 3 real engineering cases required for grading.
"""
from pathlib import Path
import json
import math
import ezdxf
from ezdxf import units
import yaml
import pymupdf as fitz
import make_synthetic_fixture as base

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/course_dev'
WORDS={'wall':'墙','column':'柱','beam':'梁','slab':'楼板','door':'门','window':'窗'}


def main():
    base.OUT=OUT
    for name,length,width,angle,neutral in [('course_01_lines',6000,4500,0,False),('course_02_tables',8000,5000,30,True),('course_03_pdf',6000,4500,0,True)]:
        base.generate(name,length,width,angle=angle,neutral_layers=neutral)
        folder=OUT/name
        reference=json.loads((folder/'reference.json').read_text(encoding='utf-8'))
        doc=ezdxf.readfile(folder/'plan.dxf');msp=doc.modelspace()
        for e in list(msp):
            if e.dxftype()=='TEXT' and ' L=' in e.dxf.text:msp.delete_entity(e)
            elif name=='course_01_lines' and e.dxftype()=='LWPOLYLINE':
                pts=list(e.vertices_in_wcs())
                for a,b in zip(pts,pts[1:]+pts[:1]):msp.add_line(a,b,dxfattribs={'layer':e.dxf.layer})
                msp.delete_entity(e)
        doc.saveas(folder/'plan.dxf')
        table=ezdxf.new('R2010');table.units=units.MM;t=table.modelspace()
        t.add_text('SYNTHETIC DEV / independent drawing schedule',dxfattribs={'insert':(0,1400),'height':100})
        headers=['编号','类别','长度(mm)','宽度(mm)','高度(mm)','底标高(mm)','所属墙']
        for j,value in enumerate(headers):t.add_text(value,dxfattribs={'insert':(j*1500,1000),'height':120})
        for i,row in enumerate(reference):
            values=[row['component_id'],WORDS[row['category']],f"{row['length_mm']:g}",f"{row['width_mm']:g}",f"{row['height_mm']:g}",f"{row['z_mm']:g}",row.get('host_id') or '-']
            for j,value in enumerate(values):t.add_text(value,dxfattribs={'insert':(j*1500,700-i*350),'height':120})
        table.saveas(folder/'schedule.dxf')
        sheets=[{'file':'plan.dxf','role':'plan'},{'file':'schedule.dxf','role':'schedule'}]
        if name=='course_03_pdf':
            pdf=fitz.open();page=pdf.new_page(width=840,height=595)
            def xy(v):return fitz.Point(40+v[0]*.04,400-v[1]*.04)
            for e in msp:
                kind=e.dxftype()
                layer=pdf.add_ocg(e.dxf.layer)
                if kind=='LWPOLYLINE':
                    pts=[xy(p) for p in e.vertices_in_wcs()]
                    if pts and e.closed:pts.append(pts[0])
                    page.draw_polyline(pts,color=(.2,.3,.4),width=.7,oc=layer,closePath=False)
                elif kind=='INSERT':
                    for child in e.virtual_entities():
                        if child.dxftype()=='LWPOLYLINE':
                            pts=[xy(p) for p in child.vertices_in_wcs()];pts.append(pts[0])
                            page.draw_polyline(pts,color=(.1,.3,.6),width=.7,oc=layer,closePath=False)
                elif kind=='TEXT' and len(e.dxf.text)<100:
                    p=xy(e.dxf.insert)
                    if 10<p.x<820 and 10<p.y<570:page.insert_text(p,e.dxf.text,fontsize=max(5,e.dxf.height*.04))
            page.insert_text((40,50),'SYNTHETIC DEV / storey:L1',fontsize=12)
            page.draw_line((40,480),(280,480))
            page.insert_text((40,470),'DIMENSION 6000 mm',fontsize=11)
            pdf.save(folder/'plan.pdf')
            sheets[0]={'file':'plan.pdf','role':'plan','pdf_calibration':{'page':1,'point1_pt':[40,480],'point2_pt':[280,480],'distance_mm':6000,'evidence_text':'DIMENSION 6000 mm'}}
            # Calibration creates an explicit PDF-local frame; adjust only design truth, never predictions.
            for row in reference:
                row['x_mm']+=1000;row['y_mm']-=10000
                row['footprint_mm']=[[x+1000,y-10000] for x,y in row['footprint_mm']]
                row['source_file']='plan.pdf'
        (folder/'case.yaml').write_text(yaml.safe_dump({'case_id':name,'storey_id':'L1','dataset_kind':'synthetic_dev','sheets':sheets},allow_unicode=True,sort_keys=False))
        (folder/'reference.json').write_text(json.dumps(reference,indent=2,ensure_ascii=False))
        # Original one-file reference CSV/previews no longer describe the split layout.
        for f in ('reference.csv','preview.svg','preview.png'):(folder/f).unlink(missing_ok=True)
        print(name,'sheets',len(sheets),'expected components',len(reference))

if __name__=='__main__':main()

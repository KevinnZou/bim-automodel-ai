"""Generate unseen-format smoke drawings and verify classroom IFC output.

Synthetic fixtures test robustness, not real-world recognition accuracy.
Usage: .venv/bin/python scripts/classroom_acceptance.py [real.dwg ...]
"""
from pathlib import Path
import io,json,sys,zipfile
import ezdxf
import pymupdf as fitz
from PIL import Image,ImageDraw
from bim_automodel.pipeline import ROOT,run_batch

root=ROOT/'data/classroom_dev';root.mkdir(parents=True,exist_ok=True)
doc=ezdxf.new();doc.units=0
space=doc.modelspace();space.add_line((0,0),(10000,0));space.add_circle((5000,3000),1000)
doc.saveas(root/'普通图层_无单位.dxf')
doc=ezdxf.new();doc.units=4
space=doc.modelspace();space.add_lwpolyline([(0,0),(8000,0),(8000,200),(0,200)],close=True,dxfattribs={'layer':'WALL'})
doc.saveas(root/'墙体_无高度.dxf')
for scan,name in [(False,'直接上传_矢量.pdf'),(True,'直接上传_扫描.pdf')]:
    document=fitz.open();page=document.new_page(width=400,height=300)
    if scan:
        image=Image.new('RGB',(800,600),'white');pen=ImageDraw.Draw(image)
        pen.rectangle((100,100,700,500),outline='black',width=10);pen.line((400,100,400,500),fill='black',width=8)
        data=io.BytesIO();image.save(data,format='PNG');page.insert_image(page.rect,stream=data.getvalue())
    else:
        page.draw_rect(fitz.Rect(50,50,350,250));page.draw_line((200,50),(200,250));page.insert_text((55,30),'SYNTHETIC / 1:100')
    document.save(root/name);document.close()
with zipfile.ZipFile(root/'多图_无清单.zip','w') as archive:
    for file in root.glob('*.dxf'):archive.write(file,file.name)
inputs=[ROOT/'data/course_dev/course_01_lines/case.yaml',*sorted(root.glob('*.dxf')),*sorted(root.glob('*.pdf')),root/'多图_无清单.zip',*[Path(p) for p in sys.argv[1:]]]
run=run_batch(inputs,output_root=ROOT/'outputs/classroom_acceptance',classroom=True)
manifest=json.loads((run/'manifest.json').read_text(encoding='utf-8'));rows=[]
for case in manifest['cases']:
    folder=run/'cases'/case['case_id'];validation=json.loads((folder/'validation.json').read_text(encoding='utf-8')) if (folder/'validation.json').exists() else {}
    rows.append({k:case.get(k) for k in ('case_id','source_file','status','ifc_count','reference_only','validation_passed','error')})
    assert case['status']=='completed' and validation.get('passed') and validation.get('total_mesh_count',0)>0,case
(ROOT/'outputs/classroom-latest-acceptance.txt').write_text(str(run))
print(json.dumps(dict(run=str(run),cases=rows,synthetic_cases_are_not_accuracy_evaluation=True),ensure_ascii=False,indent=2))

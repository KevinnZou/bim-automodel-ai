"""Uncalibrated PDF import for classroom output; never claims measured scale/OCR."""
from pathlib import Path
import re
import numpy as np
import pymupdf as fitz
from .cad import DrawingError


def parse_pdf_auto(path):
    path=Path(path);records=[];assumptions=[];warnings=[]
    with fitz.open(path) as document:
        if not len(document):raise DrawingError('PDF contains no pages')
        for page_index in range(min(len(document),8)):
            page=document[page_index];text=page.get_text()
            ratios=re.findall(r'(?<!\d)1\s*[:：]\s*(\d{1,4})(?!\d)',text)
            ratios={int(r) for r in ratios if 5<=int(r)<=2000}
            denominator=next(iter(ratios)) if len(ratios)==1 else 100
            factor=25.4/72*denominator
            calibration=dict(page=page_index+1,mm_per_pt=factor,scale_denominator=denominator,verified=False,
                basis='printed_scale_unverified' if len(ratios)==1 else 'assumed_print_scale_1_100')
            assumptions.append(dict(source_file=path.name,**calibration))
            sid=f'PDF 第{page_index+1}页'
            def record(points,handle,closed=False,kind='LINE',**extra):
                return dict(uid=handle,entity_id=handle,type=kind,closed=closed,curved=False,layer='PDF_VECTOR',
                    source_file=path.name,block_path=[],storey_id=sid,raw_points=[[float(p[0]),float(p[1])] for p in points],
                    points_mm=[[float(p[0])*factor,-float(p[1])*factor,0.] for p in points],
                    status='parsed',geometry_source_type='PDF_ASSUMED_SCALE',calibration=calibration,**extra)
            count_before=len(records)
            paths=page.get_drawings()
            for i,data in enumerate(paths):
                for j,item in enumerate(data['items']):
                    handle=f'pdf:p{page_index+1}:path{i}:item{j}'
                    if item[0]=='re':
                        r=item[1];records.append(record([r.tl,r.tr,r.br,r.bl],handle,True,'LWPOLYLINE'))
                    elif item[0]=='qu':
                        q=item[1];records.append(record([q.ul,q.ur,q.lr,q.ll],handle,True,'LWPOLYLINE'))
                    elif item[0]=='l':records.append(record(item[1:3],handle))
                    elif item[0]=='c':
                        a,b,c,d=[np.array(p) for p in item[1:5]]
                        points=[((1-t)**3*a+3*(1-t)**2*t*b+3*(1-t)*t*t*c+t**3*d).tolist() for t in np.linspace(0,1,25)]
                        records.append(record(points,handle,False,'POLYLINE'))
            # A scanned page may also have a vector border. If it contains an
            # image, trace the actual visible ink too; not just the page border.
            if len(records)==count_before or page.get_images():
                from scipy.ndimage import label,find_objects
                from shapely.geometry import box
                from shapely.ops import unary_union
                zoom=min(2.,1000/max(page.rect.width,page.rect.height))
                pix=page.get_pixmap(matrix=fitz.Matrix(zoom,zoom),colorspace=fitz.csGRAY,alpha=False)
                ink=np.frombuffer(pix.samples,dtype=np.uint8).reshape(pix.height,pix.width)<165
                labels,n=label(ink);regions=find_objects(labels)
                retained=0
                for index,region in enumerate(regions):
                    if region is None:continue
                    mask=labels[region]==index+1
                    if mask.sum()<10:continue
                    # Pixel runs coalesce into valid source-ink polygons.
                    strips=[]
                    for row,values in enumerate(mask):
                        edges=np.diff(np.r_[False,values,False].astype(np.int8))
                        for start,end in zip(np.where(edges==1)[0],np.where(edges==-1)[0]):
                            x=(region[1].start+start)/zoom;y=(region[0].start+row)/zoom
                            strips.append(box(x,y,x+(end-start)/zoom,y+1/zoom))
                    merged=unary_union(strips).simplify(.3/zoom,preserve_topology=True)
                    polygons=[merged] if merged.geom_type=='Polygon' else list(getattr(merged,'geoms',[]))
                    for part,poly in enumerate(polygons):
                        if poly.geom_type!='Polygon' or poly.area<2/zoom**2:continue
                        handle=f'pdf:p{page_index+1}:ink{index}:{part}'
                        r=record(list(poly.exterior.coords)[:-1],handle,True,'LWPOLYLINE',raster_ink=True)
                        r['layer']='PDF_RASTER_INK';r['footprint_holes_mm']=[[[x*factor,-y*factor] for x,y in hole.coords[:-1]] for hole in poly.interiors]
                        records.append(r);retained+=1
                    if retained>=2000:break
                warnings.append(f'PDF_RASTER_TRACE: page {page_index+1}, {retained} ink regions; no OCR, no architectural type verification.')
            for bi,block in enumerate(page.get_text('dict')['blocks']):
                for li,line in enumerate(block.get('lines',[])):
                    for si,span in enumerate(line['spans']):
                        records.append(record([span['origin']],f'pdf:p{page_index+1}:text{bi}:{li}:{si}',kind='TEXT',text=span['text']))
        if len(document)>8:warnings.append(f'PDF_PAGE_LIMIT: imported first 8 of {len(document)} pages.')
    if not any(len(r['points_mm'])>=2 for r in records):raise DrawingError('PDF contains no visible usable drawing geometry')
    warnings.append('PDF_SCALE_UNVERIFIED: printed scale if unique, otherwise 1:100 assumed; page coordinates preserved independently. Reference geometry is not measured architectural BIM.')
    return dict(source_file=path.name,entities=records,source_unit_code='PDF_POINT',unit_scale_to_mm=1.,unit_override=None,
        unit_assumptions=assumptions,dataset_kind='user_supplied_unverified',warnings=warnings,pdf_reference=True)

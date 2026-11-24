"""Deterministic Chinese/English table extraction from positioned CAD/PDF text."""
from __future__ import annotations
from collections import defaultdict
import re

HEADERS = {
 'label':r'^(编号|构件编号|ID)$', 'category':r'^(类别|类型|构件类型|TYPE)$',
 'length_mm':r'^(长度|长|LENGTH)', 'width_mm':r'^(宽度|宽|WIDTH)',
 'height_mm':r'^(高度|高|厚度|板厚|HEIGHT|THICKNESS)',
 'z_mm':r'^(底标高|底部标高|BASE[ _]?Z)', 'host_label':r'^(所属墙|宿主|HOST)$',
}
WORDS={'墙':'wall','墙体':'wall','柱':'column','梁':'beam','板':'slab','楼板':'slab','门':'door','窗':'window'}


def extract_tables(entities):
    groups=defaultdict(list)
    for e in entities:
        if e.get('text') and e.get('points_mm'):
            groups[e.get('source_file','')].append(e)
    results=[]
    for source,texts in groups.items():
        for anchor in texts:
            if not re.fullmatch(HEADERS['label'],anchor['text'].strip(),re.I):continue
            ax,ay=anchor['points_mm'][0][:2]
            headers={}
            for e in texts:
                x,y=e['points_mm'][0][:2]
                if abs(y-ay)>25:continue
                text=e['text'].strip()
                for field,pattern in HEADERS.items():
                    if re.search(pattern,text,re.I):
                        factor=None
                        if field.endswith('_mm'):
                            m=re.search(r'\((mm|cm|m)\)|（(mm|cm|m)）',text,re.I)
                            if m:factor={'mm':1.,'cm':10.,'m':1000.}[(m.group(1) or m.group(2)).lower()]
                        headers[field]=(x,e,factor)
            if 'category' not in headers or not any(k.endswith('_mm') for k in headers):continue
            columns=sorted(headers,key=lambda k:headers[k][0])
            xs=[headers[k][0] for k in columns]
            if len(set(xs))!=len(xs):continue
            gap=min(b-a for a,b in zip(xs,xs[1:]))
            rows=[]
            for e in sorted(texts,key=lambda e:-e['points_mm'][0][1]):
                x,y=e['points_mm'][0][:2]
                if y>=ay-25 or not xs[0]-gap*.3<=x<=xs[-1]+gap*.6:continue
                row=next((row for row in rows if abs(row['y']-y)<=25),None)
                if row is None:row={'y':y,'cells':{}};rows.append(row)
                field=min(columns,key=lambda k:abs(headers[k][0]-x))
                # Reject ambiguous multiple texts in a cell.
                row['cells'].setdefault(field,[]).append(e)
            for row in rows:
                cells=row['cells']
                if any(len(v)!=1 for v in cells.values()):continue
                cells={k:v[0] for k,v in cells.items()}
                label=cells.get('label',{}).get('text','').strip()
                raw=cells.get('category',{}).get('text','').strip()
                category=WORDS.get(raw,raw.lower())
                if not re.fullmatch(r'[A-Za-z][\w-]{0,30}',label) or category not in set(WORDS.values()):continue
                item=dict(label=label,category=category,source_file=source,table=True,host_label=None,
                          entity=cells['label'],field_entities={},semantic_evidence=[cells['label']['entity_id'],cells['category']['entity_id']],
                          display_text=' / '.join(e['text'] for e in cells.values()))
                for field in ('length_mm','width_mm','height_mm','z_mm'):
                    text=cells.get(field,{}).get('text','').strip()
                    factor=headers.get(field,(None,None,None))[2]
                    item[field]=float(text)*factor if factor is not None and re.fullmatch(r'-?\d+(?:\.\d+)?',text) else None
                    if item[field] is not None:
                        item['field_entities'][field]=[headers[field][1]['entity_id'],cells[field]['entity_id']]
                if 'host_label' in cells and cells['host_label']['text'].strip() not in ('-','未知'):
                    item['host_label']=cells['host_label']['text'].strip()
                results.append(item)
    return results

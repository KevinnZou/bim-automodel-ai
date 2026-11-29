"""Independent, controlled challenges for model source association; not real cases."""
from pathlib import Path
import json,shutil
import ezdxf,yaml

ROOT=Path(__file__).resolve().parents[1]

def main():
    for name,kind in [('ai_01_neutral_lines','neutral_lines'),('ai_02_label_furniture','label_furniture'),('ai_03_conflict_layer','conflict_layer')]:
        source=ROOT/'data/course_dev/course_01_lines'
        out=ROOT/'data/ai_dev'/name;out.mkdir(parents=True,exist_ok=True)
        doc=ezdxf.readfile(source/'plan.dxf');msp=doc.modelspace()
        if kind=='neutral_lines':
            aliases={layer.dxf.name:f'A-{i:02}' for i,layer in enumerate(doc.layers,1)}
            for value in aliases.values():
                if value not in doc.layers:doc.layers.new(value)
            for e in list(msp):
                if e.dxftype() in ('LINE','LWPOLYLINE','INSERT'):e.dxf.layer=aliases.get(e.dxf.layer,'0')
            for block in doc.blocks:
                if block.name.startswith('*'):continue
                for e in block:
                    if e.dxf.layer not in ('0','Defpoints'):e.dxf.layer=aliases.get(e.dxf.layer,'0')
        elif kind=='label_furniture':
            for e in msp:
                if e.dxftype()=='TEXT' and e.dxf.text=='C3':e.translate(300,0,0)
            msp.add_lwpolyline([(2400,1800),(3100,1800),(3100,2300),(2400,2300)],close=True,dxfattribs={'layer':'COLUMN'})
            msp.add_text('FURNITURE / DESK',dxfattribs={'insert':(2500,2070),'height':60})
        else:
            # Re-express B1's same four source edges as a polyline on a wrong layer.
            edges=[e for e in msp if e.dxftype()=='LINE' and e.dxf.layer=='BEAM' and max(e.dxf.start.y,e.dxf.end.y)<600]
            from shapely.geometry import LineString
            from shapely.ops import polygonize
            polygons=list(polygonize([LineString([list(e.dxf.start)[:2],list(e.dxf.end)[:2]]) for e in edges]))
            assert len(polygons)==1
            msp.add_lwpolyline(list(polygons[0].exterior.coords)[:-1],close=True,dxfattribs={'layer':'COLUMN'})
            for e in edges:msp.delete_entity(e)
        doc.saveas(out/'plan.dxf');shutil.copy2(source/'schedule.dxf',out/'schedule.dxf')
        spec=yaml.safe_load((source/'case.yaml').read_text(encoding='utf-8'));spec['case_id']=name
        (out/'case.yaml').write_text(yaml.safe_dump(spec,allow_unicode=True,sort_keys=False),encoding='utf-8')
        truth=json.loads((source/'reference.json').read_text(encoding='utf-8'))
        for row in truth:row['case_id']=name
        (out/'reference.json').write_text(json.dumps(truth,indent=2),encoding='utf-8')
        (out/'scenario.json').write_text(json.dumps(dict(dataset_kind='synthetic_dev',real_engineering_case=False,
            controlled_change=kind,reference_basis='Original design parameters copied independently; recognition never reads reference.json.'),indent=2),encoding='utf-8')
        print(name)

if __name__=='__main__':main()

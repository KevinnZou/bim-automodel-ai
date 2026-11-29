"""Controlled source variations for tool use and aligned double-line walls.

Reference geometry is copied/transformed from design parameters, never predictions.
"""
from pathlib import Path
import json,math,shutil
import ezdxf,yaml
from ezdxf.math import Matrix44

ROOT=Path(__file__).resolve().parents[1]


def main():
    for name,angle in [('tool_01_parallel_mixed',0),('tool_02_parallel_rotated',23)]:
        source=ROOT/'data/ai_dev/ai_02_label_furniture';out=ROOT/'data/tool_dev'/name
        out.mkdir(parents=True,exist_ok=True)
        doc=ezdxf.readfile(source/'plan.dxf');msp=doc.modelspace()
        doc.layers.new('A-PAIR')
        for e in list(msp):
            if e.dxftype()=='LINE' and e.dxf.layer=='WALL' and max(e.dxf.start.y,e.dxf.end.y)<=200:
                if abs(e.dxf.start.x-e.dxf.end.x)<1:msp.delete_entity(e)
                else:e.dxf.layer='A-PAIR'
            if e.dxftype()=='TEXT' and e.dxf.text=='W1':e.translate(0,-350,0)
        if angle:
            # INSERT preserves nested-block evidence and tests a rotated local view.
            block=doc.blocks.new('ROTATED_PLAN')
            for e in list(msp):msp.move_to_layout(e,block)
            msp.add_blockref('ROTATED_PLAN',(12000,-3000),dxfattribs={'rotation':angle})
        doc.saveas(out/'plan.dxf');shutil.copy2(source/'schedule.dxf',out/'schedule.dxf')
        spec=yaml.safe_load((source/'case.yaml').read_text(encoding='utf-8'));spec['case_id']=name
        (out/'case.yaml').write_text(yaml.safe_dump(spec,allow_unicode=True,sort_keys=False),encoding='utf-8')
        truth=json.loads((source/'reference.json').read_text(encoding='utf-8'))
        for row in truth:
            row['case_id']=name
            if angle:
                transform=Matrix44.chain(Matrix44.z_rotate(math.radians(angle)),Matrix44.translate(12000,-3000,0))
                row['footprint_mm']=[list(transform.transform((x,y,0)))[:2] for x,y in row['footprint_mm']]
                row['x_mm'],row['y_mm']=row['footprint_mm'][0];row['rotation_deg']+=angle
        (out/'reference.json').write_text(json.dumps(truth,indent=2),encoding='utf-8')
        (out/'scenario.json').write_text(json.dumps(dict(dataset_kind='synthetic_dev',real_engineering_case=False,
            controlled_change='W1 has two aligned uncapped lines on a generic layer; displaced W1/C3 labels and furniture distractor',
            rotation_deg=angle,reference_basis='Independent original design geometry and explicit coordinate transform; never recognized output.'),indent=2),encoding='utf-8')
        print(name)


if __name__=='__main__':main()

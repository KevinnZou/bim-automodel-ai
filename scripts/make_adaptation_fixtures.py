"""Deterministic unfamiliar-input fixtures; synthetic, never real accuracy truth."""
from pathlib import Path
import json,math
import ezdxf
from bim_automodel.pipeline import ROOT


VARIANTS={
    'plural_layers':dict(plural=True),
    'rotated_31deg':dict(rotation=31.),
    'mirrored':dict(mirror=True,translation=(12000,0)),
    'centimetres':dict(unit=5,factor=.1),
    'metres':dict(unit=6,factor=.001),
    'inches':dict(unit=1,factor=1/25.4),
    'large_coordinates':dict(translation=(2500000,1300000)),
    'neutral_layers':dict(neutral=True),
    'unitless':dict(unit=0),
}


def make_case(destination,**options):
    destination=Path(destination);destination.parent.mkdir(parents=True,exist_ok=True)
    doc=ezdxf.new('R2013');doc.units=options.get('unit',4);m=doc.modelspace()
    rows=json.loads((ROOT/'data/synthetic_dev/demo_01_basic/reference.json').read_text(encoding='utf-8'))
    angle=math.radians(options.get('rotation',0));factor=options.get('factor',1.);tx,ty=options.get('translation',(0,0))
    def point(x,y):
        if options.get('mirror'):x=-x
        return ((x*math.cos(angle)-y*math.sin(angle)+tx)*factor,(x*math.sin(angle)+y*math.cos(angle)+ty)*factor)
    for index,row in enumerate(rows):
        layer='0' if options.get('neutral') else 'A-'+row['category'].upper()+('S' if options.get('plural') else '')
        if layer not in doc.layers:doc.layers.new(layer)
        m.add_lwpolyline([point(x,y) for x,y in row['footprint_mm']],close=True,dxfattribs={'layer':layer})
        if not options.get('neutral'):
            xy=row['footprint_mm'];center=(sum(p[0] for p in xy)/len(xy),sum(p[1] for p in xy)/len(xy))
            m.add_text(row['component_id'],dxfattribs={'insert':point(*center),'height':80*factor})
            text=f"{row['component_id']} {row['category'].upper()} L={row['length_mm']} W={row['width_mm']} H={row['height_mm']} Z={row['z_mm']} mm"
            if row.get('host_id'):text+=' HOST='+row['host_id']
            m.add_text(text,dxfattribs={'insert':point(9000,-index*300),'height':100*factor})
    m.add_text('SYNTHETIC_ADAPTATION_FIXTURE',dxfattribs={'insert':point(0,-2000),'height':100*factor})
    doc.saveas(destination);return destination


def make_all(folder=None):
    folder=Path(folder or ROOT/'data/adaptation_dev');folder.mkdir(parents=True,exist_ok=True)
    paths=[make_case(folder/(name+'.dxf'),**options) for name,options in VARIANTS.items()]
    (folder/'README.txt').write_text('Synthetic software robustness fixtures: plural layers, rotation, reflection, cm/m/inch, large coordinates, unitless and neutral layers. Neutral layers intentionally produce a traceable reference model, not recognized BIM. No engineering accuracy evidence.\n')
    return paths


if __name__=='__main__':
    for path in make_all():print(path)

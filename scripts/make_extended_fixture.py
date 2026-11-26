"""Synthetic source fixture for roofs, stairs, rails, curtain walls and curves."""
from pathlib import Path
import ezdxf
from bim_automodel.pipeline import ROOT


def make_fixture(destination=None):
    destination=Path(destination or ROOT/'data/building_dev/基础完整建筑.dxf');destination.parent.mkdir(parents=True,exist_ok=True)
    doc=ezdxf.readfile(ROOT/'data/synthetic_dev/demo_01_basic/plan.dxf');m=doc.modelspace()
    # All additional geometry is explicit test input, not hidden expected output.
    for layer in ['A-ROOF','A-STAIR','A-ROOF-RAILING','A-CURTAIN-WALL','FURNITURE']:
        if layer not in doc.layers:doc.layers.new(layer)
    m.add_lwpolyline([(0,0),(6000,0),(6000,4500),(0,4500)],close=True,dxfattribs={'layer':'A-ROOF'})
    m.add_lwpolyline([(300,300),(4800,300),(4800,3300),(300,3300)],close=True,dxfattribs={'layer':'A-STAIR'})
    m.add_polyline3d([(0,0,3000),(6000,0,3000),(6000,4500,3000)],dxfattribs={'layer':'A-ROOF-RAILING'})
    m.add_line((0,4500),(6000,4500),dxfattribs={'layer':'A-CURTAIN-WALL'})
    # Independent inclined source roof, to verify its pitch survives IFC output.
    m.add_3dface([(15000,0,3000),(19000,0,4000),(19000,4000,4000),(15000,4000,3000)],dxfattribs={'layer':'A-ROOF'})
    b=doc.blocks.new('ELLIPTICAL_TABLE')
    b.add_ellipse((0,0),major_axis=(600,0),ratio=.5)
    m.add_blockref('ELLIPTICAL_TABLE',(5000,3600),dxfattribs={'layer':'FURNITURE','xscale':-1,'yscale':1.5})
    m.add_text('SYNTHETIC_EXTENDED_BUILDING / source fixture, not real accuracy evidence',dxfattribs={'insert':(0,-1500),'height':150})
    doc.saveas(destination);return destination


if __name__=='__main__':print(make_fixture())

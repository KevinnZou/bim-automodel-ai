"""Synthetic source blocks for stable desk/chair/cabinet demonstration."""
from pathlib import Path
import ezdxf
from make_interior_fixture import generate as interior

ROOT=Path(__file__).resolve().parents[1]


def generate(path=None):
    path=interior(path or ROOT/'data/furniture_dev/基础桌椅布置.dxf')
    doc=ezdxf.readfile(path);doc.layers.new('FURNITURE');m=doc.modelspace()
    def box(block,x,y,w,h):block.add_lwpolyline([(x,y),(x+w,y),(x+w,y+h),(x,y+h)],close=True)
    desk=doc.blocks.new('DESK_1200');box(desk,0,0,1200,600)
    chair=doc.blocks.new('CHAIR_500');box(chair,0,0,500,500);chair.add_arc((250,420),250,0,180)
    cabinet=doc.blocks.new('CABINET_1600');box(cabinet,0,0,1600,450);cabinet.add_line((800,0),(800,450))
    sofa=doc.blocks.new('SOFA_1800');box(sofa,0,0,1800,750);sofa.add_line((0,600),(1800,600))
    round_table=doc.blocks.new('ROUND_TABLE');round_table.add_circle((0,0),500)
    group=doc.blocks.new('办公布置');group.add_blockref('DESK_1200',(0,0));group.add_blockref('CHAIR_500',(50,900));group.add_blockref('CHAIR_500',(650,900))
    for y in (700,6800):
        for x in (1400,7400,13400):m.add_blockref('办公布置',(x,y),dxfattribs={'layer':'FURNITURE'})
    for x in (1500,7500,13500):m.add_blockref('CABINET_1600',(x,3200),dxfattribs={'layer':'FURNITURE'})
    m.add_blockref('ROUND_TABLE',(4500,8200),dxfattribs={'layer':'FURNITURE'})
    m.add_blockref('SOFA_1800',(9800,8800),dxfattribs={'layer':'FURNITURE','xscale':-1})
    m.add_lwpolyline([(15500,8500),(16400,8500),(16400,9000),(15500,9000)],close=True,dxfattribs={'layer':'FURNITURE'})
    doc.saveas(path)
    return path


if __name__=='__main__':print(generate())

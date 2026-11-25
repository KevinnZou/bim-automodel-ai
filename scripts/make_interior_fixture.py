"""Deterministic, explicitly synthetic seven-space interior demonstration."""
from pathlib import Path
import ezdxf

ROOT=Path(__file__).resolve().parents[1]


def generate(path=None):
    path=Path(path or ROOT/'data/interior_dev/基础内部布局.dxf')
    path.parent.mkdir(parents=True,exist_ok=True)
    doc=ezdxf.new('R2010');doc.units=4
    for name in ['A-WALL','A-COLUMN','A-DOOR','A-WINDOW','房间名称','NOTE']:
        doc.layers.new(name)
    m=doc.modelspace()
    def rect(layer,x,y,w,h):
        m.add_lwpolyline([(x,y),(x+w,y),(x+w,y+h),(x,y+h)],close=True,dxfattribs={'layer':layer})
    for x,y,w,h in [(0,0,18000,200),(0,9800,18000,200),(0,200,200,9600),(17800,200,200,9600),
                     (200,3800,17600,200),(200,6000,17600,200)]:rect('A-WALL',x,y,w,h)
    for x in (5900,11900):
        rect('A-WALL',x,200,200,3600);rect('A-WALL',x,6200,200,3600)
    rect('A-COLUMN',8700,4700,600,600)
    for x in (2600,8600,14600):
        for y in (3800,6000):rect('A-DOOR',x,y,900,200)
        for y in (0,9800):rect('A-WINDOW',x+1200,y,1800,200)
    for y in (0,9800):rect('A-DOOR',8000,y,900,200)
    for name,x,y in [('办公室',2300,1800),('会议室',8300,1800),('值班室',14300,1800),
                     ('活动室',2300,8000),('培训室',8300,8000),('接待室',14300,8000),('走廊',10800,5000)]:
        m.add_text(name,dxfattribs={'layer':'房间名称','height':240,'insert':(x,y)})
    m.add_text('基础内部布局（合成演示）',dxfattribs={'layer':'NOTE','height':300,'insert':(1000,11000)})
    doc.saveas(path)
    return path


if __name__=='__main__':print(generate())

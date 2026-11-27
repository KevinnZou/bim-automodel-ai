"""A furnished community-center CAD input, authored independently of recognition.

Single floor with source dimension schedules, ten named spaces, furniture,
plumbing, roof, stair and rails. This is synthetic demonstration data, not a real
engineering case or a claim about accuracy on unfamiliar drawings.
"""
from collections import Counter
import json
import math
from pathlib import Path

import ezdxf
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / 'data/classroom_demo'
FILENAME = '社区服务中心_含家具.dxf'


def generate(folder=FOLDER):
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    doc = ezdxf.new('R2010'); doc.units = 4
    for layer, color in [('WALL',7),('COLUMN',4),('BEAM',6),('SLAB',8),('DOOR',3),('WINDOW',5),
        ('FURNITURE',30),('SANITARY',4),('A-ROOF',8),('A-STAIR',2),('A-RAILING',4),('房间名称',7),('ANNOTATION',8)]:
        doc.layers.new(layer, dxfattribs={'color':color})
    m = doc.modelspace(); counters = Counter(); specifications = []

    def outline(target, x, y, width, depth, layer='0'):
        return target.add_lwpolyline([(x,y),(x+width,y),(x+width,y+depth),(x,y+depth)],close=True,dxfattribs={'layer':layer})

    def building(kind, x, y, length, width, height, z=0, angle=0):
        counters[kind] += 1
        code = {'wall':'W','column':'C','beam':'B','slab':'S','door':'D','window':'N'}[kind]+str(counters[kind])
        a = math.radians(angle)
        points = [(x+u*math.cos(a)-v*math.sin(a),y+u*math.sin(a)+v*math.cos(a))
                  for u,v in [(0,0),(length,0),(length,width),(0,width)]]
        m.add_lwpolyline(points,close=True,dxfattribs={'layer':kind.upper()})
        m.add_text(code,dxfattribs={'layer':'ANNOTATION','height':90,'insert':tuple(sum(p[j] for p in points)/4 for j in (0,1))})
        row=f'{code} {kind.upper()} L={length:g} W={width:g} H={height:g} Z={z:g} mm'
        m.add_text(row,dxfattribs={'layer':'ANNOTATION','height':105,'insert':(26000,-len(specifications)*180)})
        specifications.append(dict(code=code,category=kind,length_mm=length,width_mm=width,height_mm=height,z_mm=z))

    for x,y,w,d in [(0,0,24000,200),(0,15800,24000,200),(0,200,200,15600),(23800,200,200,15600),
        (200,6800,23600,200),(200,9000,23600,200),(7900,200,200,6600),(15900,200,200,6600),
        (5900,9200,200,6600),(11900,9200,200,6600),(17900,9200,200,6600),(20800,9200,200,6600),
        (12100,12500,5800,200)]:
        building('wall',x,y,w,d,3300)
    for x,y in [(200,200),(7500,200),(15500,200),(23200,200),(200,15200),(5500,15200),
                (11500,15200),(17300,15200),(23200,15200),(7500,7600),(15500,7600)]:
        building('column',x,y,600,600,3300)
    building('slab',0,0,24000,16000,150,-150)
    for y in (250,15500):building('beam',800,y,22400,300,400,2900)
    for x in (2900,10800,20400):building('door',x,6800,1000,200,2200)
    for x in (2500,8500,14500,18700,22000):building('door',x,9000,900,200,2200)
    building('door',13000,12500,900,200,2200)
    building('door',20000,0,1500,200,2400)
    building('door',24000,7500,1000,200,2200,angle=90)
    for x in (1200,4200,9000,12500,17200,21200):building('window',x,0,1800,200,1600,900)
    for x in (1800,7500,13000,18500,21500):building('window',x,15800,1500,200,1500,1000)
    for x,y,w,d in [(19600,10400,100,1500),(18100,11800,1600,100),(22500,10400,100,1500),(21000,11800,1600,100)]:
        building('wall',x,y,w,d,1200)

    def block(name,w,d,detail=None):
        b=doc.blocks.new(name);outline(b,0,0,w,d)
        if detail:detail(b)
        return b
    block('DESK_1200',1200,650,lambda b:b.add_line((150,500),(1050,500)))
    block('TABLE_MEETING',2400,1100)
    block('TABLE_COFFEE',1000,650)
    block('TABLE_SERVICE',2200,700)
    block('CHAIR_500',500,500,lambda b:b.add_line((0,435),(500,435)))
    block('CABINET_1500',1500,450,lambda b:b.add_line((750,0),(750,450)))
    block('SOFA_1800',1800,750,lambda b:b.add_line((0,620),(1800,620)))
    b=block('opaque-sleep',700,2000)
    b.add_line((0,1650),(700,1650));b.add_line((0,1650),(700,0))
    b=doc.blocks.new('TOILET_PAN')
    # A source outer envelope and bowl; vertical fixture shape remains assumed.
    from shapely.geometry import Polygon,box
    oval=Polygon([(225*math.cos(n*math.tau/64),350*math.sin(n*math.tau/64)) for n in range(64)])
    pts=list(oval.union(box(-225,210,225,400)).exterior.coords)[:-1]
    b.add_lwpolyline(pts,close=True);b.add_line((-225,210),(225,210));b.add_ellipse((0,-20),major_axis=(0,230),ratio=.7)
    b=doc.blocks.new('WASHBASIN')
    for rx,ry in [(325,250),(265,190)]:
        b.add_lwpolyline([(rx*math.cos(n*math.tau/64),ry*math.sin(n*math.tau/64)) for n in range(64)],close=True)
    b.add_circle((0,0),20);b.add_line((0,180),(0,240))
    block('URINAL',350,450)
    source_furniture=[]
    def put(name,x,y,angle=0,mirror=False):
        layer='SANITARY' if name in ('TOILET_PAN','WASHBASIN','URINAL') else 'FURNITURE'
        m.add_blockref(name,(x,y),dxfattribs={'layer':layer,'rotation':angle,'xscale':-1 if mirror else 1})
        source_furniture.append(dict(block=name,x_mm=x,y_mm=y,rotation_deg=angle,mirrored=mirror))
    # Reading room and training room: independent rows and desk/chair symbols.
    for x in (1000,3300,5600):
        for y in (900,2800,4700):
            put('DESK_1200',x,y);put('CHAIR_500',x+350,y+900)
    for x in (8700,11000,13300):
        for y in (900,2800,4700):
            put('DESK_1200',x,y);put('CHAIR_500',x+50,y+900);put('CHAIR_500',x+650,y+900)
    for x in (1000,3400):
        put('DESK_1200',x,10400);put('CHAIR_500',x+350,11300);put('CABINET_1500',x,14000)
    put('TABLE_MEETING',7500,11000)
    for x in (7650,8450,9250):
        put('CHAIR_500',x,10300,180);put('CHAIR_500',x,12400)
    put('CHAIR_500',6900,11300,90);put('CHAIR_500',10600,11800,-90)
    put('CABINET_1500',7000,14500)
    for x in (1000,3500,6000):put('CABINET_1500',x,6200)
    put('SOFA_1800',17100,1500);put('SOFA_1800',23400,4000,mirror=True)
    put('TABLE_COFFEE',19700,2700);put('TABLE_SERVICE',18600,4900)
    for x in range(16900,22000,850):put('CHAIR_500',x,5900)
    put('opaque-sleep',13400,9800);put('opaque-sleep',15700,9800)
    for x in (18550,21500):
        for y in (10800,13200):put('TOILET_PAN',x,y)
    for x in (19800,21600,23100):put('WASHBASIN',x,9600)
    for x in (18400,19700):put('URINAL',x,14600)
    # Explicit source objects for the building envelope and circulation core.
    roof=outline(m,-100,-100,24200,16200,'A-ROOF');roof.dxf.elevation=3300
    outline(m,12500,13000,4800,2400,'A-STAIR')
    m.add_polyline3d([(0,0,3420),(24000,0,3420),(24000,16000,3420)],dxfattribs={'layer':'A-RAILING'})
    rooms=[('阅览室',3000,6200),('培训室',10300,6200),('接待大厅',18100,6200),('办公室',1500,15000),
           ('会议室',7800,15000),('休息室',12700,12100),('楼梯间',13800,15600),('男卫生间',18200,15300),
           ('女卫生间',21200,15300),('走廊',10300,8100)]
    for name,x,y in rooms:m.add_text(name,dxfattribs={'layer':'房间名称','height':230,'insert':(x,y)})
    m.add_text('SYNTHETIC COMMUNITY CENTER / units:mm / not a real engineering case',dxfattribs={'layer':'ANNOTATION','height':180,'insert':(0,17800)})
    m.add_text('各层层高 3300mm',dxfattribs={'layer':'ANNOTATION','height':180,'insert':(0,17300)})
    path=folder/FILENAME;doc.saveas(path)
    metadata=dict(title='社区服务中心 · 带家具完整示例',synthetic=True,unit='mm',width_mm=24000,depth_mm=16000,
        source_room_labels=len(rooms),source_building_counts=dict(counters),source_furniture_count=len(source_furniture),
        source_furniture=source_furniture,description='阅览、培训、会议、接待、休息及男女卫生间；含桌椅柜、床、沙发、洁具、楼梯、屋顶和栏杆。',
        limitations='合成课堂输入；家具竖向尺寸与楼梯细节采用演示模板，不作为真实工程准确率依据。')
    (folder/'description.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n')
    preview(doc,folder/'preview.png')
    return path


def preview(doc,path):
    """Source CAD only, without the schedule margin or a precomputed model."""
    from bim_automodel.preview import font
    from bim_automodel.cad import parse_dxf
    drawing=parse_dxf(Path(path).with_name(FILENAME))
    image=Image.new('RGB',(1100,800),'#f6f8fa');pen=ImageDraw.Draw(image)
    scale=1000/24000
    def xy(p):return (50+p[0]*scale,745-p[1]*scale)
    palette={'WALL':'#182536','COLUMN':'#4385b7','DOOR':'#00877e','WINDOW':'#4385b7','FURNITURE':'#976d3d','SANITARY':'#4385b7'}
    for e in drawing['entities']:
        if e['layer']=='房间名称':
            pen.text(xy(e['points_mm'][0]),e['text'],fill='#182536',font=font(17));continue
        if e['layer'] not in palette:continue
        pts=e.get('curve_points_mm') or e.get('points_mm',[])
        if e['type'] not in ('LINE','LWPOLYLINE','POLYLINE','ARC','CIRCLE','ELLIPSE') or len(pts)<2:continue
        points=[xy(p) for p in pts]
        if e.get('closed'):points.append(points[0])
        pen.line(points,fill=palette[e['layer']],width=2 if e['layer'] in ('WALL','COLUMN') else 1)
    pen.text((50,20),'社区服务中心 · 合成 CAD 原图',fill='#182536',font=font(25))
    image.save(path)


if __name__=='__main__':
    print(generate())

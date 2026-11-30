"""Readable source-only local crops, referenced by stable proposal IDs."""
from pathlib import Path
import math
from PIL import Image,ImageDraw


def source_gallery(drawing,examples,target,columns=2):
    from .preview import render_plan,font
    target=Path(target);target.parent.mkdir(parents=True,exist_ok=True)
    tiles=[]
    for index,(identifier,entity) in enumerate(examples):
        points=entity.get('native_component',{}).get('footprint_mm') or entity.get('curve_points_mm') or entity.get('points_mm',[])
        if not points:continue
        xs,ys=[p[0] for p in points],[p[1] for p in points]
        pad=min(1500.,max(400.,max(max(xs)-min(xs),max(ys)-min(ys))*.25))
        bounds=[min(xs)-pad,min(ys)-pad,max(xs)+pad,max(ys)+pad]
        file=target.parent/f'{target.stem}-crop-{index+1:03}.png'
        render_plan(drawing,[],file,bounds_mm=bounds,show_source_text=True)
        with Image.open(file) as im:tile=im.convert('RGB').resize((700,500))
        pen=ImageDraw.Draw(tile);pen.rectangle((0,0,700,32),fill='white');pen.text((8,5),identifier+' · '+entity['uid'],font=font(16),fill='#172d3d')
        tiles.append(tile)
    if not tiles:return None
    image=Image.new('RGB',(columns*700,math.ceil(len(tiles)/columns)*500),'white')
    for i,tile in enumerate(tiles):image.paste(tile,(i%columns*700,i//columns*500))
    image.save(target);return target

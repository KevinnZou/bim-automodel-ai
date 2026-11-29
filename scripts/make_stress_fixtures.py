"""Controlled negative inputs. Actual failures are collected only after processing.

Original design truth stays independent; corrupted/missing inputs are explicitly
identified as robustness tests, not formal real-world accuracy measurements.
"""
from pathlib import Path
import json
import ezdxf
from ezdxf import units

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/synthetic_dev/demo_01_basic'
OUT=ROOT/'data/stress_dev'
SCENARIOS=[
 ('stress_01_missing_height','W1 高度标注缺失','尺寸信息不足','补充可追溯高度标注'),
 ('stress_02_missing_schedule','B1 尺寸表行缺失','尺寸提取缺失','增加梁截面与标高表的解析覆盖'),
 ('stress_03_invalid_host','D1 表中所属墙编号不存在','连接关系异常','跨检查编号和空间归属并提示冲突'),
 ('stress_04_bad_units','源文件单位头被改为厘米，原始几何及标注仍按毫米设计','输入单位冲突','比较源标注与几何比例，拒绝冲突尺寸'),
 ('stress_05_furniture','家具矩形放在柱图层','类别混淆与误报','加入家具块和语义排除规则'),
 ('stress_06_duplicate','C1 几何重复','重复误报','检测重复实体并保留去重证据'),
 ('stress_07_missing_wall','W3 轮廓缺失但文字仍在','漏识别','联查孤立编号和表格行'),
 ('stress_08_wrong_layer','梁 B1 的图层误标为 COLUMN','类别冲突','融合图层与表格并保留不确定状态'),
 ('stress_09_open_loop','C2 四条边缺少一条，轮廓不闭合','漏识别','报告开放边界并研究有标注约束的重建'),
 ('stress_10_moved_label','C3 编号距轮廓中心偏移 300mm','标注归属失败','改进编号与轮廓匹配，避免无限扩大搜索半径'),
 ('stress_11_curved_wall','W4 包含曲线边，超出矩形模型支持','几何能力限制','支持曲线轮廓或保留明确限制'),
 ('stress_12_shifted_wall','W1 轮廓及编号偏移，D1 未同步移动','位置与连接异常','交叉检查墙体、门洞和轴网一致性'),
]


def main():
    source=json.loads((BASE/'reference.json').read_text(encoding='utf-8'))
    scenarios=[]
    for index,(name,change,family,improvement) in enumerate(SCENARIOS,1):
        folder=OUT/name;folder.mkdir(parents=True,exist_ok=True)
        doc=ezdxf.readfile(BASE/'plan.dxf');msp=doc.modelspace()
        by_label={r['component_id']:r for r in source}
        def shape(label):return doc.entitydb[by_label[label]['source_entity_id']]
        def schedule(label):return doc.entitydb[by_label[label]['schedule_entity_id']]
        if index==1:schedule('W1').dxf.text=schedule('W1').dxf.text.replace('H=3000','H=UNKNOWN')
        elif index==2:msp.delete_entity(schedule('B1'))
        elif index==3:schedule('D1').dxf.text=schedule('D1').dxf.text.replace('HOST=W1','HOST=W99')
        elif index==4:doc.units=units.CM
        elif index==5:msp.add_lwpolyline([(2400,1800),(3100,1800),(3100,2300),(2400,2300)],close=True,dxfattribs={'layer':'COLUMN'})
        elif index==6:msp.add_entity(shape('C1').copy())
        elif index==7:msp.delete_entity(shape('W3'))
        elif index==8:shape('B1').dxf.layer='COLUMN'
        elif index==9:
            e=shape('C2');points=list(e.vertices_in_wcs())
            for a,b in zip(points,points[1:]):msp.add_line(a,b,dxfattribs={'layer':e.dxf.layer})
            msp.delete_entity(e)
        elif index==10:doc.entitydb[by_label['C3']['id_label_entity_id']].translate(300,0,0)
        elif index==11:
            e=shape('W4');pts=e.get_points();pts[0]=(*pts[0][:4],.1);e.set_points(pts)
        elif index==12:
            shape('W1').translate(3000,0,0)
            doc.entitydb[by_label['W1']['id_label_entity_id']].translate(3000,0,0)
        doc.saveas(folder/'plan.dxf')
        truth=[{**r,'case_id':name,'dataset_kind':'synthetic_stress'} for r in source]
        (folder/'reference.json').write_text(json.dumps(truth,indent=2))
        meta=dict(case_id=name,dataset_kind='synthetic_stress',controlled_input_change=change,
                  expected_family=family,improvement=improvement,real_engineering_case=False)
        (folder/'scenario.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2))
        scenarios.append(meta)
    (OUT/'manifest.json').write_text(json.dumps({'dataset_kind':'synthetic_stress','scenarios':scenarios},ensure_ascii=False,indent=2))
    print('Generated',len(scenarios),'explicit synthetic robustness scenarios; no prediction metrics generated here.')

if __name__=='__main__':main()

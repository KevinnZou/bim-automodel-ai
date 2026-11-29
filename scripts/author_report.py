"""Author a development report from frozen result JSON; run with bundled docx runtime."""
from pathlib import Path
import json,sys
from docx import Document
from docx.shared import Inches,Pt,RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.table import WD_TABLE_ALIGNMENT,WD_CELL_VERTICAL_ALIGNMENT

out=Path(sys.argv[1]);d=json.loads((out/'report_data.json').read_text(encoding='utf-8'))
doc=Document();sec=doc.sections[0]
sec.top_margin=Inches(.75);sec.bottom_margin=Inches(.7);sec.left_margin=Inches(.8);sec.right_margin=Inches(.8)
sec.page_width=Inches(8.27);sec.page_height=Inches(11.69)
for name,size in [('Normal',11),('Title',24),('Heading 1',17),('Heading 2',13)]:
 style=doc.styles[name];style.font.name='Arial Unicode MS';style.font.size=Pt(size);style.font.color.rgb=RGBColor.from_string('000000')
 style.element.rPr.rFonts.set(qn('w:eastAsia'),'Arial Unicode MS')
 style.paragraph_format.space_after=Pt(7)
doc.styles['Normal'].paragraph_format.line_spacing=1.2
footer=sec.footer.paragraphs[0]
footer.text='CAD识别与IFC翻模  开发阶段报告草稿  '
fld=OxmlElement('w:fldSimple');fld.set(qn('w:instr'),'PAGE');footer._p.append(fld)
for r in footer.runs:r.font.size=Pt(9)

def p(text,style=None):return doc.add_paragraph(str(text),style)
def h(text):return doc.add_heading(text,1)
def table(headers,rows,widths=None):
 t=doc.add_table(rows=1,cols=len(headers));t.alignment=WD_TABLE_ALIGNMENT.CENTER;t.autofit=False
 if widths:
  for column,width in zip(t.columns,widths):column.width=Inches(width)
 for cell,value in zip(t.rows[0].cells,headers):cell.text=str(value)
 repeat=OxmlElement('w:tblHeader');t.rows[0]._tr.get_or_add_trPr().append(repeat)
 for row in rows:
  for cell,value in zip(t.add_row().cells,row):cell.text=str(value)
 for i,row in enumerate(t.rows):
  for j,cell in enumerate(row.cells):
   cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
   if widths:cell.width=Inches(widths[j])
   pr=cell._tc.get_or_add_tcPr();b=OxmlElement('w:tcBorders')
   for side in ('top','left','bottom','right'):
    x=OxmlElement('w:'+side);x.set(qn('w:val'),'single');x.set(qn('w:sz'),'4');x.set(qn('w:color'),'D9D9D9');b.append(x)
   pr.append(b)
   if i==0 or i%2==0:
    sh=OxmlElement('w:shd');sh.set(qn('w:fill'),'DCE7EE' if i==0 else 'F4F6F8');pr.append(sh)
   for para in cell.paragraphs:
    para.paragraph_format.space_after=Pt(5);para.paragraph_format.space_before=Pt(5)
    for run in para.runs:run.font.size=Pt(9.5);run.bold=i==0
 p('')
 return t

p(d['title'],'Title')
p('开发阶段报告草稿')
p('本报告记录当前课程原型的实现范围、合成开发样例、可复算评测与受控压力测试。主链路已能自动处理多图案例并生成带来源信息的IFC，正式工程案例、大模型实测和人工翻模对照仍待完成。')
p('本报告中的性能数值仅来自保存的实际运行输出。现有样例为程序生成的示意施工图，参考值来自设计参数，不能据此宣称真实工程识别准确率。')
h('任务范围与实现状态')
table(['课程要求','当前证据'],[
 ['不少于五类构件','支持墙 柱 梁 板 门 窗六类常规构件'],
 ['整批自动处理','按案例清单导入建筑平面与独立尺寸表并保存每次运行'],
 ['尺寸位置可核对','保留源图元 标注单元格 比例标定与计算依据'],
 ['IFC与合规报告','实际IFC几何 关系 IDS和schema报告'],
 ['正式工程实验','真实工程案例和人工记录尚未补齐']],[1.6,4.9])
h('运行版本')
p(f'主批次编号 {d["run_id"]}')
p(f'代码提交 {d["git_commit"] or "尚未冻结"}。运行时工作区是否有修改：{d["git_dirty"]}。输入、配置、Prompt和源码哈希见运行清单。')
p('成员姓名和贡献由三位组员据实补充。系统未生成任何人工工时、人工准确率或虚构模型账单。')
doc.add_page_break()

h('输入资料与处理方法')
p('基础DXF、LINE围合轮廓、独立中文尺寸表以及经过两点标定的矢量PDF均在本地处理。多张几何图只有在清单中声明已经核验坐标对齐及其证据后才允许合并。')
table(['案例','输入特点','候选','IFC','未解决'],[[c['case_id'].replace('course_',''),('LINE与独立表' if 'lines' in c['case_id'] else '中性图层与中文表' if 'tables' in c['case_id'] else '标定矢量PDF与表'),c['predicted_count'],c['ifc_count'],c['unresolved_count']] for c in d['cases']],[1.6,2.6,.7,.7,.8])
p('尺寸表按文字坐标形成行列，用明确单位的表头解释数值。构件编号与平面轮廓关联后，程序交叉检查几何长宽与表中长宽。没有依据的高度、厚度或底标高保持未知。')
p('PDF标定使用原文件中已有的尺寸文字和两点距离。标定页建立明确的局部坐标系；扫描PDF和未标定PDF不进入确定尺寸建模。')
h('几何与拓扑')
p('内部长度统一为毫米，IFC写入统一转换为米。门窗使用IfcOpeningElement及填充关系在所属墙上开洞。墙体相邻、梁柱交叠和构件底部与板顶接触按源几何计算并输出关系，不推断结构安全结论。')
h('大模型边界')
p('适配层提供图纸预览、候选和文字证据，模型只承担类别与语义判断。模型输出必须引用已有实体并通过JSON Schema检查，模型给出的新尺寸字段会被拒绝。缺少密钥时不运行模型，也不将规则结果冒充大模型实验。')
doc.add_page_break()

h('评测结果与对照')
p('评测按同案例、同楼层、同类别进行一对一空间匹配，IoU阈值见冻结配置。尺寸误差只在可核验的匹配值上计算，并同时报告覆盖率。未解决构件不自动当作漏识别。')
table(['类别','TP','FP','FN','F1','高度误差毫米'],[[r['category'],r['tp'],r['fp'],r['fn'],f"{float(r['f1'] or 0):.3f}",f"{float(r['height_mm_mae'] or 0):.3f}"] for r in d['metrics']],[1.35,.65,.65,.65,.85,1.5])
p('上述高分来自已知生成规则的合成样例。它证明这一输入范围内的管线一致性，尚未证明对真实工程图的泛化能力。')
table(['方案','状态','总体F1','IFC构件'],[[r['mode'],r['status'],f"{float(r['f1']):.3f}" if r.get('f1') else '未运行',r.get('geometry_resolved') or '未运行'] for r in d['comparisons']],[1.7,1.6,1.4,1.3])
p('仅图层基线仍从源标注读取尺寸，但不使用尺寸表的类别语义。规则方案加入尺寸表语义与一致性检查。大模型组因配置缺失未运行，不能比较其准确率或成本。')
p('IFC schema、实际几何生成和最小IDS信息要求均独立检查。IDS合规率只描述要求的属性是否满足，不代替识别精度和工程正确性验证。')
doc.add_page_break()

h('失败分析与改进')
p(f'本次压力测试中，{d["stress"]["observed_synthetic_scenarios"]}个独立受控输入场景实际产生问题。完整截图、输入副本、预测与参考以及改进建议见failure_catalog目录。正式工程失败案例数量仍为0。')
scenarios=d['stress']['scenarios']
table(['场景','受控变化','实际问题'],[[r['scenario_id'].replace('stress_',''),r['source_input_change'],r['observed_failure_type']] for r in scenarios],[1.5,3.25,1.75])
p('这些输入包含缺失高度、缺失表行、错误所属墙、冲突单位、家具误报、重复图元、漏墙、类别冲突、开放轮廓、编号偏移、曲线轮廓和墙洞位置不一致。程序按实际检测结果收集问题，不直接把场景名称当作识别失败。')
p('改进优先级为：扩展实际图纸标注解析，加入重复图元检查，改进编号归属，再处理更复杂的轮廓和跨图关系。正式案例上的F1低于0.6类别需结合原图逐项分析。')
doc.add_page_break()

h('演示与正式提交准备')
p('现场演示按上传案例包、运行批处理、查看IFC、核对一个尺寸来源、运行参考评测和查看实际问题截图的顺序开展。离线三维查看页与全部中间结果可作为已生成结果备份。')
table(['待补项','需要的实际材料'],[
 ['工程案例','三至四套施工图或老师明确认可的替代案例'],
 ['大模型实验','可用模型服务及允许发送的图纸范围和实际调用日志'],
 ['人工对照','净翻模时间 复核时间 建对和出错构件数及人工单价假设'],
 ['独立真值','由组员从原图独立准备的构件与尺寸参考'],
 ['失败案例','至少十个正式实验中实际出现的错误截图和归因'],
 ['汇报材料','用正式数据更新本草稿及PPT 填写个人贡献 每人提交压缩包']],[1.4,5.1])
p('人工记录可使用human_records目录下的模板及真实计时工具。模型费用依据实际token记录和明确披露的单价估算；没有账单时不会标为实际收费。')
h('证据位置')
p('runs/main保存输入副本、预测、IFC、校验和评测。runs/comparison保存对照组输出。failure_catalog保存12个受控合成问题场景。source保存源码、配置、Prompt、样例生成器和测试。')
p('本稿应随正式数据和已完成实验更新。当前开发审阅包不代表课程全部验收项已经完成。')
# Remove inherited decorative title borders and set all language font slots explicitly.
for style in doc.styles:
 for border in list(style.element.iter(qn('w:pBdr'))):border.getparent().remove(border)
for para in doc.paragraphs:
 for run in para.runs:
  run.font.name='Arial Unicode MS'
  rfonts=run._element.get_or_add_rPr().get_or_add_rFonts()
  for attr in ('ascii','hAnsi','eastAsia','cs'):rfonts.set(qn('w:'+attr),'Arial Unicode MS')
doc.save(out/'course_report_draft.docx')
print(out/'course_report_draft.docx')

import fs from 'node:fs/promises';
import path from 'node:path';
import {Presentation,PresentationFile} from '@oai/artifact-tool';
import {finalizePresentation} from '/Users/kevinnzou/.codex/plugins/cache/openai-primary-runtime/presentations/26.1007.11041/skills/presentations/container_tools/artifact_tool_utils.mjs';

const output=path.resolve(process.argv[2]);
const build=path.resolve(process.argv[3]);
const data=JSON.parse(await fs.readFile(path.join(output,'report_data.json'),'utf8'));
const deck=Presentation.create({slideSize:{width:1280,height:720}});
const FONT='PingFang SC';
deck.theme.defaultFont=FONT;
const ink='#243746',muted='#536b78',accent='#346f90';
const skill='/Users/kevinnzou/.codex/plugins/cache/openai-primary-runtime/presentations/26.1007.11041/skills/presentations';
const runtimePython='/Users/kevinnzou/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3';
function text(slide,value,left,top,width,height,size=28,bold=false,color=ink){
 const s=slide.shapes.add({geometry:'textbox',position:{left,top,width,height},fill:'none',line:{fill:'none',width:0}});
 s.text=String(value);s.text.style={typeface:FONT,fontSize:size,bold,color};return s;
}
function slide(title,notes){
 const s=deck.slides.add();s.background.fill='#ffffff';
 text(s,title,64,44,1152,76,44,true);
 text(s,`${data.run_id}   开发样例`,64,670,1020,28,16,false,muted);
 text(s,String(deck.slides.items.length),1165,670,50,28,16,false,muted);
 s.speakerNotes.text=notes;return s;
}
function table(s,values,top=165,widths){
 const tb=s.tables.add({rows:values.length,columns:values[0].length,left:64,top,width:1152,height:values.length*62,
                       columnWidths:widths,values:values.map(row=>row.map(String))});
 const range=tb.cells.block({row:0,column:0,rowCount:values.length,columnCount:values[0].length});
 range.assign({textStyle:{typeface:FONT,fontSize:24,color:ink},margins:{left:12,right:12,top:10,bottom:10},anchor:'center'});
 tb.borders.assign({fill:'#d6e0e5',width:1,style:'solid'});
 tb.cells.block({row:0,column:0,rowCount:1,columnCount:values[0].length}).assign({fill:'#dce7ee',textStyle:{typeface:FONT,fontSize:24,bold:true,color:ink}});
 return tb;
}
async function image(s,file,left,top,width,height){return s.images.add({blob:new Uint8Array(await fs.readFile(file)),contentType:'image/png',alt:'实际运行图纸或问题截图',fit:'contain',position:{left,top,width,height}});}

let s=slide('CAD识别与IFC翻模','开场1分钟。说明选题一、课程原型范围和数据性质。所有数值来自实际运行；当前使用合成开发图，正式工程实验尚未完成。来源：report_data.json、课程原始任务书第2页。');
text(s,'课程原型进展',64,200,1100,80,58,true,accent);
text(s,'多图案例导入、尺寸证据、自动建模与可复算评测',64,310,1100,100,32);
text(s,'合成开发验证\n真实工程案例与模型实验待补',64,470,1100,110,28,false,muted);

s=slide('作业要求与当前范围','讲解2分钟。六类常规构件已在原型中贯通。原型结果、正式工程评测、人工对照要分别说明。来源：课程任务书第2页和第5页，submission_checklist.csv。');
table(s,[['作业要求','当前实现'],['不少于五类构件','墙、柱、梁、板、门、窗'],['整批自动处理','多张图纸按案例清单导入'],['尺寸位置有依据','CAD几何、表格单元格、PDF标定'],['IFC与校验','实际几何、洞口、IDS与schema'],['正式实验与人工对照','待补真实图纸、模型配置和人工记录']],150,[390,762]);

s=slide('多张图纸与标定输入','讲解2分钟。左图为解析得到的实际平面。中文尺寸表单独保存，图元ID带图纸前缀以避免句柄冲突。PDF采用两点距离标定，缺少证据时不假定比例。来源：runs/main/cases及其entities.json、case.yaml。');
const first=data.cases[0];await image(s,path.join(output,'runs/main/cases',first.case_id,'plan.png'),64,155,730,460);
text(s,'LINE围合轮廓\n独立中文尺寸表\n经标定的矢量PDF\n多几何图需核验对齐',835,190,380,340,30,false);
text(s,'当前仍为合成施工图示意样例',835,555,360,75,24,false,muted);

s=slide('尺寸来源与模型边界','讲解2分钟。选一面墙核对其长度、高度和标高。尺寸来自几何或明确的表格数值。模型只判断语义，额外几何字段会被拒绝。来源：第一个案例predictions.json与entities.json。');
const predictions=JSON.parse(await fs.readFile(path.join(output,'runs/main/cases',first.case_id,'predictions.json'),'utf8'));
const wall=predictions.find(c=>c.category==='wall');
const evidence=wall.dimension_evidence.filter(e=>['length_mm','width_mm','height_mm','z_mm'].includes(e.field));
table(s,[['字段','毫米值','来源'],...evidence.map(e=>[e.field,Number(e.value).toFixed(0),`${e.source_type}  ${e.source_file}`])],155,[300,220,632]);
text(s,`构件 ${wall.label}。每个数值保留源图元或表格单元格ID，可回到原始输入核对`,64,530,1120,90,26);

s=slide('IFC输出与独立校验','讲解2分钟并进行三维展示。IFC内部单位为米，源图几何统一到毫米。门窗开洞通过实际布尔几何验证。来源：各案例model.ifc、meshes.json和validation.json。');
table(s,[['开发案例','候选','IFC','未解决'],...data.cases.map((c,i)=>[`案例 ${i+1}`,c.predicted_count,c.ifc_count,c.unresolved_count])],170,[552,200,200,200]);
const total=data.cases.reduce((n,c)=>n+c.ifc_count,0);
text(s,`${total}个构件保存尺寸依据，IDS与几何生成结果可逐项复查`,64,485,1120,70,30,true,accent);
text(s,'IDS检查信息要求。工程正确性仍需原图和独立参考核验',64,575,1120,55,25,false,muted);

s=slide('同口径算法对照','讲解2分钟。仅图层方案不使用表中类别信息，但数值仍来自源标注。规则方案加入表格语义和一致性核验。大模型未运行，不给出其指标或费用结论。来源：runs/comparison/comparison.csv。');
table(s,[['方案','总体F1','IFC构件','状态'],...data.comparisons.map(r=>[
 r.mode==='layer_baseline'?'仅图层分类':r.mode==='rules'?'图层与表格语义':'大模型辅助',
 r.f1?Number(r.f1).toFixed(3):'未运行',r.geometry_resolved||'未运行',r.mode==='fusion'?'缺少配置':'已执行'])],170,[382,220,220,330]);
text(s,'合成样例的高分说明管线在当前输入范围内一致',64,490,1130,65,30,true);
text(s,'不能据此推断真实工程图上的识别准确率',64,565,1130,65,28,false,muted);

s=slide('压力测试的实际问题','讲解3分钟。12个受控合成场景均实际出现问题，截图来自解析输入与评测。左侧展示高度缺失，右侧展示墙体归属冲突。它们是鲁棒性测试，不是正常工程图识别错误率。来源：failure_catalog/catalog.json与各场景原始输入。');
const scenarios=data.stress.scenarios;
for(let i=0;i<Math.min(2,scenarios.length);i++){
 const r=scenarios[i===0?0:2];
 await image(s,path.join(output,'failure_catalog',r.screenshot_path),64+i*584,150,550,350);
 text(s,r.source_input_change,64+i*584,525,545,70,27,true);
 text(s,r.observed_failure_type,64+i*584,605,545,42,23,false,muted);
}

s=slide('正式实验与现场演示准备','讲解1分钟，随后用约5分钟完成上传案例包、运行、三维查看、尺寸核对和评测。正式汇报需要补充真实图纸、模型调用、人工工时和成员贡献。来源：submission_checklist.csv、docs/demo-script.md。');
text(s,'真实工程图与独立真值标注',64,170,1130,65,34,true);
text(s,'实际大模型调用与人工翻模工时成本',64,265,1130,65,34,true);
text(s,'正式失败分析与三位成员贡献记录',64,360,1130,65,34,true);
text(s,'现场操作：上传案例包，运行处理，查看IFC，核对尺寸，复算评测',64,495,1120,110,29,false,accent);

await fs.mkdir(build,{recursive:true});
for(let i=0;i<deck.slides.items.length;i++){
 const blob=await deck.export({slide:deck.slides.items[i],format:'png',scale:1});
 await fs.writeFile(path.join(build,`slide-${String(i+1).padStart(2,'0')}.png`),new Uint8Array(await blob.arrayBuffer()));
}
const candidate=path.join(build,'candidate.pptx');
await (await PresentationFile.exportPptx(deck)).save(candidate);
const finalPath=path.join(output,'course_presentation_draft_v3.pptx');
await finalizePresentation({workspaceDir:path.resolve(output,'../..'),candidatePath:candidate,finalPath,
 pythonExecutable:runtimePython,integrityValidatorPath:path.join(skill,'container_tools/inspect_presentation_package_integrity.py'),
 layoutValidatorPath:path.join(skill,'container_tools/inspect_presentation_layout_geometry.py'),
 layoutArgs:['--expected-slide-size-emu','12192000,6858000','--validate-heading-fit',...[2,4,5,6].flatMap(n=>['--require-native-table-slide',String(n)])],
 requiredNativeTableOwnerSlides:[2,4,5,6],fontPolicy:{basis:"design",families:[FONT]},verifyArtifactToolImport:true,
 receiptPath:path.join(build,'presentation.validation-v3.json')});
console.log(finalPath);

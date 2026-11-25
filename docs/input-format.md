# 图纸输入与课堂模式

网页课堂模式可直接上传 DXF、DWG、PDF；普通 ZIP 内没有清单时，分别处理每份图纸。PDF 缺少标定时采用未核实的印刷比例（无唯一比例时假定 1:100）；扫描页按可见墨迹生成参考模型，不保证建筑类别或实际尺寸。最多读取前 8 页。

以下清单适用于需要尺寸表关联、显式配准或严格评测的案例：一个案例一个目录，包含 `case.yaml` 和引用的图纸。CLI 可传清单或扫描其父目录；网页将该目录压缩为 ZIP 上传。ZIP 限制为 500 个文件、解压后 200MB，禁止越界路径和符号链接。

单份 DWG/DXF 也可直接上传。普通建筑图没有受支持的尺寸表时，可以启用 [基础演示建模](architectural-demo.md)：按源建筑图层轮廓和可调整的高度生成示意 IFC，结果会标注高度假定并保留未建模图元记录。

```yaml
case_id: project_01
storey_id: L1
sheets:
  - file: plan.dxf
    role: plan
  - file: schedule.dxf
    role: schedule
```

`schedule` 只贡献文字。独立尺寸表应包含编号、类别及明确毫米单位的长度、宽度、高度、底标高表头；门窗增加所属墙。示例见 `data/course_dev/course_01_lines`。CAD 有单位时按声明换算；未声明时默认按毫米继续，`unit_assumptions` 记录对应图纸、假定单位及未核实状态。可以在清单的每张图中指定 `units: mm/cm/m`、使用 CLI `--units`，或在网页结果页调整单位重新处理。默认毫米只解决坐标换算，不会补造高度、标高或表格尺寸；PDF 仍按下文的独立比例标定处理。

多张 `plan` 图需要逐张填写 `alignment_verified: true`、文字 `alignment_evidence`，以及已核验的 `transform_mm: {rotation_deg: 0, translation: [0, 0]}`。变换顺序是绕原点旋转，再平移。不要将同一构件在不同视图中的投影直接叠加；当前不做跨视图自动去重。案例清单只代表一个楼层。

## 标定矢量 PDF（优先用于准确尺寸）

```yaml
case_id: project_pdf
storey_id: L1
sheets:
  - file: plan.pdf
    role: plan
    pdf_calibration:
      page: 1
      point1_pt: [40, 480]
      point2_pt: [280, 480]
      distance_mm: 6000
      evidence_text: DIMENSION 6000 mm
  - file: schedule.dxf
    role: schedule
```

点坐标以 PDF 页面 point 为单位、左上角为原点；两点应选原图已知尺寸的对应端点。`evidence_text` 必须存在于原 PDF，并包含毫米距离数值。程序仍需人工核实端点对应关系；有该文字不代表自动验证了端点。导入后局部 X 向右、Y 向上，只处理指定页中的直线、矩形及文字，严格模式不处理扫描图；课堂模式另走墨迹参考流程。6000 和坐标仅为示例，不可套用于其他图纸。

## 来源与参考

图纸各有独立 ID 前缀，所有尺寸保留原图元或表格单元格证据。`reference.json` 是评测输入，不能放进识别流程充当答案。生成器的合成参考只验证开发管线；正式实验需另外准备并复核参考数据。

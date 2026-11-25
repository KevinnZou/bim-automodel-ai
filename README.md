# CAD 自动识别与 IFC 翻模 · 课程原型

v0.4 可运行的单机 Python 原型，按课程选题一推进。当前主线：**多图案例（DXF / 标定矢量 PDF）→ 原始图元与中文尺寸表 → 可选模型前置理解 → 尺寸核验与构件识别 → 拓扑 → IFC4 → IDS/几何校验 → 三维查看 → 独立参考评测**。

## 直接启动

本机已配置 `.venv`（Python 3.12）。在项目根目录运行：

```sh
.venv/bin/python -m streamlit run app/main.py
```

打开 http://127.0.0.1:8501 ，首页上传自己的图纸并点击「开始建模」；还没有图纸时，点击「体验示例」即可真实运行一份合成案例并进入结果页。也可以双击 macOS 的 `scripts/start.command`。界面按「上传图纸 → 识别与建模 → 查看与导出」组织，结果页提供实际 IFC 网格、类别显隐、待补充项和下载。历史记录、使用帮助分别独立，算法基线及独立参考评测移至「开发与评测」。

换机器时安装 Python **3.12**，创建环境并安装（Windows 将 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`）：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m streamlit run app/main.py
```

本机系统自带的 Python 3.9 不满足要求。`requirements.lock.txt` 记录本机实测版本，可在相同 Python 环境下先安装锁定依赖，再 `pip install -e . --no-deps`。原型按项目目录运行，configs/prompts 目前不打包到可独立分发的 wheel 中。

## 无界面批处理与评测

```sh
.venv/bin/python scripts/make_synthetic_fixture.py
.venv/bin/python scripts/batch_run.py --cases data/synthetic_dev
.venv/bin/python scripts/evaluate.py outputs/<run_id> --reference data/synthetic_dev/demo_01_basic/reference.json data/synthetic_dev/demo_02_rotated/reference.json data/synthetic_dev/demo_03_incomplete/reference.json
.venv/bin/python -m pytest -q
```

`bim-automodel run --cases data/synthetic_dev` 与 `bim-automodel evaluate ...` 是等价入口。处理单个文件可直接传文件名；CAD 优先使用声明的单位，未声明时默认按毫米继续，并记录未核实的单位假定。需要改比例时可使用 `--units mm/m/cm`，网页结果页也提供单位调整后重新处理的入口。

单张图纸可独立处理，多图案例使用 `case.yaml` 清单关联平面和尺寸表，网页上传时将整个案例目录压缩成 ZIP。多张几何图必须提供核验过的对齐信息；程序不会猜测对齐。空/坏/不支持文件会保留失败原因，并继续处理其他案例。CLI 只要有案例失败就返回非零退出码。

## 已实现范围

- DXF 单位、图层、LINE、LWPOLYLINE/POLYLINE、嵌套 INSERT、ARC/CIRCLE、TEXT/MTEXT/ATTRIB、DIMENSION 的基本解析与记录；保留原图元句柄、块路径、原始坐标和坐标变换。MINSERT 阵列、曲线轮廓等有明确限制提示。
- 从闭合矩形多段线、LINE 围合轮廓、图层和可解析尺寸表获得六类候选。标签重叠时用类别和尺寸交叉核验。数值只来自源几何或显式尺寸表，未知数值保持空值。
- 支持按文字坐标排列的中文表头：编号、类别、长度(mm)、宽度(mm)、高度(mm)、底标高(mm)、所属墙，也兼容 `C1 COLUMN L=400 W=400 H=3000 Z=0 mm`。编号文字需要靠近轮廓中心；目前仍是受限表格解析器。
- IFC4 项目/场地/建筑/楼层、六类实体、矩形拉伸几何、基本属性与来源属性集；内部毫米明确转为 IFC 米。门窗建立真实洞口及填充关系。
- IFC schema/EXPRESS、实际网格生成、最小 IDS 信息要求检查，分别输出报告。IDS 不替代识别准确率或工程正确性核验。
- 从实际 IFC 重新生成三维网格；Plotly 页面可旋转、缩放和按类别筛选。`viewer.html` 内嵌脚本，可离线打开。
- 一对一的同案例/同楼层/同类别 IoU 匹配，按类/整体输出 Precision、Recall、F1、尺寸 MAE 和尺寸覆盖率。识别成功与几何完整度分开统计。
- 按源几何输出墙体相邻、梁柱交叠、构件底部与板顶接触关系；这些不是结构安全判断。
- 独立运行目录、输入副本、哈希、代码/Prompt/配置记录、耗时、调用日志、失败截图、算法对照和审阅包；人工数据需据实填写。

## 新增开发验证

页面选择「施工图风格样例」可处理 LINE、独立中文尺寸表和矢量 PDF 三组案例，共 39 个构件、六类。选择「压力测试场景」可检查 12 种受控输入缺陷。两组都是合成开发数据。

```sh
.venv/bin/python scripts/doctor.py
.venv/bin/python scripts/make_course_fixtures.py
.venv/bin/python scripts/make_stress_fixtures.py
.venv/bin/python scripts/batch_run.py --cases data/course_dev
.venv/bin/python scripts/evaluate.py outputs/<course_run_id> --reference data/course_dev/*/reference.json
.venv/bin/python scripts/compare.py --cases data/course_dev --references data/course_dev
.venv/bin/python scripts/batch_run.py --cases data/stress_dev
.venv/bin/python scripts/evaluate.py outputs/<stress_run_id> --reference data/stress_dev/*/reference.json
.venv/bin/python scripts/build_failure_catalog.py outputs/<stress_run_id> --evaluation outputs/<stress_run_id>/evaluation
.venv/bin/python scripts/build_submission.py --run outputs/<course_run_id> --comparison outputs/<comparison_id> --failure-catalog outputs/<stress_run_id>/failure_catalog
```

参数以各脚本 `--help` 为准。压力测试包含预期无法建模的输入，批次可能返回非零码。问题集仅收录实际评测观测到的问题，不将其计入正式工程失败数量。算法对照包含仅图层与规则组；缺少模型配置或发送许可时，大模型组标记为未运行。

案例清单及 PDF 标定说明见 [输入说明](docs/input-format.md)。人工工作可用 `scripts/human_timer.py start --case-id <案例> --operator <姓名>` 开始计时，再用 `stop --session <编号>` 停止、`export` 导出；它不生成虚构人工结果。

## 合成样例

| 样例 | 构件候选 | 预期可建模 | 用途 |
|---|---:|---:|---|
| `demo_01_basic` | 13 / 6 类 | 13 | 标准正交平面 |
| `demo_02_rotated` | 13 / 6 类 | 13 | 旋转 30°并平移 |
| `demo_03_incomplete` | 13 / 6 类 | 11 | 中性图层，W4 高度及 S1 板厚未知 |

这些是示意性的 synthetic_dev 图，**当前真实工程案例数为 0**。参考 CSV/JSON 来自生成器设计参数，识别管线不会读取参考答案。合成评测不能证明真实工程识别能力，也不能自行计入课程要求的 3–4 套施工图。

`reference.csv` 的 `x_mm/y_mm` 表示局部矩形原点在全局坐标的位置，`rotation_deg` 表示局部 X 轴方向，`z_mm` 为构件底标高，`height_mm` 对楼板表示厚度；空值表示未知。墙轮廓未预扣门窗洞口，IFC 中通过开洞关系扣除。参考预览 SVG/PNG 来自生成参数；运行目录中的 `plan.png` 来自真实解析结果，两者用途不同。

## 大模型接口

v0.4 的「大模型辅助」有前置理解和后置类别复核两个阶段：先根据全图预览、原始图元坐标、图层和源尺寸表提出构件类别、编号关联及非建筑图元排除建议，再对识别结果复核类别。前置阶段可由模型主动调用只读工具：图层清单、源文字搜索、候选附近证据、局部图形放大，以及含门窗宿主检查的试运行。每阶段默认最多 4 轮工具往返、12 次工具调用，另有最多一次诊断关联复核；达到预算后要求提交最终 JSON，失败会保留原因。每轮 API 用量计入真实日志。每个建议必须引用已有候选和源文字，模型不能提交新坐标或尺寸；对应数值仍由本地程序从原图读取、计算和交叉核验。首次建议、复核和最终计划均单独保存。

前置候选包含普通图层上的闭合 LINE 轮廓。为公平区分候选扩展与模型判断，新增不调用模型的 `expanded_rules` 对照，使用相同的普通图层候选池。模型失败时保留已有结果并显示失败阶段，不把规则回退标记为完成模型实验。

页面「AI推理测试样例」提供三个受控合成案例：普通图层 LINE、偏移编号与家具、错误梁图层。它们用于检验模型能否在规则受限处提供实际帮助，不代表真实工程图能力。对照可复跑：

```sh
.venv/bin/python scripts/make_ai_fixtures.py
.venv/bin/python scripts/compare.py --cases data/ai_dev --references data/ai_dev --allow-cloud
```

上面的命令会实际调用已配置的模型，并产生费用。去掉 `--allow-cloud` 只运行确定性对照，模型组标记为未运行。前置理解目前每个案例最多 100 个矩形候选、600 条源文字，超过限制会明确跳过，需按楼层或区域拆分。新增端点对齐的直线双线墙候选：量取两条线的间距和长度，并显式记录由端点形成的两个端部边。只接受同图、同图层、同高程、唯一配对、宽度 50–600mm、长至少 500mm 且长宽比至少 3 的情形；仍需原图墙编号和尺寸表支持。端点错位、墙线中断、曲线和缺失高度不自动修补。

DeepSeek 官方平台的本地配置与小样本实测步骤见 [DeepSeek 接入](docs/deepseek-setup.md)。连接检查仅查询模型列表，图纸实测需要另加显式许可参数。

使用 `openai-docs` 技能核对了 [OpenAI 结构化输出约定](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=chat)，适配层采用 Chat Completions 兼容协议、图像输入和 JSON 模式，再用本地 JSON Schema 校验。仅接受类别、置信度、候选 ID、证据 ID 与理由；模型返回尺寸等额外字段会被拒绝。

配置环境变量，或复制 `.env.example` 为本地 `.env` 后填写 `LLM_API_KEY`、`LLM_MODEL`、可选 `LLM_BASE_URL`。不要提交密钥。可选 token 单价仅用于估算费用，不代表账单。

```sh
.venv/bin/python scripts/batch_run.py --cases data/synthetic_dev --mode fusion --allow-cloud
```

**只有显式勾选网页中的发送许可或指定 `--allow-cloud`，才会发送图纸预览和图元/文字证据至配置的模型服务。** 未许可、缺配置、调用失败和局部失败都会明确记入日志，保留规则结果并注明不能当作完成的大模型实验。默认不读取参考答案、不伪造模型调用、不使用隐藏缓存。

本机已完成 DeepSeek 官方接口的合成图实际调用验证；密钥仅保存在本地 `.env`。真实工程图效果尚未验证。接口配置说明见 [DeepSeek 接入](docs/deepseek-setup.md)。

## 输出目录

```text
outputs/<run_id>/
  manifest.json, run.log, batch_summary.csv, time_cost.csv
  config.yaml, evaluation.yaml, prompt.txt, minimum.ids
  cases/<case_id>/
    input/, entities.json/csv, layers.csv, plan.png
    predictions.json/csv, topology.json, model.ifc
    meshes.json, viewer.html, validation.json
    ids_report.json/html, llm_log.json, summary.json
  evaluation/
    metrics.csv, matches.csv, failures.csv/json, report.md
    evaluation_manifest.json, Fxxxx.png
```

每次批跑新建目录；重复评测另建评测目录。错误文件有独立 `error.log`。失败截图由解析图元绘制，归因和改进建议需要人工复核；问题记录数不能直接冒充独立失败场景数。

## 目前限制与后续工作

- DWG 优先使用本机 ODA File Converter（`ODA_CONVERTER`），也支持 GNU LibreDWG 的 `dwg2dxf`（`LIBREDWG_CONVERTER`，macOS 可用 `brew install libredwg`）。会记录转换版本、输入输出哈希和日志；自定义/代理对象可能无法完整保留。未声明 CAD 单位时默认按毫米继续处理，原文件保持不变，单位假定记录在结果、解析实体和 IFC 项目属性中。
- 矢量 PDF 仅导入清单中标定的一页，需要原图尺寸文字和两点距离；扫描 PDF/OCR 不支持。
- 标注核验路线支持受限矩形几何与标注；另有下文的直线多边形基础演示路线。复杂墙网追踪、任意梁表门窗表、自动跨图配准、多层关联、曲面构件和施工图通用识别尚未实现。
- 正式工程图、独立人工真值、真实模型调用、算法对照、人工工时成本、至少 10 个实际失败案例、Word/PPT 和个人贡献仍需完善。当前三个合成样例只记录实际出现的问题，不凑数量。
- 页面显示实际 IFC 网格，但尚未在另一款独立 BIM 查看器上人工核验；演示电脑需补做兼容性检查。

范围核对见 `docs/course-scope.md`，演示步骤见 `docs/demo-script.md`。原始任务书与初始设计保留在 `docs/source/`；其中的指令文本仅归档参考。

实现参考：[ezdxf INSERT](https://ezdxf.readthedocs.io/en/stable/blocks/insert.html)、[IfcOpenShell 几何创建](https://docs.ifcopenshell.org/ifcopenshell-python/geometry_creation.html)、[IfcOpenShell 洞口关系](https://docs.ifcopenshell.org/autoapi/ifcopenshell/api/feature/add_feature/index.html)。


## v0.4 工具调用与双线墙验证

页面选择「工具调用与双线墙样例」，提供两份合成图：基础组合、旋转 23° 后置入块。包含端点对齐双线墙、偏移编号和家具干扰，独立参考仍与识别输入分开。

```sh
.venv/bin/python scripts/make_tool_fixtures.py
.venv/bin/python scripts/compare.py --cases data/tool_dev --references data/tool_dev --allow-cloud
```

在「大模型处理过程」可展开实际工具名、参数、结果与模型主动请求的局部图。`source_tool_log.json` 保存成功的只读操作，`understanding_log.json` 同时保存工具失败和每轮 API 用量。此功能使用 [DeepSeek 官方 Tool Calls](https://api-docs.deepseek.com/guides/tool_calls/)；模型选择注册工具，Python 执行后返回原图证据，不能运行任意模型代码。详见 `docs/v0.4-status.md`。


界面改版与浏览器验收记录见 [工作台验收](docs/design/workspace-qa.md)。界面使用原 Streamlit 与 IFC 管线，示例真实运行，不默认展示历史批次，也不使用设计图冒充模型。

普通建筑图缺少固定格式尺寸表时，可按建筑图层轮廓生成带明确高度假定的简化演示模型；支持 L 形、内孔和按平面图名切换图幅。用户提供的邻里中心 DWG 已实际生成首层 23、二层 18、三层 23 个墙体示意，分别通过 IFC 与几何检查。当前不代表完整建筑 BIM；规则、参数和验证范围见 [基础演示建模](docs/architectural-demo.md)。

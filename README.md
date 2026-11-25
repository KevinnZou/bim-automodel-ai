# 图筑 · CAD 自动识别与 IFC 翻模

可运行的课程技术原型。流程：上传 DXF / DWG / 多图 ZIP / 标定矢量 PDF → 本地图元与尺寸解析 → 可选 DeepSeek 源图理解与工具检查 → 构件及宿主关系 → IFC4 → IDS、几何检查 → 三维与 CSV → 独立参考评测。Word/PPT 按用户要求后置。

## 启动

本机已配置 Python 3.12 环境，双击 `scripts/start.command`，或在项目目录运行：

```sh
.venv/bin/python -m streamlit run app/main.py --server.address 127.0.0.1 --server.port 8501
```

打开 http://127.0.0.1:8501 ，上传后选「智能辅助」或「本地快速建模」。智能辅助需要勾选本次发送许可；本地方式不调用模型。也可直接点「体验示例」。结果页可旋转模型、切换范围、核对来源、下载 IFC/CSV/整批结果。历史记录可打开已完成运行。

换机器需 Python 3.12：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python scripts/doctor.py
.venv/bin/python -m streamlit run app/main.py
```

Windows 使用 `.venv\Scripts\python.exe`；`requirements.lock.txt` 保存本机依赖版本。DWG 需要本机 ODA File Converter 或 GNU LibreDWG；macOS 可用 `brew install libredwg`。项目按源码目录运行，配置和 Prompt 一起保留。

## 输入与建模

- **DXF**：单位、图层、嵌套块、直线/多段线、文字/属性、圆弧/圆及尺寸实体保留原句柄、块路径、变换和来源。六类常规构件支持矩形、LINE 围合和受约束双线墙；中文尺寸表与编号关联提供垂直尺寸。
- **普通建筑轮廓**：支持源多边形、L 形和内孔。缺少高度时，可用明确记录的演示参数，不把假定算作尺寸提取成功。
- **DWG**：原文件不改动，转换保存版本、哈希与标准输出/错误日志。检测自定义对象丢失，不能只凭转换退出码声称图纸完整。
- **天正对象**：新增 AC1024/v6 实验适配，读取受支持的直墙轴线/两侧厚度/高度、矩形柱、门窗尺寸和文字。原始 JSON、字段偏移、对象哈希和遗漏清单均归档。未知布局、曲线、嵌套自定义对象及其他类不会猜测恢复。此适配不能替代完整天正对象解释器，工程使用前仍需在原 CAD 核对。
- **多图幅**：按图框及平面图名分图。重复柱网存在唯一且充分的匹配时可自动平移对齐为多层；失败则保留独立图幅。缺少楼层标高时，层间高度为可调整假定，构件自身源高度保留。
- **门窗**：建立实际 IfcOpeningElement、墙宿主与填充关系。薄窗框的洞口贯穿整面源墙。跨两段连续共线墙的门窗，在确认源墙并集仍是同一矩形时合并宿主；不跨缝、不跨转角。类型不明但几何明确的源洞口可保留为无填充的洞口，不猜是门还是窗。
- **单位**：优先图纸声明；没有声明时默认毫米继续，并保留未核实假定。可选 mm/cm/m 重新处理。
- **多图/PDF**：`case.yaml` 关联平面与尺寸表，网页上传整个 ZIP。矢量 PDF 需用原图尺寸文字作两点标定；扫描图、任意曲面、任意跨图配准不在当前范围。格式见 [输入说明](docs/input-format.md)。

提供墙、柱、梁、楼板、门、窗六类 IFC 能力，不会在没有梁板源几何的建筑平面图中凭空生成结构构件。

## DeepSeek

本机真实密钥仅在忽略的 `.env` 中。换机器自行填写：

```dotenv
LLM_API_KEY=你的密钥
LLM_MODEL=deepseek-flash
LLM_BASE_URL=https://api.deepseek.com
```

规范/中性图层案例采用前置编号关联、局部源图工具、诊断修正及类别复核；大型建筑图采用源类/构件族分组，避免家具和图框重复图元撑爆候选限制。模型可以检查源图、给出有证据的分类与排除建议；非建筑源图层的排除需满足本地约束。原图尺寸、坐标和 IFC 几何仍由本地读取/计算，返回数字不能替换几何。

真实请求、模型、工具参数/结果、失败重试、Token、耗时与费用估算保存。Flash 默认价格来自 [官方价格表](https://api-docs.deepseek.com/quick_start/pricing/)（2026-11-25 核对），按缓存命中区分，输出峰谷费用区间和上界；不冒充账单。可用 `LLM_INPUT_USD_PER_MILLION` / `LLM_OUTPUT_USD_PER_MILLION` 明确覆盖估算费率。详见 [接入说明](docs/deepseek-setup.md)。

## 可复跑技术验收

```sh
.venv/bin/python -m pytest -q
.venv/bin/python scripts/technical_acceptance.py --bundle
```

允许实际 DeepSeek 调用，并加入真实图纸：

```sh
.venv/bin/python scripts/technical_acceptance.py --allow-cloud --real-drawing /你的图纸.dwg --bundle
```

一条命令依次运行：3 套六类施工图风格合成案例、5 套 AI/工具测试输入的相同输入四算法对照、12 个受控缺陷场景及实际失败截图集、可选真实 DWG。新建结果目录、`acceptance.json` 和不含密钥的技术包；不生成 Word/PPT。

已实测：3 套合成案例共 39 个构件均生成 IFC 并通过检查；5 套对照中，扩展规则 F1=0.9323，DeepSeek 融合 F1=1.0，65 个构件完成；12 个不同受控输入均观察到实际问题并有截图。以上只证明这些测试输入的软件行为，不能当作真实工程准确率。

用户提供的邻里中心源 DWG 已恢复 1,053 个自定义对象，能建立 3 层建筑及真实门窗洞口。它没有独立人工真值，也缺少结构梁板来源；毫米单位和层间高程仍有假定。具体构件数量、语义排除和检查结果以所选运行 `summary.json` 为准，不能将 3 个楼层计为 3 套工程。

## 评测与人工对照

「开发与评测」提供批跑、独立参考 CSV/JSON 上传、Precision/Recall/F1、尺寸 MAE/覆盖率、逐构件预测与真值对照、低 F1 问题线索和失败截图。参考答案不进入识别管线。演示高度/高程从尺寸成功率与误差计算中排除，覆盖率缺失保留。

同页可由实际操作者开始/停止人工翻模计时，填写独立核对的正确/错误数，下载人工记录及机器/API 成本。未知值保持空白，人力人民币单价为明确假定，API 美元估算另列，不虚构人工数据。也保留 CLI `scripts/human_timer.py`。

尚需人提供的材料：更多真实工程图、独立人工标注、实际人工翻模记录、组员贡献。现有一套真实图与合成测试不能自行满足正式作业的 3–4 套工程要求。Word/PPT 留到这些数据确认后制作。

## 运行产物

每次运行保存输入副本、哈希、源码版本/代码哈希、配置、Prompt、解析图元、预测 JSON/CSV、IFC、实际网格、离线 `viewer.html`、IDS/几何报告、源工具/API 日志、时间成本。评测另存 `metrics.csv`、`component_comparison.csv`、匹配/失败记录与截图。`technical_acceptance.py --bundle` 汇总实际结果和可复跑源码，排除 `.env`、`.venv` 和 Git 内部文件。

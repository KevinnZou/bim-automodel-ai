# 图筑 · CAD to BIM

**基于本地几何解析与可选大模型辅助的 CAD → IFC 建模工具。**

导入 DXF、DWG、PDF 或多图 ZIP，识别建筑构件与基础室内布置，在浏览器中查看三维结果并导出 IFC4。图筑使用 Python 后端和 Streamlit 界面，支持本机运行；不配置 API Key 也能使用本地建模。

[快速开始](#快速开始) · [使用指南](docs/USAGE.md) · [macOS 安装](docs/MACOS.md) · [Windows 安装](docs/WINDOWS.md) · [DeepSeek 配置](docs/deepseek-setup.md) · [技术方案](docs/ARCHITECTURE.md)

## 功能

- **图纸导入**：DXF 直接解析；DWG 经本机转换器读取；PDF 支持矢量提取与扫描页轮廓参考。多图幅可按图框、标题和几何证据拆分，具备配准依据的楼层可组合建模。
- **建筑与室内**：墙、柱、梁、板、门窗及洞口，扩展支持屋顶、楼梯、栏杆、幕墙；识别基础空间、家具和卫生洁具。
- **AI 辅助**：DeepSeek 参与源图理解、图幅与楼层判断、源实体选择、建筑类别和家具类型复核；采用的判断进入模型，坐标与尺寸仍由本地程序计算。
- **三维与导出**：整栋或分层查看、内部剖切、原图对照，导出 IFC、CSV 和离线 HTML 预览。
- **可追溯结果**：保留源对象、单位和高度假定、推导依据、未识别项、IFC 检查报告及实际 API 调用记录。

项目仍处于实验性开发阶段，面向建筑平面图的自动识别与简化建模。不同绘图规范、专有对象和缺失标注会影响结果，详见[能力边界](#样例与能力边界)。

## 环境要求

| 项目 | 要求 |
| --- | --- |
| Python | **推荐 64 位 Python 3.12**；安装脚本固定使用 3.12。包声明为 ≥3.11，其他版本未在本文保证验证通过 |
| 系统 | macOS 或 Windows 10/11；Windows 安装命令已提供，完整原始天正 DWG 工具链尚未实机验收 |
| 浏览器 | 支持 WebGL 的现代浏览器 |
| 网络 | 首次安装依赖需要联网；智能辅助另需访问 DeepSeek API |
| DWG 转换器 | 仅处理原始 DWG 时需要 GNU LibreDWG 或 ODA File Converter |
| API Key | 可选；本地建模与内置 DXF 示例不需要 |

不需要安装 AutoCAD、Revit 或浏览器插件。处理原始 DWG 的转换器是安装在后端电脑上的独立程序。

## 快速开始

以下命令均在项目根目录执行。先安装 Python 3.12 和 Git。

### macOS

```sh
git clone https://github.com/KevinnZou/bim-automodel-ai.git
cd bim-automodel-ai
./scripts/setup.command
./scripts/start.command
```

### Windows（命令提示符 cmd）

```bat
git clone https://github.com/KevinnZou/bim-automodel-ai.git
cd bim-automodel-ai
scripts\setup.bat
scripts\start.bat
```

启动后打开 **http://127.0.0.1:8501**。保持终端运行；按 `Ctrl+C` 停止服务。首次安装只需执行一次 setup，以后直接执行 start。安装失败时使用 [macOS 手动安装](docs/MACOS.md) 或 [Windows 手动安装](docs/WINDOWS.md) 排查。

### 第一次建模

1. 首页点击「体验完整示例」，会实时解析仓库中的带家具 DXF 并生成模型，无需 API Key。
2. 在「三维模型」切换楼层、完整模型或内部剖切；在「原始图纸」对照源图。
3. 点击「下载 IFC 模型」。要处理自己的图纸，回到首页上传文件并点击「开始建模」。

三维操作：**左键拖动旋转，右键或 Ctrl＋左键拖动平移，滚轮缩放**。完整操作、批量导入、输出目录和问题排查见[使用指南](docs/USAGE.md)。

## DeepSeek 配置（可选）

在网页侧栏「DeepSeek 设置」填写自己的官方 API Key。单机运行可点击「保存到本机」，重启后自动载入；点击「清除 Key」删除记忆。随后选择「智能辅助」，勾选「允许将本次图纸发送给 DeepSeek」，再开始建模。

CLI 用户可复制 `.env.example` 为 `.env`，填写：

```dotenv
LLM_API_KEY=your_api_key_here
LLM_MODEL=deepseek-flash
LLM_BASE_URL=https://api.deepseek.com
BIM_ALLOW_SERVER_KEY=1
```

`BIM_ALLOW_SERVER_KEY=1` 允许仅监听本机地址的网页载入已保存的 Key；CLI 读取前三项即可。`.env` 是本机明文配置，已被 Git 忽略，请勿提交或分享。网页保存不会自动发起调用，发送许可仍需逐次确认。

API 不可用时保留可用的本地结果，并记录未完成的 AI 阶段。智能辅助会产生实际 API 费用，耗时与用量取决于图纸和调用情况。连接检查、错误码和配置项见 [DeepSeek 接入说明](docs/deepseek-setup.md)。

## DWG 支持（可选）

DXF、内置示例和仓库中的可移植 DXF 样例不需要转换器。macOS 可通过已安装的 Homebrew 安装 GNU LibreDWG：

```sh
brew install libredwg
dwg2dxf --version
dwgread --version
.venv/bin/python scripts/doctor.py
```

也支持 [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter)。非默认安装路径可在 `.env` 设置 `LIBREDWG_CONVERTER` 或 `ODA_CONVERTER`。天正原生属性恢复额外依赖与 `dwg2dxf` 同目录的 `dwgread`，仅安装 ODA 不保证恢复相同内容。各系统的路径示例见安装指南。

## 命令行

下例使用 macOS 虚拟环境路径；Windows 将 `.venv/bin/python` 替换为 `.venv\Scripts\python.exe`。

```sh
# 与网页相同的容错建模入口：允许记录缺失尺寸假定与轮廓参考回退
.venv/bin/python -m bim_automodel.cli run --classroom --mode expanded_rules "drawing.dxf"

# AI 辅助：先配置本地 .env，明确允许向服务发送图纸证据
.venv/bin/python -m bim_automodel.cli run --classroom --mode fusion --allow-cloud "drawing.dxf"

# 查看参数
.venv/bin/python -m bim_automodel.cli run --help
```

`--classroom` 是容错入口的历史参数名，支持多图幅处理及显式记录的尺寸假定。省略此参数走严格识别入口，用于受控输入和评测，处理策略与网页不同。`--units mm` 可显式指定单位，`--config configs/default.yaml` 指定配置，`--output-root outputs/custom` 指定输出父目录。

命令行输出默认写入 `outputs/<运行编号>/`；网页记录位于 `outputs/workspace/<运行编号>/`。具体产物和目录说明见[使用指南](docs/USAGE.md#结果文件)。

## 处理原理

```text
DXF / DWG / PDF / ZIP
  → 本地解码、图元提取、图幅拆分与楼层配准
  → 可选 AI 源图分析、源对象选择与语义复核
  → 几何与证据约束校验、构件及宿主关系生成
  → IFC4、三维预览、清单与检查报告
```

| 层次 | 主要技术 |
| --- | --- |
| 图纸读取 | ezdxf、PyMuPDF、GNU LibreDWG / ODA；实验性天正对象适配 |
| 几何与配准 | Shapely、NumPy、SciPy 和项目内规则算法 |
| AI 辅助 | DeepSeek API、结构化输出、受约束的只读源图工具 |
| BIM 输出与检查 | IfcOpenShell、IfcTester、IFC4 |
| 界面与预览 | Streamlit、Plotly |

AI 不能直接覆盖源坐标或任意生成建模代码；模型返回的源对象引用、类别及关系必须经过本地校验。完整链路见[技术方案](docs/ARCHITECTURE.md)和[深度识图机制](docs/DEEP_RECOGNITION.md)。

## 样例与能力边界

- [带家具合成 DXF](data/classroom_demo/社区服务中心_含家具.dxf)：首页内置示例，包含房间、家具、卫生间及基础建筑构件，适合首次验证环境。
- [工程样例与对应模型](samples/handoff/README.md)：六个建模范围的 DXF、IFC、原图预览和离线三维；其中三个别墅范围来自同一原图。
- [AI 辅助对照实验](docs/AI_COMPARISON.md)：记录实际采用动作、调用日志和比较范围。

当前限制：

- 天正对象恢复仅覆盖已验证的部分版本和对象布局，无法解释所有专有 CAD 对象。损坏、加密或无可恢复几何的输入可能失败。
- 单位缺失默认按毫米并记录假定；缺失高度、层间高程、部分家具外形及推导梁板等也会明确标注。自动分图和楼层配准依赖有效证据。
- 家具、洁具和空间为基础识别与简化表达，开放线条、匿名符号、复杂曲面、装修细节仍可能遗漏。
- PDF 无可靠标定时尺寸未核实；扫描页可能仅生成墨迹轮廓参考，不能视为完成建筑语义识别。
- IFC schema、IDS 和网格检查验证各自范围内的文件或几何规则，通过检查不等于完整还原。输出数量与模型置信度不能作为工程识别准确率。

## 开发

```sh
# 环境诊断：只报告依赖、转换器和配置状态，不输出 Key
.venv/bin/python scripts/doctor.py

# 运行测试，不需要真实 API Key
.venv/bin/python -m pytest -q
```

日常修改可先运行受影响的测试；大改或推送前运行完整回归。VS Code 打开项目根目录，选择 `.venv` 解释器，F5 使用仓库内调试配置。更新代码后重新执行 `pip install -e '.[dev]'` 同步依赖。`pyproject.toml` 是依赖声明，`requirements.lock.txt` 是开发环境快照，不作为跨系统通用锁文件。

```text
app/                 Streamlit 界面
src/bim_automodel/    解析、识别、AI、IFC 和评测管线
configs/             建模配置与家具符号库
prompts/             AI 提示词
scripts/             安装启动、诊断、样例生成和实验工具
tests/               自动化测试
data/                合成输入与开发数据
samples/             工程样例与配对结果
docs/                使用文档、技术说明与历史验证记录
outputs/             本机运行产物（不进入 Git）
```

欢迎通过 [Issues](https://github.com/KevinnZou/bim-automodel-ai/issues) 提交可复现问题或通过 Pull Request 改进实现。反馈请附操作步骤、错误信息、依赖诊断和经脱敏的最小输入，不附 `.env`。

项目需要运行 Python 后端，GitHub Pages 只能展示静态预览。当前后端没有登录和文件权限隔离，部署方式与范围见[使用指南](docs/USAGE.md#运行与部署)。

许可证尚未指定；第三方库及转换器遵循各自许可证。

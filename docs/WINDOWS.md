# Windows 安装与调试

推荐 Windows 10/11、64 位 Python 3.12 和 Git。以下命令使用**命令提示符 cmd**；不需要激活虚拟环境或修改 PowerShell 执行策略。Windows 完整原始天正 DWG 工具链尚未实机验收，建议先用内置 DXF 验证安装。

## 1. 准备环境

- 安装 [Git for Windows](https://git-scm.com/downloads/win)。
- 安装 [Python 3.12](https://www.python.org/downloads/release/python-31210/) 的 Windows installer (64-bit)，勾选 Add python.exe to PATH 和 Python Launcher。
- 重新打开 cmd，执行 `git --version` 和 `py -3.12 --version` 检查安装。

## 2. 克隆并启动

```bat
git clone https://github.com/KevinnZou/bim-automodel-ai.git
cd bim-automodel-ai
scripts\setup.bat
scripts\start.bat
```

打开 http://127.0.0.1:8501 。之后可直接双击 `scripts\start.bat`。保持终端运行，按 `Ctrl+C` 停止服务。

也可在 GitHub 仓库选择 Code → Download ZIP，解压后在项目根目录运行 setup；后续更新建议使用 Git。

## 3. 手动安装

自动安装失败时逐条执行，保留发生错误那一步的输出：

```bat
set PYTHONUTF8=1
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe scripts\doctor.py
.venv\Scripts\python.exe -m streamlit run app\main.py --server.address 127.0.0.1 --server.port 8501
```

`.venv` 由每台电脑自行创建，不从其他系统复制。`doctor.py` 中转换器或 API 未配置不影响本地 DXF 示例。

## 4. 验证建模与配置

首页点击「体验完整示例」，等待生成三维并下载 IFC。然后再上传自己的图纸。完整操作见[使用指南](USAGE.md)，工程样例见 [samples/handoff](../samples/handoff/README.md)。

智能辅助可在侧栏「DeepSeek 设置」填写并保存自己的 Key；CLI 配置见 [DeepSeek 指南](deepseek-setup.md)。不配置也可本地建模。

处理新的原始 DWG 时，需安装 GNU LibreDWG 或 [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter)。项目 `.env` 可指定可执行文件路径，例如：

```dotenv
# 下列仅为路径格式示例，请替换为实际安装路径
LIBREDWG_CONVERTER=C:/Tools/LibreDWG/dwg2dxf.exe
# 如使用 ODA，改为设置 ODA_CONVERTER=<实际 ODAFileConverter.exe 路径>
```

设置后重启服务，再运行 `scripts\doctor.py` 检查。天正源属性恢复还依赖与 `dwg2dxf.exe` 同目录的 `dwgread.exe`；只安装 ODA 不保证恢复相同内容。仓库中的可移植 DXF 样例无需转换器。

## 5. 开发与更新

VS Code 打开项目根目录，安装 Python 和 Python Debugger 扩展，选择 `.venv\Scripts\python.exe`。按 F5 选择「调试图筑平台」，在 `app` 或 `src\bim_automodel` 设置断点。调试前停止旧服务。

```bat
git pull
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest tests\test_portable_cad.py -q
```

依赖以 `pyproject.toml` 为准；`requirements.lock.txt` 是开发机环境快照，不是 Windows 的通用锁文件。更换 Python 版本时，停止服务，只删除并重新创建 `.venv`。

## 常见问题

| 情况 | 处理 |
| --- | --- |
| 找不到 `py` 或 Python 版本不对 | 用 `py -0p` 检查安装；修复 Python 3.12 和 Launcher 后重建环境 |
| 缺少模块或 DLL 加载失败 | 确认使用 64 位 Python 3.12 和项目虚拟环境，保留具体错误再重新安装依赖 |
| 8501 端口被占用 | 关闭旧服务，或在手动启动命令中改用 `--server.port 8502` |
| 克隆或下载依赖失败 | 检查 GitHub / Python 包源的网络连接，保留报错信息 |
| 预览中文为方框 | 检查本机中文字体；这与 IFC 的几何导出是不同问题 |

更多识别、单位和 API 问题见[使用指南](USAGE.md#常见问题)。

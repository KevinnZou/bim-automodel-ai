# macOS 安装与调试

推荐 64 位 Python 3.12。以下命令在终端执行，安装项目依赖需要联网。无需从其他电脑复制 `.venv`。

## 1. 准备环境

- 安装 [Python 3.12](https://www.python.org/downloads/release/python-31210/) 的 macOS universal2 安装包，或在已有 Homebrew 的电脑执行 `brew install python@3.12`。
- 执行 `git --version`；若系统提示安装 Apple 命令行工具，按提示完成安装。
- 执行 `python3.12 --version`，确认输出为 3.12.x。

## 2. 克隆并启动

```sh
git clone https://github.com/KevinnZou/bim-automodel-ai.git
cd bim-automodel-ai
./scripts/setup.command
./scripts/start.command
```

打开 http://127.0.0.1:8501 。之后可直接双击 `scripts/start.command` 启动。终端必须保持运行，按 `Ctrl+C` 停止服务。

若脚本没有执行权限：

```sh
chmod +x scripts/setup.command scripts/start.command
```

也可在 GitHub 仓库选择 Code → Download ZIP，解压后在项目根目录执行 setup；后续更新代码建议使用 Git。

## 3. 手动安装

自动安装出错时，可逐步执行以定位失败位置：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python scripts/doctor.py
.venv/bin/python -m streamlit run app/main.py --server.address 127.0.0.1 --server.port 8501
```

Homebrew 的 Python 若不在 PATH，可用 `$(brew --prefix python@3.12)/bin/python3.12` 替代第一条中的 `python3.12`。安装后始终使用项目 `.venv/bin/python`；无需激活环境。

`doctor.py` 中 `dwg_conversion.available=false` 只表示缺少 DWG 转换器，`llm_key_configured=false` 只表示未配 API；这两项都不影响内置 DXF 示例。

## 4. 验证建模与配置

先在首页点击「体验完整示例」，查看三维并下载 IFC，具体操作见[使用指南](USAGE.md)。工程样例位于 [samples/handoff](../samples/handoff/README.md)。

智能辅助为可选项。侧栏「DeepSeek 设置」可填写并保存本人的 Key，完整配置见 [DeepSeek 指南](deepseek-setup.md)。

处理新的原始 DWG 时，安装 GNU LibreDWG：

```sh
brew install libredwg
dwg2dxf --version
dwgread --version
.venv/bin/python scripts/doctor.py
```

也支持 [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter)。自定义路径可写入项目 `.env`，例如 Apple Silicon 的常见 Homebrew 路径：

```dotenv
LIBREDWG_CONVERTER=/opt/homebrew/bin/dwg2dxf
# 或者设置 ODA_CONVERTER 为 ODA 可执行文件完整路径
```

以实际安装路径为准，Intel 的 Homebrew 常见路径为 `/usr/local/bin/dwg2dxf`。天正属性恢复需要与 `dwg2dxf` 同目录的 `dwgread`；仅安装 ODA 不保证恢复相同内容。标准 DXF 和可移植样例 DXF 无需转换器。

## 5. 开发与更新

VS Code 打开项目根目录，安装 Python 和 Python Debugger 扩展，选择 `.venv/bin/python`。按 F5 选择「调试图筑平台」，在 `app/` 或 `src/` 设置断点。调试前先停止占用 8501 的旧服务。

```sh
git pull
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest tests/test_portable_cad.py -q
```

开发环境依赖以 `pyproject.toml` 为准；`requirements.lock.txt` 是开发机快照。更换 Python 版本时停止服务，只删除并重建本机 `.venv`。

## 常见问题

| 情况 | 处理 |
| --- | --- |
| 找不到 python3.12 | 检查 Python 安装和 PATH，重新打开终端 |
| SSL 证书错误 | python.org 安装版可运行对应 Python 文件夹中的 Install Certificates.command，再检查网络 |
| `ModuleNotFoundError` | 使用 `.venv/bin/python` 并重新执行 editable 安装 |
| 8501 端口被占用 | 停止旧服务，或手动启动时改为 `--server.port 8502`，访问相应地址 |
| DWG 不可读取 | 运行 doctor 检查转换器；保留转换日志，必要时从 CAD 导出标准 DXF |

更多识别、单位和 API 问题见[使用指南](USAGE.md#常见问题)。

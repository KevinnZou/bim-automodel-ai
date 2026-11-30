# macOS 安装、运行与调试

推荐 Python 3.12，支持 Apple Silicon / Intel。仓库已公开，可以直接 clone，无需邀请。安装依赖需要联网；六套交接案例不需要 API、CAD 软件或额外 DWG 转换器。

## 1. 获取与安装

安装 [Python 3.12 的 macOS universal2 installer](https://www.python.org/downloads/release/python-31210/)，也可用已安装的 Homebrew 执行 `brew install python@3.12`。终端运行 `git --version`；若提示安装 Apple 命令行工具，先按提示安装。然后：

```sh
git clone https://github.com/KevinnZou/bim-automodel-ai.git
cd bim-automodel-ai
./scripts/setup.command
./scripts/start.command
```

公开仓库可直接克隆；网络无法访问 GitHub 时，可先解压完整交接 ZIP，按相同步骤安装。安装后也可以双击 `scripts/start.command`。浏览器打开 http://127.0.0.1:8501 。终端按 Ctrl+C 停止服务。

手动安装步骤（所有命令在项目根目录执行）：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python scripts/doctor.py
.venv/bin/python -m streamlit run app/main.py --server.address 127.0.0.1 --server.port 8501
```

若 Homebrew 的 python3.12 不在 PATH，使用 `$(brew --prefix python@3.12)/bin/python3.12` 创建环境。不要从他人电脑复制 `.venv`。`requirements.lock.txt` 是开发机依赖记录，安装以 `pyproject.toml` 为准。

## 2. 六套案例演示

`samples/handoff/README.md` 是总索引。六个编号目录各放 DXF、对应 IFC、源图预览 `plan.png`、离线模型 `viewer.html`、数量与检查记录 `verification.json`。先上传 `06_客房别墅B` 的 DXF 测试安装，再试邻里中心或幼儿园；默认本地建模 → 等待 → 查看三维 → 下载 IFC。三组别墅各两层。原始 DWG 在 originals 中单独保留，不要与六个 DXF 同时批量导入。

离线看结果直接双击 `viewer.html`；它是展示文件，不能导入新图。CLI 可重新生成一个或全部案例：

```sh
.venv/bin/python scripts/reproduce_handoff.py --case 06_客房别墅B
.venv/bin/python scripts/reproduce_handoff.py
```

输出保存在 `outputs/handoff/日期_编号/`，不会覆盖交接模型。复杂案例可能等待数分钟。模型数量不是识别准确率，缺失高度和推导梁板、屋顶、家具外观仍有明确假定。

## 3. DeepSeek 和 DWG（可选）

网页左侧填写自己的 DeepSeek Key，选择智能辅助并勾选本次图纸云发送许可。不填 Key 仍可本地建模。Key 不要进入 Git 或交接包。CLI 可复制 `.env.example` 为 `.env`，本机填写后明确使用 `--mode fusion --allow-cloud`。单机可点「保存到本机」，下次打开网页或重启服务自动载入；「清除 Key」会删除本机记忆。Key 保存在本机明文 `.env`，已排除 Git 和交接包，不要手动分享。绑定 0.0.0.0 的共享服务不启用本机记忆。

六个 DXF 无需此步骤。处理新的原始 DWG，可安装本机实测的 GNU LibreDWG：

```sh
brew install libredwg
dwg2dxf --version
dwgread --version
.venv/bin/python scripts/doctor.py
```

也支持 [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter)。天正原生属性恢复依赖 `dwgread`，仅 ODA 不保证相同效果。可用 `.env` 的 `LIBREDWG_CONVERTER` / `ODA_CONVERTER` 指定完整路径。交接 DXF 是已解析源图元属性的快照，不是原生天正对象的无损另存；修改可见线条/文字后改用当前 DXF 重新解析，见交接说明。

## 4. 调试与故障处理

VS Code 打开项目根目录，安装 Python 扩展并选择 `.venv/bin/python` 解释器。F5 可选择附带的“调试图筑平台”或“调试六案例中的小别墅”，在 app / src 中打断点。

- 无执行权限：`chmod +x scripts/setup.command scripts/start.command`，也可直接执行手动启动命令。
- 安装 SSL 错误：python.org 安装版运行对应 Python 文件夹内的 Install Certificates.command；保留实际错误再检查网络。
- 端口占用：关闭旧服务，或启动时将端口设为 8502，并访问 http://127.0.0.1:8502 。
- 找不到模块：使用 `.venv/bin/python`，重跑 editable 安装；安装依赖不要用系统 pip。
- 换 Python 版本：停止服务后删除本机 `.venv` 并重新 setup，不删除源码或样本。
- 反馈问题：附文件名、步骤、终端错误、运行目录的 manifest 和 fallback_log；不要发送 `.env`。

小修改只跑相关测试，例如 `.venv/bin/python -m pytest tests/test_portable_cad.py -q`；大改或远程提交前 `.venv/bin/python -m pytest -q`。更新代码：`git pull` 后重新 `pip install -e '.[dev]'`。本机已有 8501 服务时调试请先停旧服务。

本项目是本机 Python 后端，GitHub 负责保存代码和样本；GitHub Pages 不能执行建模后端。IFC/schema/网格检查通过不等于人工确认完整还原，独立人工真值与正式评测记录仍待补充；Word/PPT 暂不制作。

## AI 深度识图与对照（可选）

侧栏保存本人的官方 DeepSeek Key，首页选择“智能辅助”并允许发送本次源图。模型参与图幅/楼层判断、源实体组合和家具视觉分类；所有几何由本地程序计算，实际采用动作可在结果页“智能处理记录”下载。未完成阶段如实显示，已完成的模型保留。详细采用条件见 [深度识图说明](DEEP_RECOGNITION.md)。

完整交接 ZIP 中的 `大模型对照实验/00_大模型对照.html` 可离线比较两版 IFC 和实际调用记录，无需 Key。若要重新实验，在已激活的 Python 环境中运行 `python scripts/compare_handoff_ai.py`，会产生真实 API 费用。余额或网络恢复后可用 `--retry-incomplete` 仅补跑未完成 AI 版本；程序已改版则指定新的 `--output-root` 重新配对，旧结果不会默认为新版本。模型自评置信度和 IFC 校验不能替代独立准确率评测。

# Windows 安装、运行与调试

推荐 Windows 10/11、64 位 Python 3.12、Git。仓库已公开，组员可以直接 clone，无需邀请。安装依赖需要联网；六套交接案例本地建模不需要 API、AutoCAD、Revit 或 DWG 转换器。

## 1. 获取项目

安装 [Git for Windows](https://git-scm.com/downloads/win) 与 [Python 3.12](https://www.python.org/downloads/release/python-31210/) 的 Windows installer (64-bit)。Python 安装时勾选 Add python.exe to PATH 和 Python Launcher。项目使用 Python 3.12，暂不要用新版 Python 替代。

在命令提示符（cmd）进入准备存放项目的目录，运行：

```bat
git clone https://github.com/KevinnZou/bim-automodel-ai.git
cd bim-automodel-ai
scripts\setup.bat
```

公开仓库可直接克隆；若网络无法访问 GitHub，也可先解压完整交接 ZIP，按相同步骤安装。安装完成后双击 `scripts\start.bat`，或在上述窗口运行它。打开 http://127.0.0.1:8501 。关闭服务请在终端按 Ctrl+C；不要关闭终端后期待网页仍可建模。

若自动安装失败，可逐条运行，错误停在哪一条就保留那一条的输出：

```bat
set PYTHONUTF8=1
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe scripts\doctor.py
.venv\Scripts\python.exe -m streamlit run app\main.py --server.address 127.0.0.1 --server.port 8501
```

这些命令在项目根目录执行，无需激活环境或修改 PowerShell 执行策略。`.venv` 不随仓库分发，每台电脑自己创建。`requirements.lock.txt` 是开发机环境记录，Windows 安装使用上面的 `pyproject.toml` 依赖方案。

## 2. 演示与核对

打开 `samples\handoff\README.md`，六个编号文件夹各有一份 DXF 和对应 IFC。先用 `06_客房别墅B` 验证安装，再试复杂的邻里中心或幼儿园。上传编号目录中的 DXF，使用默认本地建模，开始后等待完成，查看模型并下载 IFC。别墅三组各两层。不要把 originals 中的原 DWG 一起上传，否则会重复建模。

不启动平台也可双击各目录 `viewer.html` 离线看模型；它只展示已生成模型，不能重新建模。`plan.png` 可对照源图，`verification.json` 记录数量及检查结果。CLI 复现：

```bat
.venv\Scripts\python.exe scripts\reproduce_handoff.py --case 06_客房别墅B
.venv\Scripts\python.exe scripts\reproduce_handoff.py
```

第二条处理全部六套，复杂案例可能等待数分钟。新结果在 `outputs\handoff\日期_编号\cases`，不会覆盖交接样本。

## 3. DeepSeek 与原始 DWG（可选）

网页侧栏填写自己的 DeepSeek Key，选择智能辅助并勾选本次发送许可。默认本地路径不产生 API 调用。不要把 Key 写入代码、截图、提交或交接包。CLI 如需云端，复制 `.env.example` 为 `.env`，在本机填 Key，再明确使用 `--mode fusion --allow-cloud`。单机可点「保存到本机」，重启后自动载入；「清除 Key」会删除本机记忆。Key 保存在本机明文 `.env`，已排除 Git 和交接包，不要手动分享。绑定 0.0.0.0 的共享服务不启用本机记忆。

六份交接 DXF 已携带解析后的源图元属性，能直接运行。若处理新的原始 DWG，需另装 GNU LibreDWG（`dwg2dxf`、`dwgread`）或 [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter)，安装后运行 doctor 检查。可在 `.env` 用 `LIBREDWG_CONVERTER` 或 `ODA_CONVERTER` 指定可执行文件完整路径。天正原生属性恢复依赖 `dwgread`；只装 ODA 不能保证得到相同结果。Windows 的原始天正 DWG 工具链尚未实机验收，优先使用本次 DXF。可移植 DXF 的来源和编辑限制见交接目录说明。

## 4. 调试与常见问题

VS Code 打开整个项目目录，安装 Python 扩展，将解释器选择为 `.venv\Scripts\python.exe`。项目附 `.vscode\launch.json`，F5 选择“调试图筑平台”，在 `app` 或 `src\bim_automodel` 中打断点。CLI 可选择“调试六案例中的小别墅”。

- 缺少依赖：确认执行的是 `.venv\Scripts\python.exe`，重新运行 `-m pip install -e ".[dev]"`。
- Python 版本不对：`py -0p` 查看安装位置，安装 3.12 后删除本地 `.venv` 并重新 setup；不要删除源码或样本。
- 8501 被占用：先关闭旧服务，或把启动命令端口改为 `--server.port 8502` 并访问对应地址。
- 克隆失败：核对仓库网址和 GitHub 网络连接；也可以直接使用完整交接 ZIP。
- 图片中文字方框：不影响 IFC；可安装中文字体。源尺寸/层高有假定或家具简化属于识别边界，不等于安装失败。
- 报错反馈：附输入文件名、复现步骤、终端错误、对应 `outputs` 中的 `manifest.json` 和 `fallback_log.json`；发出前检查是否含个人图纸资料，勿发 `.env`。

改代码先跑相关测试：`.venv\Scripts\python.exe -m pytest tests\test_portable_cad.py -q`。大改或远程提交前跑全部：`.venv\Scripts\python.exe -m pytest -q`。拉取更新后再执行安装命令以同步新增依赖。不要提交 `.env`、`.venv`、outputs。

IFC 几何检查通过不等于与原图完全一致；项目还没有独立人工真值准确率。Word/PPT 与正式评测记录留待后续。

## AI 深度识图与对照（可选）

侧栏保存本人的官方 DeepSeek Key，首页选择“智能辅助”并允许发送本次源图。模型参与图幅/楼层判断、源实体组合和家具视觉分类；所有几何由本地程序计算，实际采用动作可在结果页“智能处理记录”下载。未完成阶段如实显示，已完成的模型保留。详细采用条件见 [深度识图说明](DEEP_RECOGNITION.md)。

完整交接 ZIP 中的 `大模型对照实验/00_大模型对照.html` 可离线比较两版 IFC 和实际调用记录，无需 Key。若要重新实验，在已激活的 Python 环境中运行 `python scripts/compare_handoff_ai.py`，会产生真实 API 费用。余额或网络恢复后可用 `--retry-incomplete` 仅补跑未完成 AI 版本；程序已改版则指定新的 `--output-root` 重新配对，旧结果不会默认为新版本。模型自评置信度和 IFC 校验不能替代独立准确率评测。

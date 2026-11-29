# 组员交接版

本次交接以 [六套固定案例](samples/handoff/README.md) 为准；新电脑请先读 [Windows](docs/WINDOWS.md) / [macOS](docs/MACOS.md) 安装和调试指南。GitHub 公开仓库包含六套 DXF、配对 IFC、离线预览和原 DWG。旧的 source-only ZIP 仅供历史参考。

本版适合组内试用和课堂流程演示。先试「体验完整示例」，再上传自己的图纸，下载 IFC 后用 BIM 查看器核对。暂不制作 Word / PPT。

首页示例是 24 × 16 米的社区服务中心，包含 10 个命名空间、58 个建筑构件、85 个家具与洁具，涵盖桌椅、柜体、沙发、床、男女卫生间，以及楼梯、屋顶和栏杆。它是明确标记的合成 CAD 输入，点击后实时解析和导出，不是播放预制模型。

验收顺序：点击「体验完整示例」→ 默认内部剖切查看家具与卫生间 → 切换「完整模型」→ 在「原始图纸」对照输入 → 点击「下载 IFC 模型」。也可先「下载示例图纸」，再手动上传验证。详细来源、参数和检查报告收在结果页底部「识别说明与高级设置」。

## 第一次运行

解压后在 `bim-automodel-ai` 目录打开终端，需要 Python 3.12：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python scripts/doctor.py
.venv/bin/python -m streamlit run app/main.py --server.address 127.0.0.1
```

Windows 创建环境使用 `py -3.12 -m venv .venv`，后续把 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`。安装完成后也可双击 `scripts/start.command`（macOS）或 `scripts/start.bat`（Windows）。依赖安装需要联网。

网页地址为 http://127.0.0.1:8501 。示例、DXF、PDF 可直接试用，不需要 API Key。

## DWG 依赖

DWG 需要在运行后端的电脑安装 GNU LibreDWG 或 ODA File Converter，它们是独立转换程序，不是浏览器插件。无需安装 AutoCAD / Revit / 天正插件。

macOS 已实测 GNU LibreDWG 0.14，可安装：

```sh
brew install libredwg
dwg2dxf --version
dwgread --version
```

天正源对象恢复还需要同一目录下的 `dwgread`。仅安装 ODA 不代表拥有本机实测的天正恢复能力。其他系统需要自行安装对应的可执行程序；可用 `LIBREDWG_CONVERTER` 指定 `dwg2dxf` 完整路径，或用 `ODA_CONVERTER` 指定 ODA 路径。Windows / Linux 的完整 DWG 安装流程尚未在本项目实机验收，先用 DXF 验证界面和导出。

## 每人填写自己的 DeepSeek Key

在左侧「DeepSeek 设置」填写官方 API Key，模型固定为支持看图的 `deepseek-flash`。再选「智能辅助」并勾选「允许将本次图纸发送给 DeepSeek」，开始建模。

未保存的 Key 仅保留在当前网页会话中。单机运行时点击「保存到本机」，Key 写入运行平台电脑的 `.env`，下次打开网页或重启服务会自动载入，不用重复输入；「清除 Key」会清除本次会话和本机记忆。`.env` 已被 Git 和交接打包排除，但它是本机明文配置文件，请勿手动分享。

保存时自动启用 `.env` 中的 `BIM_ALLOW_SERVER_KEY=1`。已有 CLI Key 如需单机自动载入，也可手动启用此项。仅监听 127.0.0.1 / localhost / ::1 时提供本机记忆；绑定 0.0.0.0 的共享服务不自动载入本机 Key，也不能保存或删除本机 Key，仍按网页会话填写。

未填 Key、未勾许可或 API 不可用时保留本地建模路径；这不代表已完成大模型识别。费用由实际使用的 Key 所属账号承担。

## 怎样共享

- **本次交接**：每人 clone 公开仓库或解压本次完整源码 ZIP，按系统指南安装依赖。包含六套真实案例和对应模型，不含作者 `.env` 或虚拟环境。
- **一台电脑提供后端**：在可信局域网的主机安装依赖，运行 `python -m streamlit run app/main.py --server.address 0.0.0.0`。组员访问主机 IP 的 8501 端口，只需浏览器，主机运行期间才能访问。
- **外网网址**：需有能常驻运行 Python / Streamlit 和 DWG 转换器的后端服务器。GitHub 可以保存代码；GitHub Pages 只支持静态站点，不能执行当前转换程序。不要把 API Key 写入前端代码。

当前试用版没有登录或用户文件权限隔离，建模记录由同一后端共享；未保存的 API Key 按会话隔离；本机记忆仅用于单机模式。适合可信小组试用，尚不应直接当作公开多人服务。若要在外网提供给组员，先落实 HTTPS、访问限制和持久化目录，再部署；本包没有替你发布到公网。

## 目前能做到什么

三份真实 DWG 已验证本地导入、IFC 导出和实际网格检查。支持源墙柱、门窗、楼梯、栏杆、屋顶，以及梁板推导、围合空间和源位置家具；未知家具可保留原平面轮廓的简化实体。

测试通过不等于整图完整还原。匿名家具仍有未知类型；普通线图建筑、部分自定义对象、门窗宿主和精细装修仍可能遗漏。未声明单位默认毫米；缺失的层高、构件高度及家具三维外观包含明确假定。尚无独立人工真值，不能给出真实工程准确率百分比。损坏、加密或无可恢复几何的输入仍可能失败。

试用时优先反馈：是否成功下载 IFC、原图中哪些构件漏掉或位置不对、模型是否出现错误比例。保留原文件和对应运行目录便于复现。

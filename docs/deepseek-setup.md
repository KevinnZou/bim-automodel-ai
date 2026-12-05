# DeepSeek 配置与排查

AI 为可选能力。本地快速建模不需要 API Key；智能辅助使用自己的 DeepSeek 官方账号，会产生实际 API 费用。

## 网页配置

1. 启动平台，展开侧栏「DeepSeek 设置」。
2. 填写官方 API Key。单机运行可点击「保存到本机」，下次启动自动载入。
3. 首页选择「智能辅助」，勾选「允许将本次图纸发送给 DeepSeek」。
4. 上传图纸并点击「开始建模」。

当前网页默认使用 `deepseek-flash` 和 `https://api.deepseek.com`。实际账号是否支持配置模型，以接口检查结果为准。保存 Key 不会自动发起分析，每次处理仍需选择并允许发送。

未保存的 Key 保留在网页会话中。点击「保存到本机」会写入项目根目录 `.env` 并启用 `BIM_ALLOW_SERVER_KEY=1`；「清除 Key」删除本机记忆。`.env` 为明文文件，已被 Git 忽略，不应分享。

本机记忆仅在服务监听 `127.0.0.1`、`localhost` 或 `::1` 时提供。绑定 `0.0.0.0` 的共享服务使用会话 Key，不载入、保存或删除本机 Key。

## CLI 配置

先复制模板，不覆盖已有配置：

```sh
# macOS
cp -n .env.example .env
```

```bat
rem Windows cmd
if not exist .env copy .env.example .env
```

在编辑器中打开 `.env`，填写：

```dotenv
LLM_API_KEY=your_api_key_here
LLM_MODEL=deepseek-flash
LLM_BASE_URL=https://api.deepseek.com
BIM_ALLOW_SERVER_KEY=1
```

| 变量 | 用途 |
| --- | --- |
| `LLM_API_KEY` | 本人的 API Key |
| `LLM_MODEL` | 请求模型标识 |
| `LLM_BASE_URL` | API 根地址，程序会追加具体接口路径 |
| `BIM_ALLOW_SERVER_KEY` | `1` 允许本机网页载入保存的 Key；CLI 不需要此开关 |
| `LLM_INPUT_USD_PER_MILLION` | 可选，覆盖每百万输入 Token 的费用估算费率 |
| `LLM_OUTPUT_USD_PER_MILLION` | 可选，覆盖每百万输出 Token 的费用估算费率 |

环境变量优先于 CLI 的 `.env` 载入。修改文件后重启已运行的服务，避免旧进程持有原配置。网页新填 Key 的默认模型与地址由界面固定，网页保存也会写入默认值；CLI 则读取上述配置。

## 检查接口与实际调用

macOS 使用下列 Python 路径，Windows 替换为 `.venv\Scripts\python.exe`：

```sh
# 仅查询模型列表，不发送图纸，不进行生成调用
.venv/bin/python scripts/check_model.py

# 配置完成后，对自己的图纸进行智能辅助建模
.venv/bin/python -m bim_automodel.cli run --classroom --mode fusion --allow-cloud "drawing.dxf"
```

模型列表检查成功只代表当前认证和模型可用，不证明图片输入或识别效果。CLI 需要显式传入 `--allow-cloud` 才允许发送源图证据。

可用 `scripts/check_model.py --sample --allow-cloud` 对仓库中的合成案例进行实际生成检查，会产生调用费用。该脚本的样例检查与网页容错建模入口不同。

## 实际行为与日志

AI 先分析源图，再参与建筑和家具复核；调用带时间与批次限制。API 失败时保留可用本地结果，未完成阶段如实标记。日志中的 `success` 表示相应阶段通过当前结构与证据校验，不代表识别完全正确。

结果中的 `intake_log.json`、`understanding_log.json`、`furniture_log.json` 和 `model_actions.json` 保存实际状态、用量与采用情况。费用由调用日志中的 Token 和估算费率推算，缓存、计费时段或费率差异可能影响实际金额，应以服务方账单为准。处理机制见[技术方案](ARCHITECTURE.md)与[深度识图机制](DEEP_RECOGNITION.md)。

## 常见错误

| 状态 | 排查 |
| --- | --- |
| 401 | 核对 Key、账号和复制是否完整 |
| 402 | 检查账号余额或支付状态，恢复后重新处理需要 AI 的图纸 |
| 403 | 检查账号权限 |
| 404 / 模型不在列表 | 核对接口根地址与账号支持的模型 |
| 429 | 服务限流，稍后重试 |
| 超时 / 网络失败 | 检查网络及服务可达性，查看失败阶段；不要将未完成状态当作 AI 完成 |
| JSON 修复后仍失败 | 保留相应阶段日志与错误，已生成的本地模型可继续查看 |

反馈时不要附真实 Key 或 `.env`。项目不提供 API Key，也不自动承担服务方费用。

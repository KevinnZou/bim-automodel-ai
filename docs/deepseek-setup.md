# DeepSeek 官方接口

在项目根目录的本地 `.env` 文件中填写：

```dotenv
LLM_API_KEY=在本机填写你自己的密钥
LLM_MODEL=deepseek-flash
LLM_BASE_URL=https://api.deepseek.com
```

`.env` 已被 Git 忽略，审阅包也排除真实配置文件。不要将密钥写进源码、截图、报告或测试日志。如果应用已在运行，填写后重新启动服务再测试。

## 先检查账号和模型

```sh
.venv/bin/python scripts/check_model.py
```

此命令只向配置的服务查询模型列表，不发送图纸，也不进行生成调用。认证通过不代表已验证图像识别；认证失败会显示状态码和可读提示，不输出密钥或原始错误响应。

## 一张合成图实测

```sh
.venv/bin/python scripts/check_model.py --sample --allow-cloud
```

这会向模型服务发送 `course_01_lines` 合成案例的解析预览、构件候选和图中文字，产生实际 API 调用费用。输出保存在新运行目录，查看 `llm_status` 及 `cases/course_01_lines/llm_log.json`。只有 `success` 代表模型输出已通过当前结构及证据校验；识别效果还需与独立参考比较。

网页中选择「智能辅助」，勾选发送许可后点击「开始建模」也可调用。先只选一份样例。前置识图开启有预算限制的思考与只读工具调用，后续分类复核使用分批结构化输出；实际阶段配置、请求状态、耗时和 token 用量均有记录。Flash 已按 2026-11-25 核对的官方价格表提供缓存区分的峰谷估算区间与上界；这不是实际账单。

v0.3 模型先从图像、图元和源尺寸表提出编号关联、类别及排除建议；本地检查发现未解决的关联时最多再复核一次，之后进行类别复核。所有调用记录阶段和 token，首次计划与最终计划均保存。关联复核只在本地可完整建模的构件数不减少时采用；这项门槛不能保证分类正确，仍需要独立参考评测。坐标、长度、高度和 IFC 几何继续由本地程序从源图依据计算。

官方接口依据：

- [图像输入](https://api-docs.deepseek.com/guides/vision/)
- [JSON 输出](https://api-docs.deepseek.com/guides/json_mode/)
- [思考模式参数](https://api-docs.deepseek.com/guides/thinking_mode/)

大型建筑源对象采用构件族分组理解，可调用原图工具并按证据排除家具等非建筑对象。数值仍从本地源几何读取；原始自定义对象 JSON 和遗漏清单一并保留。

## 深度识图

当前默认智能辅助已启用 `llm.deep_recognition`，会将 AI 的源图判断接入实际模型。详见 [处理链路与采用规则](DEEP_RECOGNITION.md)。保存 Key 不会自行开始调用；网页仍需选择智能辅助并勾选发送许可。API 中断保留可用模型与已完成判断，日志如实标记未完成阶段。

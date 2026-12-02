"""Describe actual accepted model responses, rather than the selected UI mode."""


def ai_state(manifest, log):
    if manifest.get('mode') != 'fusion' or not manifest.get('allow_cloud'):
        return 'local'
    calls = log.get('calls', [])
    if not calls:
        return 'not_run'
    if not any(c.get('status') == 'success' for c in calls):
        return 'failed'
    if log.get('status') in ('failed', 'failed_or_partial') or any(
        value in ('failed', 'failed_or_partial') for value in log.get('stages', {}).values()
    ):
        return 'partial'
    return 'success'


AI_NOTICES = {
    'not_run': '本次未实际调用大模型，已使用本地建模结果。请检查 DeepSeek 配置与图纸发送选项。',
    'failed': '本次 AI 请求未取得有效识别结果，已保留本地模型，仍可查看和下载 IFC。',
    'partial': '部分 AI 处理未完成，已保留有效的 AI 判断和本地模型，仍可查看和下载 IFC。',
}

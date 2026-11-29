"""Check credentials without generation; optionally run one synthetic vision case."""
import argparse,json,os
from pathlib import Path
from urllib.parse import urlsplit
import requests
from dotenv import load_dotenv
from bim_automodel.pipeline import ROOT,run_batch

def main():
    p=argparse.ArgumentParser(description='Check model access. Default only lists models; --sample --allow-cloud runs one synthetic drawing and may incur API fees.')
    p.add_argument('--sample',action='store_true')
    p.add_argument('--allow-cloud',action='store_true')
    a=p.parse_args()
    load_dotenv(ROOT/'.env',override=False)
    key=os.getenv('LLM_API_KEY'); model=os.getenv('LLM_MODEL')
    base=os.getenv('LLM_BASE_URL','https://api.deepseek.com').rstrip('/')
    if not key or not model:
        print('未配置：请在项目 .env 中填写 LLM_API_KEY 和 LLM_MODEL。未发送网络请求。');return 2
    if urlsplit(base).scheme!='https' or urlsplit(base).username or urlsplit(base).password:
        print('接口地址需要 HTTPS，且不能在 URL 中包含凭据。');return 2
    try:
        response=requests.get(base+'/models',headers={'Authorization':'Bearer '+key},timeout=(10,20))
    except requests.RequestException as exc:
        print('连接失败：'+type(exc).__name__);return 1
    if not response.ok:
        hints={401:'密钥认证未通过',402:'账户余额或付费状态需要检查',403:'账户权限不足',404:'模型列表接口不存在',429:'请求限流'}
        print(f'HTTP {response.status_code}：{hints.get(response.status_code,"服务返回错误")}。未进行图纸生成调用。');return 1
    try:models=[m['id'] for m in response.json().get('data',[])]
    except (ValueError,TypeError,KeyError):
        print('服务返回了无法解析的模型列表。');return 1
    if model not in models:
        print('认证通过，但配置的模型不在可用列表：'+model)
        print('可用模型：'+', '.join(models));return 1
    print('认证通过，模型可用：'+model+'。尚未验证图片输入或识别效果。')
    if not a.sample:return 0
    if not a.allow_cloud:
        print('样例实测需要 --allow-cloud；未发送图纸。');return 2
    run=run_batch([ROOT/'data/course_dev/course_01_lines/case.yaml'],mode='fusion',allow_cloud=True)
    manifest=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
    case=manifest['cases'][0]
    print('实际样例运行结果：'+str(run))
    print(json.dumps({k:case.get(k) for k in ('case_id','status','ifc_count','llm_status')},ensure_ascii=False))
    return 0 if case['llm_status']=='success' and case['status']=='completed' else 1

if __name__=='__main__':raise SystemExit(main())

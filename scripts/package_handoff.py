"""Create a clean offline handoff from committed Git content, never host secrets."""
import argparse,html,json,shutil,subprocess,zipfile
from pathlib import Path
from bim_automodel.pipeline import ROOT


def index(root):
    manifest=json.loads((root/'samples/handoff/manifest.json').read_text(encoding='utf-8'))
    rows=[]
    for c in manifest['cases']:
        cid=c['case_id'];v=c['verification'];f=v['furniture_summary']['exported_count'];s=v['interior_summary']['exported_count']
        prefix='samples/handoff/'+cid+'/'
        rows.append(f'<tr><td>{html.escape(c["label"])}</td><td>{v["ifc_count"]} / {f} / {s}</td><td><a href="{prefix}viewer.html">离线三维</a> · <a href="{prefix}plan.png">原图预览</a> · <a href="{prefix}{cid}.dxf">DXF</a> · <a href="{prefix}model.ifc">IFC</a></td></tr>')
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>图筑 · 六案例交接</title><style>body{font-family:system-ui,"Microsoft YaHei",sans-serif;max-width:1050px;margin:40px auto;padding:0 24px;color:#243746;line-height:1.8}h1{font-size:28px}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:14px;border-bottom:1px solid #dbe2e7}a{color:#007c7c}.notice{padding:15px;background:#eff6f6}</style><h1>图筑 · 六案例交接</h1><p class="notice">先把 ZIP 完整解压，再打开本页。看既有模型不需要安装软件或 API；重新上传建模需按系统指南安装本机 Python 后端。</p><table><tr><th>案例</th><th>建筑/洞口 · 家具/洁具 · 空间</th><th>打开文件</th></tr>'''+''.join(rows)+'''</table><h2>本机运行</h2><p>Windows：安装 Git 和 Python 3.12 后，在项目根目录运行 scripts/setup.bat，完成后运行 scripts/start.bat。<br>macOS：安装 Python 3.12 后运行 scripts/setup.command，再运行 scripts/start.command。<br>平台地址：http://127.0.0.1:8501 。详细步骤、调试和故障处理见 docs/WINDOWS.md、docs/MACOS.md。</p><p>源码仓库：<a href="https://github.com/KevinnZou/bim-automodel-ai">KevinnZou/bim-automodel-ai</a>（公开，可直接 clone）。六套图纸与模型在 samples/handoff，原始 DWG 在 originals 子目录，勿重复导入。三个别墅范围共用同一原图、各两层。</p><h2>核对边界</h2><p>数量是实际 IFC 导出统计，不是准确率。DXF 是解析后的源图元与属性快照，非天正文件的无损另存。修改 DXF 可见图形会转为普通线图解析。部分竖向尺寸、家具类型和推导梁板/屋顶有假定。独立人工真值、正式评测与最终 Word/PPT 仍未完成。本版不包含任何作者 API Key。</p></html>'''
    if (root/'大模型对照实验/00_大模型对照.html').exists():
        page=page.replace('<h2>本机运行</h2>','<h2>大模型辅助对照</h2><p><a href="大模型对照实验/00_大模型对照.html">打开六案例 DeepSeek 对照</a>：每套提供本地版与大模型辅助版 IFC、离线三维、构件表、AI 建模动作及实际调用记录。数量和模型自评置信度不代表准确率；失败复跑记录也保留。</p><h2>本机运行</h2>')
    (root/'00_先看这里.html').write_text(page,encoding='utf-8')


def package(destination,comparison_root=None):
    destination=destination.resolve();destination.mkdir(parents=True,exist_ok=True)
    archive=ROOT/'outputs'/'handoff-source.zip';archive.parent.mkdir(exist_ok=True)
    subprocess.run(['git','archive','--format=zip','--output',str(archive),'HEAD'],cwd=ROOT,check=True)
    with zipfile.ZipFile(archive) as z:
        z.extractall(destination)
        # zipfile does not restore executable bits; macOS launchers need them.
        for entry in z.infolist():
            mode=(entry.external_attr >> 16) & 0o777
            if mode and not entry.is_dir():
                (destination/entry.filename).chmod(mode)
    if comparison_root:
        shutil.copytree(comparison_root,destination/'大模型对照实验',
            ignore=shutil.ignore_patterns('.env','*.env','*-run.txt'))
    index(destination)
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    (destination/'交接版本.txt').write_text('Git commit: '+commit+'\n仓库：https://github.com/KevinnZou/bim-automodel-ai\n先打开 00_先看这里.html，再按 docs 中系统指南安装。\n',encoding='utf-8')
    target=destination.with_suffix('.zip')
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(destination.rglob('*')):
            if f.is_file():z.write(f,f.relative_to(destination.parent))
    print(target)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('destination',type=Path)
    p.add_argument('--comparison-root',type=Path,help='Optional completed AI comparison bundle')
    a=p.parse_args();package(a.destination,a.comparison_root)

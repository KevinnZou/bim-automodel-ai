"""Rebuild exactly the six portable DXFs, excluding originals and preview PDFs."""
import argparse,json
from pathlib import Path
from bim_automodel.pipeline import ROOT,run_batch


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--case',help='Optional case ID, e.g. 06_客房别墅B')
    p.add_argument('--output-root',type=Path,default=ROOT/'outputs'/'handoff')
    a=p.parse_args();root=ROOT/'samples'/'handoff'
    cases=json.loads((root/'manifest.json').read_text(encoding='utf-8'))['cases']
    if a.case:cases=[c for c in cases if c['case_id']==a.case]
    if not cases:p.error('Case ID not found in samples/handoff/manifest.json')
    run=run_batch([root/c['drawing'] for c in cases],output_root=a.output_root,classroom=True,
                  demo_options={'split_independent_plans':True})
    print(run)
    report=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
    failed=[]
    for c in report['cases']:
        print(c['case_id'],c['status'],'IFC:',c['ifc_count'])
        if c['status']!='completed' or not c.get('validation_passed') or c.get('reference_only') or c.get('fallback_events') or c.get('export_errors'):failed.append(c['case_id'])
    if failed:raise SystemExit('Review cases: '+', '.join(failed))


if __name__=='__main__':main()

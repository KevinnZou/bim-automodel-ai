import argparse
from pathlib import Path
from bim_automodel.comparison import compare
from bim_automodel.ingestion import discover_inputs
p=argparse.ArgumentParser()
p.add_argument('--cases',type=Path,required=True)
p.add_argument('--references',type=Path,required=True,help='directory containing independent */reference.json')
p.add_argument('--allow-cloud',action='store_true')
a=p.parse_args()
print(compare(discover_inputs(a.cases),a.references.rglob('reference.json'),allow_cloud=a.allow_cloud))

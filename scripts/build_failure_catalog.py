import argparse
from pathlib import Path
from bim_automodel.failure_catalog import build_catalog
p=argparse.ArgumentParser()
p.add_argument('run',type=Path)
p.add_argument('--evaluation',type=Path,required=True)
p.add_argument('--scenarios',type=Path,default=Path('data/stress_dev'))
a=p.parse_args()
print(build_catalog(a.run,a.evaluation,a.scenarios))

import argparse
from pathlib import Path
from bim_automodel.submission import assemble
p=argparse.ArgumentParser(description='Build a review package from actual results; never marks pending experiments complete.')
p.add_argument('--run',type=Path,required=True)
p.add_argument('--comparison',type=Path)
p.add_argument('--failure-catalog',type=Path)
p.add_argument('--output-root',type=Path)
a=p.parse_args()
print(assemble(a.run,a.comparison,a.failure_catalog,a.output_root))

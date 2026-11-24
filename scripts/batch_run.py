"""Convenience wrapper; install project first: pip install -e ."""
import sys
from bim_automodel.cli import main
sys.argv.insert(1,'run')
main()

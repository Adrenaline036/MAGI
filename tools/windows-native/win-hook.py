import os, runpy, sys
from pathlib import Path
sys.dont_write_bytecode=True
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
base=Path(__file__).resolve().parent
os.environ["MAGI_GLOBAL_HOOK"]="1"
os.environ["MAGI_OUTBOX"]=str(base.parent/"outbox")
runpy.run_path(str(base/"antigravity_provenance.py"),run_name="__main__")

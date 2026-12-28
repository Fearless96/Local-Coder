"""Entry point inside the 3D studio. Usage: run.py JOB REQUEST_FILE PROJECT_FOLDER"""
import importlib
import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
job, request, project = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]).resolve()
if job not in ("model", "physics", "world", "render"):
    sys.exit("Unknown job.")
importlib.import_module(job).run(json.loads(request.read_text("utf-8")), project)

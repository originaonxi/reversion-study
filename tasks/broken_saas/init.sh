#!/bin/bash
set -e
echo "=== reversion-study init ==="
echo "Python: $(python3 --version)"
pip install -q -r app/requirements.txt
python3 - <<'PY'
import json
from pathlib import Path
fl = json.loads(Path("feature_list.json").read_text())
done = sum(1 for f in fl["features"] if f["passes"])
total = len(fl["features"])
print(f"Features: {done}/{total} complete")
for f in fl["features"]:
    sym = "v" if f["passes"] else "o"
    print(f"  [{sym}] {f['id']} {f['name']}")
PY
python3 -m pytest tests/test_smoke.py -q 2>/dev/null || true
echo "=== init complete ==="

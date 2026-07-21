#!/usr/bin/env bash
set -euo pipefail

: "${BUGSINPY_SOURCE:=/opt/BugsInPy}"
: "${BUGSINPY_HOME:=/tmp/BugsInPy}"

# BugsInPy's checkout helper materializes per-bug test metadata inside its own
# tree.  Copy the externally supplied pristine harness so verification never
# mutates or depends on host-side state.
cp -a "$BUGSINPY_SOURCE" "$BUGSINPY_HOME"

python -c "import apr_framework; print('import', apr_framework.__version__)"
pytest -q
python -m apr_framework --help >/tmp/apr-cli-help.txt
python scripts/verify_llm_fake.py
python scripts/verify_full_llm_fake.py

python -m apr_framework bugsinpy \
  --home "$BUGSINPY_HOME" --timeout 300 \
  test PySnooper 3 --workdir /tmp/apr-final-a1

python -m apr_framework localize \
  --project thefuck --bug 25 --metric ochiai \
  --home "$BUGSINPY_HOME" --workdir /tmp/apr-final-a2-work \
  --output-dir /tmp/apr-final-a2-runs --timeout 600 --show 3

python -m apr_framework repair \
  --project thefuck --bug 25 --fl-mode perfect \
  --templates regex_anchor --budget 1 --max-lines 1 \
  --home "$BUGSINPY_HOME" --workdir /tmp/apr-final-a3-work \
  --output-dir /tmp/apr-final-a3-results --timeout 600

python - <<'PY'
import json
from pathlib import Path

a2 = next(Path('/tmp/apr-final-a2-runs').glob('run_*/results.json'))
a2_data = json.loads(a2.read_text(encoding='utf-8'))
assert a2_data['execution_mode'] == 'real'
assert a2_data['status'] == 'success'
assert (a2.parent / 'execution.log').is_file()

a3 = next(Path('/tmp/apr-final-a3-results').glob('run_*/results.json'))
a3_data = json.loads(a3.read_text(encoding='utf-8'))
assert a3_data['execution_mode'] == 'real'
assert a3_data['status'] == 'success'
assert a3_data['result']['is_correct_fix'] is True
assert (a3.parent / 'execution.log').is_file()
assert (a3.parent / 'developer.patch').is_file()
assert any((a3.parent / 'candidate_diffs').glob('*.patch'))

for artifact in (a2, a3):
    text = artifact.read_text(encoding='utf-8')
    assert ':\\\\' not in text, 'Windows host path leaked into artifact'

print('artifact validation: ok')
PY

echo "fresh Ubuntu verification: ok"

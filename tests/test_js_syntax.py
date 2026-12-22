"""Каждый скрипт веб-панели разбирается без синтаксических ошибок (одна лишняя скобка роняет весь файл)."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='нет node')
def test_js_parses():
    for f in sorted((Path(__file__).parent.parent / 'web' / 'static').glob('*.js')):
        r = subprocess.run(['node', '--check', str(f)], capture_output=True, text=True)
        assert r.returncode == 0, f'{f.name}: {r.stderr[:300]}'

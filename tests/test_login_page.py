"""Экран входа: шутки и сценка бобра. Пароль и запасной код в них не попадают."""
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parent / 'js'


@pytest.mark.skipif(not shutil.which('node'), reason='нет node')
@pytest.mark.parametrize('name', ['jokes', 'scene'])
def test_beaver(name):
    r = subprocess.run(['node', str(JS / f'{name}.cjs')], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and 'PASS' in r.stdout, r.stdout + r.stderr


def test_lines_fit():
    """Реплики короткие: в облачко на узком телефоне помещается около 55 символов."""
    import re
    src = (Path(__file__).parent.parent / 'web/static/app-jokes.js').read_text(encoding='utf-8')
    lines = [x for x in re.findall(r"'([^'\n]+)'", src) if re.search('[а-я]', x) and '(?:' not in x]
    assert len(lines) > 50 and max(map(len, lines)) <= 56, max(lines, key=len)

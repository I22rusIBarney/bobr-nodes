"""Вид «Сигнал»: файлы подключены и отдаются, а без включения обычный вид не меняется."""
import re
from pathlib import Path

from bot import web

W = Path(web.__file__).resolve().parent.parent / 'web'


def test_files_are_linked_and_served():
    page = (W / 'app.html').read_text(encoding='utf-8')
    linked = re.findall(r'/static/([\w.-]+)"', page)
    assert 'app-signal.js' in linked and 'app-signal.css' in linked
    assert linked.index('app-signal.js') < linked.index('app.js')  # app.js рисует экран сразу при загрузке
    css = (W / 'static' / 'app-signal.css').read_text(encoding='utf-8')
    for name in linked + re.findall(r'url\(/static/([\w.-]+)\)', css):
        assert name in web.STATIC and (W / 'static' / name).is_file(), name
    assert 'signal' in web.THEME_UIS


def test_styles_touch_only_signal():
    css = (W / 'static' / 'app-signal.css').read_text(encoding='utf-8')
    css = re.sub(r'/\*.*?\*/|@font-face\s*\{[^}]*\}', '', css, flags=re.S)
    for sel in re.findall(r'([^{}]+)\{', css):
        sel = sel.strip()
        if not sel.startswith('@media'):
            assert '.signal' in sel or 'sg-' in sel, sel  # правило без .signal изменило бы обычный вид

"""Подсветка при наведении — только там, где есть мышь: на телефоне она остаётся после нажатия."""
import re
from pathlib import Path

STATIC = Path(__file__).parent.parent / 'web' / 'static'


def loose(css: str) -> list[str]:
    """Правила с :hover вне @media (hover: hover)."""
    css, stack, out, buf = re.sub(r'/\*.*?\*/', '', css, flags=re.S), [], [], ''
    for ch in css:
        if ch == '{':
            sel = buf.strip()
            if ':hover' in sel and not sel.startswith('@') and not any(re.search(r'hover:\s*hover', x) for x in stack):
                out.append(sel)
            stack.append(sel)
            buf = ''
        elif ch == '}':
            stack.pop()
            buf = ''
        else:
            buf = '' if ch == ';' else buf + ch
    return out


def test_hover_only_with_mouse():
    assert loose('.a:hover{x:y}') and not loose('@media (hover: hover) { .a:hover{x:y} }')
    for f in STATIC.glob('app*.css'):
        assert not loose(f.read_text(encoding='utf-8')), f.name

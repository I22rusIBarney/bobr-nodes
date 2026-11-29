"""У сервера уже есть имя в Cloudflare — бот находит его по IP, а не заводит новое."""
from urllib.parse import parse_qs, urlparse

from bot import engine

RECS = {'z1': [{'type': 'A', 'name': 'cz1.example.com', 'content': '10.0.0.7', 'comment': ''},
               {'type': 'A', 'name': 'example.com', 'content': '10.0.0.7', 'comment': 'nv-deploy'},
               {'type': 'A', 'name': 'other.example.com', 'content': '10.0.0.8', 'comment': 'nv-deploy'}],
        'z2': [{'type': 'A', 'name': 'a.b.example.org', 'content': '10.0.0.7', 'comment': 'nv-deploy'}]}


def fake_http(method, url, headers, body):
    u = urlparse(url)
    q = parse_qs(u.query)
    if u.path.endswith('/zones'):
        name = q.get('name', [''])[0]
        z = {'example.com': 'z1', 'example.org': 'z2'}
        return 200, {'success': True, 'result': [{'id': z[name], 'name': name}] if name in z else
                     [{'id': v, 'name': k} for k, v in z.items()] if not name else []}
    zid = u.path.split('/')[-2]
    res = [r for r in RECS[zid] if r['type'] == q['type'][0] and r['content'] == q['content'][0]]
    return 200, {'success': True, 'result': res}


def test_names_for_ip(monkeypatch):
    monkeypatch.setattr(engine, 'http', fake_http)
    cf = engine.Cloudflare('t')
    assert cf.names_for_ip('10.0.0.7') == ['example.com', 'cz1.example.com', 'a.b.example.org']
    assert cf.names_for_ip('10.0.0.7', ['example.com'], bot_only=True) == ['example.com']
    assert cf.names_for_ip('10.0.0.9') == []

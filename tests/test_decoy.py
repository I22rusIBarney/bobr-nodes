"""Своя страница-приманка ноды: у каждой ноды разная, статическая, без скриптов; игровой API установщика закрыт."""
import base64
import io
import json
import subprocess
import sys
import tarfile

from bot import decoy

CONF = '''http {
    server {
        location / { try_files $uri $uri/ /index.html; }
        location ^~ /api/game/ {
            if ($game_bad_origin) { return 403; }
            proxy_pass http://unix:/run/nuvrion-pokehabitat/game.sock;
        }
        location ~ /\\. { deny all; }
    }
    server {
        location ^~ /api/game/ {
            proxy_pass http://unix:/run/nuvrion-pokehabitat/game.sock;
        }
    }
}
'''


def test_sites_differ_and_are_static():
    a, b = decoy.site('n1.example.org'), decoy.site('n1.example.org')
    assert a['index.html'] != b['index.html']
    assert decoy.site('n1.example.org', 'seed1') == decoy.site('n1.example.org', 'seed1')
    for f in a:
        assert not f.startswith('/') and '..' not in f
    html = b''.join(v for k, v in a.items() if k.endswith('.html'))
    assert b'<script' not in html and b'PokeHabitat' not in html and b'Pok\xc3\xa9Habitat' not in html
    css = next(k for k in a if k.startswith('assets/') and k.endswith('.css'))
    assert f'/{css}'.encode() in a['index.html'] and b'n1.example.org' in a['sitemap.xml']
    assert json.loads(a['.bobr-decoy'])['name'].encode() in a['index.html']


def test_pack_roundtrip():
    files = decoy.site('n1.example.org', 's')
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(decoy.pack(files)))) as tar:
        got = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
    assert got == files


def test_nginx_patch_closes_game_api_and_is_idempotent(tmp_path):
    p = tmp_path / 'nginx.conf'
    p.write_text(CONF)
    for _ in range(2):
        subprocess.run([sys.executable, '-I', '-c', decoy.PATCH_NGINX, str(p)], check=True)
    s = p.read_text()
    assert s.count('location ^~ /api/game/ { return 404; }') == 2 and 'proxy_pass' not in s
    assert s.count('{') == s.count('}') and 'deny all' in s


def test_install_cmd_markers():
    files = decoy.site('n1.example.org', 's')
    c = decoy.install_cmd('n1.example.org', files)
    assert c.startswith(decoy.MARK) and 'DECOY_NONUVRION' in c and '.nuvrion-managed' in c
    assert f'cp -a {decoy.SITE} {decoy.BACKUP}' in c and 'nginx -t -c /opt/remnanode/nginx.conf' in c
    assert '/api/game/me' in c and 'DECOY_FAIL' in c and 'systemctl restart nuvrion-decoy' in c and 'pkill -QUIT' in c and 'ss -xlH' in c and 'rm -f /opt/remnanode/fallback-sockets/h1.sock' in c
    assert 'DECOY_BACK' in decoy.rollback_cmd()

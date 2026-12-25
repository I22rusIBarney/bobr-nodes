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
    assert '/api/game/me' in c and 'DECOY_FAIL' in c and 'systemctl restart nuvrion-decoy' in c and 'kill -QUIT' in c and 'pkill -QUIT -f' not in c and 'ss -xlH' in c and 'rm -f /opt/remnanode/fallback-sockets/h1.sock' in c
    assert 'DECOY_BACK' in decoy.rollback_cmd()


def test_masquerade_config(tmp_path):
    """Прокси на донора: приманка (без сети) → сокет bobr-masq → донор; не ответил — свой сайт; сокеты h1/h2 — исходные."""
    p = tmp_path / 'nginx.conf'
    conf = CONF.replace('http {', 'http {\n    server_tokens off;', 1)
    conf = conf.replace('    server {\n        location / {', '    server {\n        listen unix:/opt/remnanode/fallback-sockets/h1.sock;\n        location / {', 1)
    conf = conf.replace('    server {\n        location ^~', '    server {\n        listen unix:/opt/remnanode/fallback-sockets/h2.sock http2;\n        location ^~', 1)
    p.write_text('user www-data;\nevents { }\n' + conf)
    subprocess.run([sys.executable, '-I', '-c', decoy.MASQ_NGINX, str(p)], check=True)
    s = p.read_text()
    assert s.count('proxy_pass http://unix:/run/bobr-masq/masq.sock;') == 2 and s.count('error_page 502 503 504 = @static;') == 2
    assert 'game.sock' not in s and 'server_tokens off;' in s and s.count('{') == s.count('}')
    assert 'listen unix:/opt/remnanode/fallback-sockets/h1.sock;' in s and 'h2.sock http2;' in s
    m = decoy.masq_conf('shop.example.net')
    assert 'set $donor "shop.example.net";' in m and 'proxy_ssl_server_name on;' in m and f'listen unix:{decoy.MASQ_SOCK};' in m
    assert 'X-Forwarded' not in m                                   # донору — без заголовков, выдающих прокси
    assert 'RestrictAddressFamilies' not in decoy.MASQ_SERVICE      # приманке установщика сеть не открываем — у bobr-masq своя служба


def test_install_cmd_modes():
    files = decoy.site('n1.example.org', 's')
    m = decoy.install_cmd('n1.example.org', files, 'shop.example.net')
    assert 'DECOY_DONOR' in m and decoy.MASQ_UNIT + '.service' in m and f'cp -a {decoy.NGINX}.nuvrion {decoy.NGINX}' in m
    s = decoy.install_cmd('n1.example.org', files)
    assert 'systemctl disable --now bobr-masq' in s and '/api/game/me' in s       # свой сайт: прокси убран, API закрыт
    assert 'bobr-masq' in decoy.rollback_cmd()


def test_site_text_reads_naturally():
    for seed in range(30):
        html = decoy.site('n1.example.org', str(seed))['index.html'].decode()
        assert 'working on' not in html and ' is a small ' in html or 'Founded in' in html or 'we have been a' in html


def test_parse_status():
    assert decoy.parse_status('') == {'mode': 'other', 'up': False}
    assert decoy.parse_status('ST_NUV\nST_DECOY_UP\n') == {'mode': 'installer', 'up': True}
    st = decoy.parse_status('ST_NUV\nST_SITE {"name": "Сад", "kind": "Блог"}\n')
    assert st == {'mode': 'static', 'name': 'Сад', 'kind': 'Блог', 'up': False}
    m = decoy.parse_status('ST_NUV\nST_PROXIED\nST_MASQ_UP\nST_DONOR www.example.org\n'
                           'ST_SITE {"name": "Сад", "kind": "Блог"}\nST_DECOY_UP\n')
    assert m['mode'] == 'masq' and m['donor'] == 'www.example.org' and m['masq_up'] and m['up']
    # конфиг прокси остался, но nginx на него не смотрит — значит свой сайт
    assert decoy.parse_status('ST_NUV\nST_DONOR a.b\nST_SITE {"name": "X"}\n')['mode'] == 'static'
    assert decoy.parse_status('ST_NUV\nST_SITE broken{\n')['mode'] == 'installer'


def test_status_cmd_reads_donor():
    import subprocess
    import tempfile
    from pathlib import Path
    d = Path(tempfile.mkdtemp())
    (d / 'nginx.conf').write_text('server {\n  set $donor "shop.example.com";\n}\n')
    cmd = decoy.status_cmd().replace(decoy.MASQ_DIR, str(d))
    out = subprocess.run(['bash', '-c', cmd], capture_output=True, text=True).stdout
    assert 'ST_DONOR shop.example.com' in out


def test_file_dates_differ_between_nodes():
    """Last-Modified виден снаружи: одинаковая дата у всех приманок выдавала бы наши ноды."""
    def dates():
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(decoy.pack(decoy.site('n1.example.org'))))) as tar:
            return {m.name: m.mtime for m in tar}
    a, b = dates(), dates()
    assert a['index.html'] != b['index.html'] and len(set(a.values())) > 1 and max(a.values()) < __import__('time').time()


class FakeRemote:
    """Отвечает на команды установки по очереди — без сервера."""
    def __init__(self, *outs):
        self.outs, self.cmds = list(outs), []

    def run(self, cmd, timeout=0):
        self.cmds.append(cmd)
        return 0, self.outs.pop(0)


def test_donor_failure_falls_back_to_own_site():
    log = []
    r = FakeRemote('OK200 radio.example.org', 'DECOY_WHY nginx: bad directive\nDECOY_FAIL', 'DECOY_OK')
    got = decoy.install(r, 'nl1.example.com', log.append, True, 'radio.example.org')
    assert got and got['mode'] == 'static' and len(r.cmds) == 3
    assert 'nginx: bad directive' in log[0] and 'ставлю свой сайт' in log[0]


def test_failure_says_why():
    log = []
    r = FakeRemote('DECOY_WHY страница через ноду отвечает 502 вместо 200\nDECOY_FAIL')
    assert decoy.install(r, 'nl1.example.com', log.append, False) is None
    assert 'отвечает 502' in log[-1] and 'DECOY' not in log[-1]
    assert decoy.why_failed('DECOY_FAIL') == 'сервер не сообщил причину'
    assert decoy.why_failed('DECOY_DONOR\nDECOY_FAIL') == 'сайт не ответил 200 через прокси'


def test_install_script_is_valid_bash():
    for donor in ('', 'radio.example.org'):
        c = decoy.install_cmd('nl1.example.com', decoy.site('nl1.example.com'), donor)
        assert subprocess.run(['bash', '-n', '-c', c], capture_output=True).returncode == 0


def test_failure_collects_details_and_explains(tmp_path, monkeypatch):
    import asyncio
    from bot import ai, aihelp
    from bot.store import Store
    log, det = [], {}
    r = FakeRemote('DECOY_WHY nginx: open() failed\nDECOY_FAIL', '=== службы\ninactive')
    assert decoy.install(r, 'nl1.example.com', log.append, False, detail=det) is None
    assert det['diag'].startswith('=== службы') and r.cmds[-1] == decoy.diag_cmd()
    det = {}
    assert decoy.install(FakeRemote('DECOY_NONUVRION'), 'nl1.example.com', log.append, False, detail=det) is None and not det
    assert decoy.install(FakeRemote('DECOY_OK'), 'nl1.example.com', log.append, False, detail=det) and not det
    assert subprocess.run(['bash', '-n', '-c', decoy.diag_cmd()], capture_output=True).returncode == 0
    assert 'node.env' not in decoy.diag_cmd()

    store, sent = Store(tmp_path / 'b.db'), []

    async def ask(_s, _p, data, _m, _w=0):
        sent.append(data)
        return {'why': 'Служба остановлена', 'down': 'yes' if len(sent) > 1 else 'no', 'steps': ['Запустить']}, 'DeepSeek'
    monkeypatch.setattr(aihelp, 'ask', ask)
    go = lambda: asyncio.run(aihelp.explain_decoy(store, {'id': 1, 'name': 'Г'}, log, 'inactive'))  # noqa: E731
    assert go() == [] and not sent                      # нейросеть не подключена
    monkeypatch.setattr(ai, 'main', lambda s: 'deepseek')
    assert go() == ['🤖 DeepSeek: Служба остановлена', '🤖 служба приманки сейчас не работает', '🤖 1. Запустить']
    assert len(go()) == 2


def test_run_dir_is_created_before_check(tmp_path):
    """nginx -t пробует создать pid-файл: каталога в /run нет, пока служба лежит."""
    conf = tmp_path / 'nginx.conf'
    conf.write_text('user www-data;\npid /run/bobr-test-x/nginx.pid;\nevents {}\n')
    out = subprocess.run(['bash', '-c', 'mkdir() { echo "MK $*"; }; ' + decoy.RUNDIR.replace(decoy.NGINX, str(conf))], capture_output=True, text=True).stdout
    assert out.strip() == 'MK -p /run/bobr-test-x'
    c = decoy.install_cmd('nl1.example.com', decoy.site('nl1.example.com'))
    assert c.index('D=$(sed') < c.index('nginx -t -c') and decoy.STAYS.strip() in c and c.index(decoy.FRESH) < c.index('.nuvrion /opt/remnanode/nginx.conf &&')


def test_restart_does_not_kill_itself(tmp_path):
    """Служба не поднимается: команда доходит до конца. Шаблон без ^ находил в списке процессов её саму, и pkill -KILL обрывал её."""
    b = tmp_path / 'bin'
    b.mkdir()
    for name, body in (('systemctl', 'case "$1" in is-active|cat) exit 1;; esac'), ('journalctl', 'echo "bind() failed"'), ('ss', ':'), ('sleep', ':'), ('rm', 'echo "RM $*"')):
        (b / name).write_text(f'#!/bin/bash\n{body}\n')
        (b / name).chmod(0o755)
    r = subprocess.run(['bash', '-c', f'export PATH={b}:$PATH; ' + decoy.RESTART + 'rs; echo DECOY_FAIL'], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.split() == ['RM', '-f', *decoy.SOCKS.split(), 'DECOY_DOWN', 'bind()', 'failed', 'DECOY_FAIL']
    assert 'ExecStartPre=/bin/rm -f ' + decoy.SOCKS in decoy.RESTART


def test_broken_off_command_is_not_success():
    logs = []

    class R:
        def run(self, cmd, timeout=0):
            return 0, 'OK200 shop.nl' if 'OK200' in cmd and 'DECOY_OK' not in cmd else ''
    assert decoy.install(R(), 'nl1.example.com', logs.append, donor='shop.nl') is None
    assert 'оборвалась на полпути' in logs[-1] and 'оставлена прежняя' not in logs[-1]
    assert any('прокси на shop.nl не заработал' in x for x in logs)

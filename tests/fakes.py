"""Поддельные Cloudflare, панель Remnawave (HTTP на localhost), Telegram (сессия aiogram) и SSH-сервер."""
from __future__ import annotations

import datetime
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
GH_SHA = 'a318e2c8baf3e1a4b77b27b7a56dc349b36a711b'


class World:
    """Общее состояние фейков."""
    def __init__(self, secret_key: str, cookie: str = 'secretcookie=abc', token: str = 'panel-token-123456'):
        self.secret_key = secret_key
        self.cookie, self.token = cookie, token
        self.zones = {'example.com': 'z1'}
        self.records: list[dict] = []
        self.profiles: list[dict] = []
        self.nodes: list[dict] = []
        self.hosts: list[dict] = []
        self.reorders = 0
        self.host_patches: list[dict] = []
        self.deleted: list[tuple[str, str]] = []
        self.restarts: list[str] = []
        self.rulesets: dict[tuple[str, str], list[dict]] = {}  # (зона, фаза) → правила Cloudflare
        self.cf_rules_denied = False  # токен без прав Origin/Config Rules
        self.moves: list[tuple[str, bool]] = []  # (нода, были ли новые inbound уже в сквадах в момент смены профиля)
        self.squads = {'11111111-1111-1111-1111-111111111111': {'name': 'Default', 'inbounds': []},
                       '22222222-2222-2222-2222-222222222222': {'name': 'Premium', 'inbounds': []}}
        self.templates: list[dict] = []
        self.gh_files: dict[str, bytes] = {}       # путь → содержимое (репозиторий acme/node-scripts на коммите GH_SHA)
        self.gemini_replies: list[dict] = []       # ответы поддельного Gemini по очереди
        self.gemini_calls: list[dict] = []
        self.decoy = None  # без cookie: None — 404 JSON, 'html' — 200 со страницей-заглушкой, 'redirect' — 302
        self.lock = threading.Lock()


def make_server(world: World) -> ThreadingHTTPServer:
    W = world

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def body(self):
            n = int(self.headers.get('Content-Length', 0))
            return json.loads(self.rfile.read(n)) if n else {}

        # ── Cloudflare ──
        def cf(self, method):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            p = u.path.removeprefix('/client/v4')
            ok = lambda res: self.send(200, {'success': True, 'result': res})  # noqa: E731
            if self.headers.get('Authorization') != 'Bearer cf-token-123456':
                return self.send(403, {'success': False, 'errors': [{'message': 'bad token'}]})
            if p == '/user/tokens/verify':
                return ok({'status': 'active'})
            if p == '/zones' and 'name' not in q:
                return ok([{'id': i, 'name': n} for n, i in W.zones.items()])
            if p == '/zones':
                z = W.zones.get(q.get('name', ''))
                return ok([{'id': z, 'name': q['name']}] if z else [])
            parts = p.strip('/').split('/')
            if 'rulesets' in parts:  # /zones/<z>/rulesets/phases/<phase>/entrypoint
                if W.cf_rules_denied:
                    return self.send(403, {'success': False, 'errors': [{'code': 10000, 'message': 'Authentication error'}]})
                key = (parts[1], parts[4])
                with W.lock:
                    if method == 'GET':
                        if key not in W.rulesets:
                            return self.send(404, {'success': False, 'errors': [{'message': 'not found'}]})
                        return ok({'rules': W.rulesets[key], 'phase': parts[4]})
                    rules = self.body()['rules']
                    for r in rules:
                        assert r['action'] in ('route', 'set_config') and r['expression'].startswith('(http.host in {'), r
                        r.setdefault('id', uuid.uuid4().hex)
                    W.rulesets[key] = rules
                    return ok({'rules': rules})
            with W.lock:
                if method == 'GET' and parts[-1] == 'dns_records':
                    return ok([r for r in W.records if r['name'] == q.get('name')])
                if method == 'POST':
                    r = {**self.body(), 'id': uuid.uuid4().hex}
                    W.records.append(r)
                    return ok(r)
                if method == 'PUT':
                    r = next(x for x in W.records if x['id'] == parts[-1])
                    r.update(self.body())
                    return ok(r)
                if method == 'DELETE':
                    W.records[:] = [x for x in W.records if x['id'] != parts[-1]]
                    return ok({})
            self.send(404, {'success': False})

        # ── панель ──
        def guard(self):
            if W.cookie not in (self.headers.get('Cookie') or ''):
                if W.decoy == 'html':
                    b = b'<html><head><title>Welcome to nginx!</title></head><body>hi</body></html>'
                    self.send_response(200); self.send_header('Content-Type', 'text/html')
                    self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
                elif W.decoy == 'redirect':
                    self.send_response(302); self.send_header('Location', 'https://google.com/'); self.send_header('Content-Length', '0'); self.end_headers()
                else:
                    self.send(404, {'m': 'no cookie'})
                return False
            if self.headers.get('Authorization') != f'Bearer {W.token}':
                self.send(401, {})
                return False
            return True

        def raw(self, code, body: bytes, ctype='text/plain'):
            self.send_response(code); self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)

        def github(self):
            p = urlparse(self.path).path
            if p.startswith('/gh-raw/acme/node-scripts/' + GH_SHA + '/'):
                f = W.gh_files.get(p.split(GH_SHA + '/', 1)[1])
                return self.raw(200, f) if f is not None else self.raw(404, b'404')
            if p == '/gh-api/repos/acme/node-scripts':
                return self.send(200, {'default_branch': 'main'})
            if p == '/gh-api/repos/acme/node-scripts/commits/main':
                return self.send(200, {'sha': GH_SHA})
            if p == f'/gh-api/repos/acme/node-scripts/git/trees/{GH_SHA}':
                return self.send(200, {'tree': [{'path': k, 'type': 'blob', 'size': len(v)} for k, v in W.gh_files.items()]})
            return self.send(404, {'message': 'Not Found'})

        def gemini(self):
            if self.headers.get('x-goog-api-key') != 'gem-key-123456':
                return self.send(400, {'error': {'message': 'API key not valid'}})
            p = urlparse(self.path).path
            if p == '/gemini/v1beta/models':
                return self.send(200, {'models': [
                    {'name': 'models/gemini-2.5-flash', 'supportedGenerationMethods': ['generateContent']},
                    {'name': 'models/gemini-3.0-pro', 'supportedGenerationMethods': ['generateContent']},
                    {'name': 'models/embedding-001', 'supportedGenerationMethods': ['embedContent']}]})
            if p.endswith(':generateContent'):
                b = self.body()
                W.gemini_calls.append({'model': p.split('/')[-1].split(':')[0], 'body': b})
                reply = W.gemini_replies.pop(0)
                return self.send(200, {'candidates': [{'content': {'parts': [{'text': json.dumps(reply, ensure_ascii=False)}]}}]})
            return self.send(404, {})

        def do_GET(self):
            if self.path.startswith('/gh-'):
                return self.github()
            if self.path.startswith('/gemini'):
                return self.gemini()
            if self.path.startswith('/client/v4'):
                return self.cf('GET')
            if not self.guard():
                return
            p = self.path
            if p == '/api/keygen':
                return self.send(200, {'response': {'secretKey': W.secret_key}})
            if p == '/api/config-profiles':
                return self.send(200, {'response': {'total': len(W.profiles), 'configProfiles': W.profiles}})
            if p == '/api/nodes':  # как в панели: activeInbounds — объекты inbound, а не UUID
                out = []
                for n in W.nodes:
                    cp = n.get('configProfile') or {}
                    ibs = {i['uuid']: i for x in W.profiles for i in x['inbounds']}
                    out.append({**n, 'usersOnline': n.get('usersOnline', 3), 'configProfile': {
                        'activeConfigProfileUuid': cp.get('activeConfigProfileUuid'),
                        'activeInbounds': [{'uuid': u, 'tag': ibs.get(u, {}).get('tag', ''), 'port': ibs.get(u, {}).get('port'),
                                            'profileUuid': cp.get('activeConfigProfileUuid')} for u in cp.get('activeInbounds') or []]}})
                return self.send(200, {'response': out})
            if p == '/api/hosts':
                return self.send(200, {'response': sorted(W.hosts, key=lambda x: x['viewPosition'])})
            if p == '/api/internal-squads':
                return self.send(200, {'response': {'total': len(W.squads), 'internalSquads': [
                    dict(uuid=u, name=v['name'], info={'membersCount': 0, 'inboundsCount': len(v['inbounds'])}, inbounds=v['inbounds'])
                    for u, v in W.squads.items()]}})
            if p == '/api/subscription-templates':  # как в панели: список — без содержимого шаблонов
                return self.send(200, {'response': {'total': len(W.templates), 'templates': [
                    {**t, 'templateJson': None, 'encodedTemplateYaml': None} for t in W.templates]}})
            if p.startswith('/api/subscription-templates/'):
                t = next((x for x in W.templates if x['uuid'] == p.rsplit('/', 1)[1]), None)
                return self.send(200 if t else 404, {'response': t} if t else {'message': 'not found'})
            if p.startswith('/api/internal-squads/'):
                u = p.rsplit('/', 1)[1]
                return self.send(200, {'response': dict(uuid=u, **W.squads[u])})
            self.send(404, {})

        def do_POST(self):
            if self.path.startswith('/gemini'):
                return self.gemini()
            if self.path.startswith('/client/v4'):
                return self.cf('POST')
            if not self.guard():
                return
            b, p = self.body(), self.path
            with W.lock:
                if p == '/api/config-profiles':
                    tags = [i['tag'] for i in b['config'].get('inbounds', [])]
                    taken = {i['tag'] for x in W.profiles for i in x['inbounds']}
                    if set(tags) & taken:  # как в настоящей панели: теги inbound уникальны
                        return self.send(409, {'message': 'Inbounds with same tag already exists in database. Inbound tags must be unique.'})
                    if any(x['name'] == b['name'] for x in W.profiles):
                        return self.send(409, {'message': 'Config profile with this name already exists'})
                    pr = dict(uuid=str(uuid.uuid4()), name=b['name'], config=b['config'],
                              inbounds=[dict(uuid=str(uuid.uuid4()), tag=t) for t in tags])
                    W.profiles.append(pr)
                    return self.send(201, {'response': pr})
                if p == '/api/nodes':
                    assert 3 <= len(b['name']) <= 30 and b['configProfile']['activeInbounds']
                    n = dict(uuid=str(uuid.uuid4()), isConnected=True, lastStatusMessage=None, **b)
                    W.nodes.append(n)
                    return self.send(201, {'response': n})
                if p == '/api/subscription-templates':
                    assert b['templateType'] == 'XRAY_JSON'
                    t = dict(uuid=str(uuid.uuid4()), name=b['name'], templateType=b['templateType'], templateJson=None, tags=[])
                    W.templates.append(t)
                    return self.send(201, {'response': t})
                if p == '/api/hosts':
                    if b.get('securityLayer') == 'TLS':
                        # SNI — домен ноды; у хостов входа через Россию адрес — российский IP
                        assert b['alpn'] == 'h2,http/1.1' and b['sni'] and (b['sni'] == b['address'] or b['address'].count('.') == 3)
                    else:
                        assert b['securityLayer'] == 'DEFAULT' and 'alpn' not in b and 'sni' not in b
                    import re as _re
                    assert all(_re.fullmatch(r'[A-Z0-9_:]+', t) for t in b.get('tags', []))
                    h = {'uuid': str(uuid.uuid4()), 'xrayJsonTemplateUuid': None, 'isHidden': False, 'tags': [], **b,
                         'viewPosition': max([x['viewPosition'] for x in W.hosts], default=0) + 1}
                    W.hosts.append(h)
                    return self.send(201, {'response': h})
                if p.startswith('/api/nodes/') and p.endswith('/actions/restart'):
                    if not isinstance((b or {}).get('forceRestart'), bool):      # как настоящая панель
                        return self.send(400, {'message': 'Validation failed'})
                    W.restarts.append(p.split('/')[3])
                    return self.send(200, {'response': {'eventSent': True}})
                if p == '/api/hosts/actions/reorder':
                    by = {x['uuid']: x for x in W.hosts}
                    for x in b['hosts']:
                        assert set(x) == {'uuid', 'viewPosition'} and isinstance(x['viewPosition'], int)
                        by[x['uuid']]['viewPosition'] = x['viewPosition']
                    W.reorders += 1
                    return self.send(200, {'response': {'isUpdated': True}})
            self.send(404, {})

        def do_PUT(self):
            return self.cf('PUT')

        def do_DELETE(self):
            if self.path.startswith('/client/v4'):
                return self.cf('DELETE')
            if not self.guard():
                return
            with W.lock:
                kind, _, u = self.path[len('/api/'):].partition('/')
                lst = {'nodes': W.nodes, 'hosts': W.hosts}.get(kind)
                item = next((x for x in lst or [] if x['uuid'] == u), None)
                if item is None:
                    return self.send(404, {'message': 'not found'})
                lst.remove(item)
                W.deleted.append((kind, u))
                return self.send(200, {'response': {'isDeleted': True}})

        def do_PATCH(self):
            if not self.guard():
                return
            b, p = self.body(), self.path
            with W.lock:
                if p == '/api/config-profiles':
                    pr = next(x for x in W.profiles if x['uuid'] == b['uuid'])
                    pr['config'] = b['config']
                    return self.send(200, {'response': pr})
                if p == '/api/nodes':
                    n = next((x for x in W.nodes if x['uuid'] == b['uuid']), None)
                    if n and 'configProfile' in b:
                        pr = next(x for x in W.profiles if x['uuid'] == b['configProfile']['activeConfigProfileUuid'])
                        assert set(b['configProfile']['activeInbounds']) <= {i['uuid'] for i in pr['inbounds']}
                        in_sq = {x['uuid'] for v in W.squads.values() for x in v['inbounds']}
                        W.moves.append((n['uuid'], set(b['configProfile']['activeInbounds']) <= in_sq))
                        n['configProfile'] = b['configProfile']
                    if n and 'address' in b:
                        n['address'] = b['address']
                    return self.send(200, {'response': n or {}})
                if p == '/api/hosts':
                    h = next(x for x in W.hosts if x['uuid'] == b['uuid'])
                    if 'inbound' in b:
                        pr = next(x for x in W.profiles if x['uuid'] == b['inbound']['configProfileUuid'])
                        assert b['inbound']['configProfileInboundUuid'] in {i['uuid'] for i in pr['inbounds']}
                    if 'port' in b:
                        assert isinstance(b['port'], int)
                    h.update({k: v for k, v in b.items() if k != 'uuid'})
                    W.host_patches.append(b)
                    return self.send(200, {'response': h})
                if p == '/api/subscription-templates':
                    t = next(x for x in W.templates if x['uuid'] == b['uuid'])
                    t['templateJson'] = b['templateJson']
                    return self.send(200, {'response': t})
                if p == '/api/internal-squads':
                    W.squads[b['uuid']]['inbounds'] = [dict(uuid=x) for x in b['inbounds']]
                    return self.send(200, {'response': {}})
            self.send(404, {})

    srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ───────────────────────── SSH ─────────────────────────

def make_fake_remote(engine, mock_sh: str, behaviour: dict):
    """Remote, который вместо SSH запускает локальную имитацию установщика с настоящими вопросами.
    behaviour[ip] = 'ok' | 'unknown' (установщик задаст незнакомый вопрос)."""
    import pexpect

    installed: set[str] = set()
    psiphon: set[str] = set()
    warp: set[str] = set()

    class FakeRemote(engine.Remote):
        warp_calls: list = []
        xhttp_ports: list = []
        ports: list = []
        calls: list = []
        post: list = []
        decoys: list = []
        psiphon_calls: list = []
        checker_polls: list = []
        files: dict = {}
        upgrades: list = []    # (ip, версия | 'rollback')
        load_calls: list = []  # ip нод, где автопилот мерил нагрузку
        relay_cfg: dict = {}   # ip российского сервера → конфиг HAProxy входа через Россию

        def run(self, cmd, timeout=120):
            ip = self.n['ip']
            assert self.n.get('ssh_password') or self.n.get('ssh_key'), 'нет ни пароля root, ни ключа'
            if 'BNODES_LOAD' in cmd:  # замер нагрузки автопилотом
                FakeRemote.load_calls.append(ip)
                busy = behaviour.get('load') == 'high'
                return 0, ('CPU1 cpu 100 0 100 1000 0 0 0 0 0 0\n' + ('CPU2 cpu 190 0 105 1005 0 0 0 0 0 0\n' if busy
                           else 'CPU2 cpu 105 0 102 1093 0 0 0 0 0 0\n') + 'MEM 1000 600\nDISK 30%\nNET eth0 1000 2000\nNPROC 2\n')
            if 'BNODES_UPGRADE' in cmd:  # обновление ноды: образ, проверка, откат
                st = behaviour.get(f'upgrade-{ip}', 'ok')
                if 'BNODES_UPGRADE_ROLLBACK' in cmd:
                    FakeRemote.upgrades.append((ip, 'rollback'))
                    return 0, 'RB_DONE\n'
                if 'BNODES_UPGRADE_CHECK' in cmd:
                    return 0, 'UP_STOPPED false true\n' if st == 'broken' else 'UP_RUNNING\n'
                import re as _re
                FakeRemote.upgrades.append((ip, _re.search(r'NEW="\$REPO:"(\S+?);', cmd).group(1)))
                return 0, 'UP_SAME\n' if st == 'same' else 'UP_DONE remnawave/node@sha256:' + 'b' * 64 + '\n'
            if 'BOBR_RELAY' in cmd:  # вход через Россию: HAProxy на российском сервере
                import base64 as _b64, re as _re, shlex as _sh
                if behaviour.get(f'relay-{ip}') == 'down':
                    raise engine.StepError('SSH: нет ответа при входе')
                if 'RELAY_REMOVED' in cmd:
                    FakeRemote.relay_cfg[ip] = ''
                    return 0, 'RELAY_REMOVED\n'
                if behaviour.get(f'relay-{ip}') == 'busy':
                    return 0, 'RELAY_BUSY 443\n'
                m = _re.search(r'echo (\S+) \| base64 -d > /etc/bobr-relay/haproxy\.cfg\.new', cmd)
                FakeRemote.relay_cfg[ip] = _b64.b64decode(m.group(1)).decode()
                ts = _sh.split(_re.search(r'for t in (.+?); do h=', cmd).group(1))
                return 0, ''.join(f'RELAY_TARGET_OK {t}\n' for t in ts) + 'RELAY_OK\n'
            # чекер доступности (xray-checker под управлением бота)
            if '/api/v1/proxies' in cmd:
                FakeRemote.checker_polls.append(ip)
                res = behaviour['checker'](ip)
                return (0, json.dumps({'success': True, 'data': res})) if res is not None else (7, 'curl: (7) Failed to connect\n')
            if 'os-release' in cmd:
                return 0, 'OS=ubuntu\nx86_64\n'
            if cmd.startswith('command -v docker'):
                return 0, 'HAVE_DOCKER\n'
            if '| base64 -d >' in cmd:
                import base64 as _b64, re as _re
                m = _re.search(r'echo (\S+) \| base64 -d > (\S+)\.new', cmd)
                FakeRemote.files[(ip, m.group(2))] = _b64.b64decode(m.group(1)).decode()
                return 0, 'PUT_OK\n'
            if 'docker pull' in cmd:
                return 0, 'PULL_OK\n'
            if 'docker compose up' in cmd:
                return 0, 'UP_OK\n'
            if 'docker compose down' in cmd or cmd.startswith('mkdir -p /opt/bnodes-checker'):
                return 0, ''
            if cmd == 'id -u':
                return 0, '0\n'
            if 'APT_FREE' in cmd:  # перед установкой: apt не занят автообновлениями
                return 0, 'APT_FREE 0\n'
            if 'authorized_keys' in cmd:
                return 0, ''
            if 'BN_SWEEP' in cmd:  # остатки прежней ноды: чистый сервер
                return 0, ''
            if 'NV_DONE' in cmd:
                return 0, 'NV_DONE\n' if ip in installed else ''
            if cmd.startswith('ln -sfn live/'):
                assert cmd.split()[2] == f'live/{self.n["domain"]}', cmd
                return 0, 'LINK_OK\n'
            if cmd.startswith('cat /opt/remnanode/vision-config-profile.json'):
                import sys
                sys.path.insert(0, os.environ['NV_SRC'])
                import runtime  # настоящий генератор профиля установщика
                return 0, json.dumps(runtime.profile({'domain': self.n['domain'], 'node_port': 2222,
                                                      'panel_ips': '203.0.113.10', 'email': 'a@b.cd'}))
            if cmd.startswith('systemctl is-active --quiet vps-psiphon'):
                return 0, 'PSI_ADDR=172.17.0.1 PSI_PORT=1080\n' if ip in psiphon else ''
            if 'psiphon_install.sh' in cmd:
                assert engine.PSI_SHA256 in cmd and f'/{engine.PSI_REF}/psiphon_install.sh' in cmd and 'sha256sum -c' in cmd, cmd
                args = cmd.split('bash ./p.sh', 1)[1].split(';', 1)[0].split()
                FakeRemote.psiphon_calls.append((ip, args))
                if behaviour.get(f'psi-{ip}') == 'fail':
                    return 0, '\x1b[1;31mERROR:\x1b[0m docker is not installed\nPSI_RC=1\n'
                psiphon.add(ip)
                return 0, '==> waiting for the tunnel\nregion DE · exit 198.18.0.7\nPSI_RC=0\nPSI_ADDR=172.17.0.1 PSI_PORT=1080\n'
            if cmd.startswith(('ss -tlnH "sport = :', 'ss -ulnH "sport = :')):  # Xray после смены профиля: слушает ли порт (TCP или UDP у Hysteria2), ошибки в логах
                if behaviour.get(f'xray-{ip}') == 'down':
                    return 0, '@@@\nFailed to start: main: failed to load config files > infra/conf: unknown geosite\n'
                return 0, 'LISTEN 0 4096 *:443 *:*\n@@@\n'
            if cmd.startswith('L=$(ss -ltnpH "sport = :'):  # порт запасного XHTTP
                FakeRemote.xhttp_ports.append(ip)
                return 0, 'XH_BUSY\n' if behaviour.get(f'xh-{ip}') == 'busy' else 'XH_OK\n'
            if cmd.startswith('ip rule 2>/dev/null'):
                return 0, 'WARP_UP\n' if ip in warp else ''
            if 'warp_install.sh' in cmd:
                assert engine.WARP_SHA256 in cmd and f'/{engine.WARP_REF}/warp_install.sh' in cmd and '</dev/null' in cmd, cmd
                FakeRemote.warp_calls.append(ip)
                warp.add(ip)
                return 0, '  ✔ WireGuard up\nWARP_RC=0\nWARP_UP\n'
            if 'bnodes-port-' in cmd:
                import re as _re
                m = _re.search(r'--dport (\d+) -j REDIRECT --to-ports (\d+)', cmd)
                FakeRemote.ports.append((ip, int(m.group(1)), int(m.group(2))))
                return 0, 'PORT_OK\n'
            if cmd.startswith('BOBR_IPV6=ls'):  # публичных IPv6 у тестовых серверов нет
                return 0, ''
            if cmd.startswith('BOBR_DONOR=scan'):  # сайт-донор: среди соседей один живой сайт
                return 0, 'DONOR ' + json.dumps({'ip': ip.rsplit('.', 1)[0] + '.77', 'name': 'www.garden-shop.example', 'code': 200, 'title': 'Garden shop',
                                                 'size': 20000, 'text': 'Plants and tools', 'words': 400, 'links': 30, 'scripts': 3, 'hash': 'aa',
                                                 'free': False, 'ports': []}) + '\nDONOR_END 1\n'
            if cmd.startswith('BOBR_DECOY=st'):  # что стоит приманкой
                return 0, 'ST_NUV\nST_SITE {"name": "Test", "kind": "Блог"}\nST_DECOY_UP\n'
            if cmd.startswith('BOBR_DECOY=1'):  # своя страница-приманка после установщика
                FakeRemote.decoys.append(ip)
                return 0, 'DECOY_OK\n'
            if '--check' in cmd:
                return 0, 'rc=0\n'
            if cmd.startswith('ufw ') or cmd.startswith('docker ps'):
                FakeRemote.post.append((ip, cmd))
                return 0, ''
            raise AssertionError(cmd)

        def spawn(self, cmd, tty, timeout):
            if 'bash ./s.sh' in cmd:  # скрипт из «Моих скриптов»
                import shlex as _sh
                assert 'sha256sum -c' in cmd and '/acme/node-scripts/' + GH_SHA + '/' in cmd, cmd
                args = _sh.split(cmd.split('bash ./s.sh', 1)[1])
                FakeRemote.calls.append({'ip': self.n['ip'], 'cmd': cmd, 'args': args})
                env = {**os.environ, 'MOCK_LOG': os.path.join(behaviour.get('tmp', '/tmp'), f'mock-{self.n["ip"]}.txt')}
                if behaviour.get(self.n['ip']) == 'unknown':
                    env['MOCK_EXTRA'] = 'ask'
                child = pexpect.spawn('bash', [os.path.join(HERE, 'mock_remnanode.sh'), *args], encoding='utf-8',
                                      timeout=30, dimensions=(50, 120), env=env)
                child.logfile_read = self.logfile
                return child
            assert tty and 'sha256sum -c' in cmd and engine.DEFAULT_SHA256 in cmd, cmd
            mode = behaviour.get(self.n['ip'], 'ok')
            child = pexpect.spawn('bash', [mock_sh, self.n['ip'], mode], encoding='utf-8', timeout=60,
                                  dimensions=(50, 120))
            child.logfile_read = self.logfile
            if mode == 'ok':
                installed.add(self.n['ip'])
            return child

    return FakeRemote


# ───────────────────────── Telegram ─────────────────────────

def fake_session():
    from aiogram.client.session.base import BaseSession
    from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageText, SendDocument, SendMessage, \
        SetMyCommands
    from aiogram.types import Chat, Message

    class FakeSession(BaseSession):
        def __init__(self):
            super().__init__()
            self.sent: list = []       # (method_name, kwargs)
            self.messages: dict[int, str] = {}  # message_id -> текущий текст
            self.n = 1000

        async def close(self):
            pass

        async def stream_content(self, *a, **kw):  # pragma: no cover
            raise NotImplementedError

        def _msg(self, chat_id, text):
            self.n += 1
            self.messages[self.n] = text
            return Message(message_id=self.n, date=datetime.datetime.now(), chat=Chat(id=chat_id, type='private'),
                           text=text)

        async def make_request(self, bot, method, timeout=None):
            self.sent.append((type(method).__name__, method))
            if isinstance(method, SendMessage):
                return self._msg(method.chat_id, method.text)
            if isinstance(method, EditMessageText):
                if self.messages.get(method.message_id) == method.text:
                    from aiogram.exceptions import TelegramBadRequest
                    raise TelegramBadRequest(method=method, message='message is not modified')
                self.messages[method.message_id] = method.text
                return Message(message_id=method.message_id, date=datetime.datetime.now(),
                               chat=Chat(id=method.chat_id or 1, type='private'), text=method.text)
            if isinstance(method, SendDocument):
                return self._msg(method.chat_id, '[document]')
            if isinstance(method, (AnswerCallbackQuery, DeleteMessage, SetMyCommands)):
                return True
            return True

        def alerts(self):
            return [m.text for name, m in self.sent if name == 'AnswerCallbackQuery' and m.text]

    return FakeSession()

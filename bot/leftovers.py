"""Следы встроенного установщика на сервере, где ноды уже нет. Он ставит не только /opt/remnanode, но и сайт-приманку со своим
Node.js, пользователем и службами, nginx и защиту от сканеров — и при новой установке сам же останавливается, увидев любой
из этих следов. Здесь — как их убрать. Файлы не удаляются, а переезжают в /opt/bobr-old-<время>."""

PATHS = ('/opt/nuvrion-node', '/usr/local/lib/nuvrion-pokehabitat', '/var/lib/nuvrion-pokehabitat', '/etc/nuvrion-pokehabitat.env', '/var/www/decoy',
         '/etc/systemd/system/nuvrion-decoy.service', '/etc/systemd/system/nuvrion-acme-cleanup.service', '/etc/systemd/system/nuvrion-pokehabitat.service',
         '/usr/local/bin/nuvrion-traffic-control', '/usr/local/bin/ntc', '/var/lib/nuvrion-traffic-control',
         '/etc/systemd/system/nuvrion-traffic-control*')

# Функция оболочки bn_sweep: убрать следы, напечатать BN_SWEPT <что нашлось>. Ноду не проверяет — это делает вызывающий.
SWEEP = (
    'bn_sweep() { old=/opt/bobr-old-$(date +%Y%m%d-%H%M%S); hit=; '
    'for u in nuvrion-decoy nuvrion-pokehabitat nuvrion-acme-cleanup; do systemctl disable --now "$u" >/dev/null 2>&1; done; '
    'if [ -x /usr/local/bin/nuvrion-traffic-control ]; then timeout 60 /usr/local/bin/nuvrion-traffic-control uninstall --yes </dev/null >/dev/null 2>&1; fi; '
    'for f in /etc/systemd/system/nuvrion-traffic-control*; do [ -e "$f" ] && systemctl disable --now "$(basename "$f")" >/dev/null 2>&1; done; '
    'nft list table inet nuvrion_tc >/dev/null 2>&1 && nft delete table inet nuvrion_tc >/dev/null 2>&1; '
    f'for p in {" ".join(PATHS)}; do if [ -e "$p" ] || [ -L "$p" ]; then mkdir -p -m 700 "$old"; '
    'mv "$p" "$old/$(echo "${p#/}" | tr / _)" && hit="$hit $p"; fi; done; '
    'if id nuvrion-game >/dev/null 2>&1; then pkill -u nuvrion-game >/dev/null 2>&1; sleep 1; userdel nuvrion-game >/dev/null 2>&1 && hit="$hit nuvrion-game"; fi; '
    # nginx установщик ставит сам и запрещает ему запускаться (mask): такой nginx — его, а не чей-то работающий сайт
    'if [ -n "$hit" ] && command -v nginx >/dev/null 2>&1 && [ "$(readlink /etc/systemd/system/nginx.service)" = /dev/null ] '
    '&& ! ss -Hltn "( sport = :80 or sport = :443 )" | grep -q .; then '
    'DEBIAN_FRONTEND=noninteractive apt-get purge -y -q "nginx*" "libnginx-mod-*" >/dev/null 2>&1; hit="$hit nginx"; fi; '
    'command -v nginx >/dev/null 2>&1 || systemctl unmask nginx >/dev/null 2>&1; '
    'systemctl daemon-reload; [ -n "$hit" ] && echo "BN_SWEPT$hit"; true; }; ')

# Перед новой установкой: только если ноды на сервере точно нет — ни каталога, ни контейнера
BEFORE_INSTALL = (': BN_SWEEP; set +e; ' + SWEEP
                  + 'if [ ! -e /opt/remnanode ] && ! docker inspect remnanode >/dev/null 2>&1; then bn_sweep; fi; true')


def found(out: str) -> list[str]:
    line = next((x for x in out.splitlines() if x.startswith('BN_SWEPT')), '')
    return line.split()[1:]

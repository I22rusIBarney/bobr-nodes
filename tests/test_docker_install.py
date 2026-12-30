"""Docker на свежем сервере: занятый apt, неудачная загрузка скрипта, понятная причина. Команды выполняются по-настоящему,
а apt-get, curl и docker — подставные."""
import os
import shutil
import subprocess

from bot import engine
from bot.runner import buys_again


def go(tmp_path, apt: str, curl: str = 'exit 6'):
    b = tmp_path / 'bin'
    b.mkdir()
    for n in ('bash', 'sh', 'grep', 'tail', 'cat', 'awk', 'ps', 'stat', 'printf', 'chmod', 'touch', 'ls', 'wc', 'date', 'timeout'):
        os.symlink(shutil.which(n), b / n)
    docker = '#!/bin/sh\\necho ok\\n'
    for name, body in {'apt-get': f'S={tmp_path}; echo "$*" >> $S/apt.log; mk() {{ printf "{docker}" > $S/bin/docker; chmod +x $S/bin/docker; }}; {apt}',
                       'curl': curl.replace('@S', str(tmp_path)), 'dpkg': 'exit 0', 'systemctl': 'exit 0', 'pgrep': 'exit 1', 'sleep': 'exit 0'}.items():
        (b / name).write_text('#!/bin/sh\n' + body + '\n')
        (b / name).chmod(0o755)
    cmd = 'busy() { return 1; }; waitapt() { :; }; ' + engine.docker_cmd('XX_NODOCKER').replace('/tmp/bn-', f'{tmp_path}/bn-') + 'echo GO_ON'
    return subprocess.run([shutil.which('bash'), '-c', cmd], capture_output=True, text=True, env={'PATH': str(b)}, timeout=60).stdout


def test_falls_back_to_system_package_when_download_fails(tmp_path):
    out = go(tmp_path, 'case "$*" in *docker.io*) mk;; esac')
    assert 'GO_ON' in out and 'XX_NODOCKER' not in out


def test_official_script_is_used_when_downloaded(tmp_path):
    out = go(tmp_path, 'exit 1', 'while [ $# -gt 0 ]; do [ "$1" = -o ] && O=$2; shift; done; '
                                 'printf "printf \'#!/bin/sh\\n\' > @S/bin/docker; chmod +x @S/bin/docker\\n" > $O')
    assert 'GO_ON' in out


def test_retries_while_apt_is_locked(tmp_path):
    out = go(tmp_path, 'case "$*" in *docker.io*) echo x >> $S/n; [ $(cat $S/n | wc -l) -ge 4 ] && mk && exit 0;; esac; echo "E: Could not get lock"; exit 100')
    assert 'GO_ON' in out and 'XX_NODOCKER' not in out


def test_says_why_after_three_tries(tmp_path):
    out = go(tmp_path, 'echo "E: Could not get lock /var/lib/dpkg/lock-frontend. It is held by process 812 (unattended-upgr)" >&2; exit 100')
    assert 'GO_ON' not in out
    why = engine.docker_fail(out, 'XX_NODOCKER')
    assert 'held by process 812' in why and 'через несколько минут' in why
    assert 'место' in engine.docker_fail('XX_NODOCKER\nE: write error - No space left on device', 'XX_NODOCKER')


def test_retry_of_own_server_buys_nothing():
    assert not buys_again({'own': True, 'ip': '203.0.113.9'}) and not buys_again({'server_id': 5}) and not buys_again({'kind': 'node'})
    assert buys_again({'location': 'nl'})

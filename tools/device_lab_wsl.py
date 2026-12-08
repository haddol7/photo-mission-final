"""Local-only device lab supervisor. Invoked in the project's WSL virtualenv."""
import argparse
import asyncio
import fcntl
import hashlib
import ipaddress
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
LAB = hashlib.sha256(str(ROOT).encode()).hexdigest()[:10]
STATE = Path.home() / '.local/state/photo-mission-lab' / LAB
PRIVATE_TURN = Path.home() / '.local/share/photo-mission/usb-runtime/root'
ROLES = ('service', 'relay', 'edge')
API_PORT, TURN_PORT = 8183, 3479
API = f'http://127.0.0.1:{API_PORT}/api/v1/'
WIFI_IP = None
HTTPS_PORT = 18443


def configure_wifi(address, port):
    """Use separate units, ports, keys, DB and outgoing queue from the existing USB lab."""
    global LAB, STATE, API_PORT, TURN_PORT, API, WIFI_IP, HTTPS_PORT
    ip = ipaddress.IPv4Address(address)
    networks = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')
    if not any(ip in ipaddress.IPv4Network(net) for net in networks):
        raise ValueError('Wi-Fi 테스트에는 공유기의 사설 IPv4 주소를 지정해 주세요.')
    if not 1024 <= port <= 65535:
        raise ValueError('Wi-Fi HTTPS 포트를 확인해 주세요.')
    WIFI_IP, HTTPS_PORT = str(ip), port
    LAB += '-wifi'
    STATE = STATE.parent / LAB
    API_PORT, TURN_PORT = 8184, 3480
    API = f'http://127.0.0.1:{API_PORT}/api/v1/'


def unit(role):
    return f'photo-mission-{LAB}-{role}.service'


def run(*args, **options):
    return subprocess.run(args, check=True, text=True, **options)


def state(role):
    result = subprocess.run(['systemctl', '--user', 'is-active', unit(role)],
                            text=True, capture_output=True)
    return result.stdout.strip() or 'unknown'


def private_file(name, content):
    with NamedTemporaryFile('w', dir=STATE, delete=False) as tmp:
        tmp.write(content)
    os.replace(tmp.name, STATE / name)


def secret(name):
    path = STATE / name
    if not path.exists():
        private_file(name, secrets.token_urlsafe(32))
    return path.read_text().strip()


def host_ip():
    route = json.loads(run('ip', '-j', '-4', 'route', 'get', '192.0.2.1',
                           capture_output=True).stdout)
    return route[0]['prefsrc']


def launch(role, command, directory, env=None):
    args = ['systemd-run', '--user', '--collect', '--service-type=exec',
            '--unit', unit(role), '--working-directory', str(directory),
            '--property=UMask=0077']
    # Secret values reside in a mode-0600 EnvironmentFile, never in argv.
    if env:
        private_file(role + '.env', ''.join(f'{key}={value}\n' for key,value in env.items()))
        args.append('--property=EnvironmentFile=' + str(STATE / (role + '.env')))
    run(*args, '--', *map(str, command))


def health():
    request = urllib.request.Request(API + 'edge/pending/', headers={
        'Authorization': 'Bearer ' + secret('edge.key')})
    with urllib.request.urlopen(request, timeout=2) as response:
        if not isinstance(json.load(response), list):
            raise RuntimeError('Unexpected response from the local mission API')


def wait_for(check, role, seconds=12):
    deadline = time.monotonic() + seconds
    while True:
        try:
            check()
            return
        except (OSError, ValueError, RuntimeError):
            if time.monotonic() >= deadline or state(role) != 'active':
                raise
            time.sleep(.3)


def tcp(port):
    with socket.create_connection(('127.0.0.1', port), timeout=1):
        pass


async def relay_probe():
    """Authenticate on TCP and echo unpredictable bytes through the UDP relay."""
    from aioice.turn import create_turn_endpoint
    loop = asyncio.get_running_loop()
    received = loop.create_future()
    payload = secrets.token_bytes(24)

    class Echo(asyncio.DatagramProtocol):
        def connection_made(self, transport):
            self.transport = transport
        def datagram_received(self, data, addr):
            if data == payload:
                self.transport.sendto(data, addr)

    class Receiver(asyncio.DatagramProtocol):
        def datagram_received(self, data, addr):
            if data == payload and not received.done():
                received.set_result(True)

    peer, _ = await loop.create_datagram_endpoint(Echo, local_addr=(host_ip(), 0))
    try:
        username, password = 'mission', secret('turn.key')
        if WIFI_IP:
            sys.path.insert(0, str(ROOT / 'Service_System'))
            from missions.turn import relay_server
            credentials = relay_server('', password, 'probe')
            username, password = credentials['username'], credentials['credential']
        relay, _ = await create_turn_endpoint(Receiver, ('127.0.0.1', TURN_PORT),
            username, password, transport='tcp')
        try:
            relay.sendto(payload, peer.get_extra_info('sockname'))
            await asyncio.wait_for(received, 6)
        finally:
            relay.close()
            await asyncio.sleep(.1)
    finally:
        peer.close()


def start(role):
    active = state(role) == 'active'
    if role == 'service':
        origin = f'https://{WIFI_IP}:{HTTPS_PORT}'
        if active and WIFI_IP and (STATE / 'origin').read_text().strip() != origin:
            raise RuntimeError('Wi-Fi 주소가 바뀌었습니다. Wi-Fi 테스트를 다시 시작해 주세요 (restart).')
        if not active:
            config = {'DJANGO_DEBUG':'true', 'MISSION_EDGE_TOKEN':secret('edge.key'),
                      'DJANGO_SECRET_KEY':secret('django.key'), 'DJANGO_DB_PATH':str(STATE/'missions.sqlite3')}
            directory = ROOT / 'Service_System'
            options = []
            if WIFI_IP:
                config.update({
                    'DJANGO_SETTINGS_MODULE':'photomission.wifi_lab_settings',
                    'DJANGO_DEBUG':'false', 'DJANGO_ALLOWED_HOSTS':'127.0.0.1,' + WIFI_IP,
                    'DJANGO_CSRF_TRUSTED_ORIGINS':origin,
                    'MISSION_WIFI_TURN_URL':f'turn:{WIFI_IP}:{TURN_PORT}?transport=tcp',
                    'MISSION_WIFI_TURN_SECRET':secret('turn.key'),
                })
                # --insecure enables staticfiles with DEBUG=False. It does not change TLS.
                options.append('--insecure')
                private_file('origin', origin)
                tailnet_file = ROOT.parent / '.local' / 'lab-tailnet-host'
                if tailnet_file.is_file():
                    host = tailnet_file.read_text().strip()
                    if not host.endswith('.ts.net') or not all(
                        part and part.replace('-', '').isascii() and part.replace('-', '').isalnum()
                        for part in host.split('.')
                    ):
                        raise ValueError('유효한 Tailscale 호스트 이름을 입력하세요.')
                    config['DJANGO_ALLOWED_HOSTS'] += ',' + host
                    config['DJANGO_CSRF_TRUSTED_ORIGINS'] += ',https://' + host
            run(sys.executable, 'manage.py', 'migrate', '--noinput', cwd=directory,
                env=dict(os.environ, **config))
            launch(role, [sys.executable, '-u', 'manage.py', 'runserver',
                          f'127.0.0.1:{API_PORT}', '--noreload', *options], directory, config)
        wait_for(health, role)
    elif role == 'relay':
        if not active:
            binary = shutil.which('turnserver') or str(PRIVATE_TURN / 'usr/bin/turnserver')
            if not Path(binary).is_file():
                raise RuntimeError('WSL coturn 실행 파일을 찾을 수 없습니다.')
            ip = host_ip()
            auth = ['lt-cred-mech','user=mission:'+secret('turn.key')]
            port_range = ['min-port=49730','max-port=49759']
            if WIFI_IP:
                auth = ['use-auth-secret','static-auth-secret='+secret('turn.key')]
                port_range = ['min-port=49760','max-port=49789']
            private_file('turn.conf','\n'.join([
                f'listening-port={TURN_PORT}', 'listening-ip=127.0.0.1', 'relay-ip='+ip,
                'no-udp','no-tls','no-dtls','no-cli','no-tcp-relay','fingerprint',
                *auth,'realm=photo-mission.local',
                'denied-peer-ip=0.0.0.0-255.255.255.255','denied-peer-ip=::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff',
                'allowed-peer-ip='+ip,*port_range,'total-quota=12',
                'relay-threads=1','no-multicast-peers','log-file=stdout',
                'pidfile='+str(STATE/'turn.pid'),'userdb='+str(STATE/'turn.sqlite3')])+'\n')
            env = {'LD_LIBRARY_PATH': str(PRIVATE_TURN/'usr/lib/x86_64-linux-gnu')} if binary.startswith(str(PRIVATE_TURN)+'/') else None
            launch(role,[binary,'-c',STATE/'turn.conf'],STATE,env)
        wait_for(lambda:tcp(TURN_PORT),role)
    elif role == 'edge':
        if state('service') != 'active':
            raise RuntimeError('Django 서버를 먼저 시작하세요.')
        health()
        if not active:
            launch(role,[sys.executable,'-u','main.py'],ROOT/'Edge_System',{
                'MISSION_API_URL':API, 'EDGE_API_KEY':secret('edge.key'),
                'EDGE_ICE_URLS':'','EDGE_POLL_SECONDS':'1','EDGE_STATE_DIR':str(STATE/'queue')})
        def ready():
            invocation=run('systemctl','--user','show','-p','InvocationID','--value',unit(role),capture_output=True).stdout.strip()
            lines=subprocess.run(['journalctl','--user','_SYSTEMD_INVOCATION_ID='+invocation,
                      '--no-pager','-o','cat','-g','Mission Edge ready'],text=True,capture_output=True).stdout
            if 'Mission Edge ready' not in lines:
                raise RuntimeError('엣지 모델 준비 중이거나 실패했습니다. 실행 로그를 확인하세요.')
        wait_for(ready,role,90)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['start','restart','stop','status','logs','profile','probe'])
    parser.add_argument('role',nargs='?',choices=(*ROLES,'all'),default='all')
    parser.add_argument('--wifi-ip', help='Windows LAN IPv4; selects the isolated iPhone Wi-Fi lab')
    parser.add_argument('--https-port', type=int, default=18443)
    args=parser.parse_args()
    if args.wifi_ip:
        if args.action == 'profile':
            parser.error('Wi-Fi relay credentials are issued only to an authenticated camera page.')
        configure_wifi(args.wifi_ip, args.https_port)
    os.umask(0o077)
    STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (STATE/'manage.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        roles = ROLES if args.role=='all' else (args.role,)
        if args.action in ('restart','stop'):
            for role in reversed(roles):
                if state(role) in ('active','activating','failed'):
                    run('systemctl','--user','stop',unit(role))
        if args.action in ('start','restart'):
            for role in roles:
                start(role)
        if args.action == 'logs':
            run('journalctl','--user','--no-pager','-n','45','-o','short-iso',
                *[part for role in roles for part in ('-u',unit(role))])
        elif args.action=='probe':
            health()
            asyncio.run(asyncio.wait_for(relay_probe(),12))
            print('WSL Django 엣지 키 인증 및 TURN/TCP 경유 UDP 왕복 성공')
        elif args.action=='profile':
            # Private pipe to adb run-as, never displayed by the GUI.
            print(secret('turn.key'))
        else:
            print('  |  '.join(role+'='+state(role) for role in ROLES))


if __name__=='__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError) as error:
        print(str(error),file=sys.stderr)
        sys.exit(1)

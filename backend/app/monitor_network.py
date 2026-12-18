"""Public HTTPS transport for browser resources, with DNS-pinned connections.

The loopback proxy forwards TLS bytes without decrypting or recording content.
Every tunnel resolves and connects to a checked public IP, including redirects
and resources discovered after navigation. No platform dependencies are guessed.
"""
import ipaddress
import os
import select
import socket
import socketserver
import threading
import time
from collections import Counter
from urllib.parse import urlsplit

import httpx


def _public_ip(value):
    address = ipaddress.ip_address(value)
    return address.is_global and not address.is_multicast and not address.is_reserved


def public_address(host):
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    if not addresses or any(not _public_ip(address) for address in addresses):
        raise ValueError('non_public_dns_answer')
    return str(next((address for address in addresses if address.version == 4), addresses[0]))


def https_host(url):
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if (parsed.scheme != 'https' or not host or parsed.port not in (None, 443)
                or parsed.username is not None or parsed.password is not None):
            return None
        # Reject literal local addresses before DNS; public_address also checks
        # every DNS answer, and the proxy connects to its returned literal IP.
        try:
            if not _public_ip(host):
                return None
        except ValueError:
            if host.lower() == 'localhost' or host.lower().endswith(('.localhost', '.local')):
                return None
        return host.lower()
    except ValueError:
        return None


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = False
    request_queue_size = 64


class _Tunnel(socketserver.BaseRequestHandler):
    def handle(self):
        policy = self.server.policy
        upstream = None
        with policy.lock:
            if policy.stopping or len(policy.sockets) >= 256:
                return
            policy.sockets.add(self.request)
        try:
            self.request.settimeout(10)
            header = b''
            header_deadline = time.monotonic() + 10
            while b'\r\n\r\n' not in header:
                if time.monotonic() >= header_deadline:
                    return
                part = self.request.recv(1)
                if not part or len(header) >= 16384:
                    return
                header += part
            first = header.split(b'\r\n', 1)[0].decode('ascii')
            method, authority, version = first.split(' ')
            if method != 'CONNECT' or version not in ('HTTP/1.0', 'HTTP/1.1'):
                raise ValueError('unsupported_method')
            if any(c in authority for c in '/?#@\\') or any(ord(c) <= 32 for c in authority):
                raise ValueError('invalid_authority')
            parsed = urlsplit('https://' + authority)
            host = https_host('https://' + authority)
            if not host or parsed.port != 443:
                raise ValueError('invalid_destination')
            address = policy.resolve(host)
            if not _public_ip(address):
                raise ValueError('non_public_address')
            upstream = socket.create_connection((address, 443), timeout=10)
            with policy.lock:
                if policy.stopping:
                    return
                policy.sockets.add(upstream)
                policy.counts['connected'] += 1
            self.request.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            self.request.settimeout(10)
            upstream.settimeout(10)
            idle = time.monotonic() + 90
            while not policy.stopping and time.monotonic() < idle:
                readable, _, _ = select.select([self.request, upstream], [], [], 0.5)
                for source in readable:
                    data = source.recv(65536)
                    if not data:
                        return
                    target = upstream if source is self.request else self.request
                    target.sendall(data)
                    idle = time.monotonic() + 90
        except Exception as error:
            with policy.lock:
                policy.counts['rejected_or_failed_connections'] += 1
                if isinstance(error, (TimeoutError, socket.timeout)):
                    policy.counts['connection_timeouts'] += 1
            try:
                if upstream is None:
                    self.request.sendall(b'HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n')
            except OSError:
                pass
        finally:
            for connection in (upstream, self.request):
                if connection is not None:
                    with policy.lock:
                        policy.sockets.discard(connection)
                    connection.close()


class BrowserNetwork:
    def __init__(self, platform):
        self.platform = platform
        self.lock = threading.Lock()
        self.sockets = set()
        self.counts = Counter()
        self.stopping = False
        # Reddit's system DNS has returned an unrelated address in deployment.
        # Resolve through verified HTTPS; the tunnel still pins a public IP and
        # Chrome still verifies Reddit's TLS certificate and access controls.
        self.resolver = os.environ.get('SKILL_FORGE_REDDIT_DNS_RESOLVER', 'cloudflare') if platform == 'reddit' else 'system'
        if self.resolver not in ('system', 'cloudflare'):
            raise ValueError('Unsupported Reddit DNS resolver')
        self.dns_cache = {}
        self.dns_lock = threading.Lock()
        self.dns_client = None

    def resolve(self, host):
        if self.resolver == 'system':
            return public_address(host)
        # Never send local names or literal private addresses to a resolver.
        if https_host('https://' + host) is None:
            raise ValueError('invalid_dns_host')
        with self.dns_lock:
            cached = self.dns_cache.get(host)
            if cached and cached[0] > time.monotonic():
                return cached[1]
            try:
                if self.dns_client is None:
                    self.dns_client = httpx.Client(timeout=8, trust_env=False)
                response = self.dns_client.get('https://cloudflare-dns.com/dns-query',
                    params={'name': host, 'type': 'A'}, headers={'Accept': 'application/dns-json'})
                response.raise_for_status()
                data = response.json()
                answers = [item for item in data.get('Answer', []) if item.get('type') == 1]
                if data.get('Status') != 0 or not answers or any(not _public_ip(item['data']) for item in answers):
                    raise ValueError('non_public_or_missing_dns_answer')
                address = answers[0]['data']
                ttl = max(1, min(300, int(min(item.get('TTL', 60) for item in answers))))
                self.dns_cache[host] = (time.monotonic() + ttl, address)
                return address
            except Exception:
                with self.lock:
                    self.counts['dns_failures'] += 1
                raise ValueError('encrypted_dns_failed') from None

    def __enter__(self):
        self.server = _Server(('127.0.0.1', 0), _Tunnel)
        self.server.policy = self
        self.thread = threading.Thread(target=self.server.serve_forever,
            kwargs={'poll_interval': 0.1}, daemon=True, name='monitor-public-https')
        self.thread.start()
        return self

    def launch_options(self):
        return {
            'proxy': {'server': f'http://127.0.0.1:{self.server.server_address[1]}', 'bypass': '<-loopback>'},
            'args': ['--disable-quic', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'],
        }

    def guard(self, route):
        request = route.request
        host = https_host(request.url)
        allowed = host is not None
        if allowed and request.is_navigation_request() and request.frame.parent_frame is None:
            allowed = host in (self.platform + '.com', 'www.' + self.platform + '.com')
        if not allowed:
            with self.lock:
                self.counts['blocked_requests'] += 1
        route.continue_() if allowed else route.abort()

    def public_info(self):
        with self.lock:
            return {'policy': 'public-https-pinned-v1',
                    **({'dns_resolver': self.resolver} if self.platform == 'reddit' else {}), **self.counts}

    def __exit__(self, *exc):
        with self.lock:
            self.stopping = True
            connections = list(self.sockets)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        with self.dns_lock:
            if self.dns_client is not None:
                self.dns_client.close()

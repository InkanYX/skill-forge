"""Transport tests: dependencies load without allowing private network access."""
import socket
from unittest.mock import MagicMock

import pytest

from app import monitor_network as network


@pytest.mark.parametrize('url', [
    'http://www.walmart.com/', 'https://127.0.0.1/', 'https://[::1]/',
    'https://169.254.169.254/', 'https://10.0.0.1/', 'https://192.168.1.1/',
    'https://[fc00::1]/', 'https://localhost/', 'https://test.local/',
    'https://user:password@www.walmart.com/', 'https://www.walmart.com:8443/',
    'https://www.walmart.com:bad/',
    'https://224.0.0.1/', 'https://[ff02::1]/',
])
def test_rejects_unsafe_resource_urls(url):
    assert network.https_host(url) is None


def route_for(url, main=False):
    route = MagicMock()
    route.request.url = url
    route.request.is_navigation_request.return_value = True
    route.request.frame.parent_frame = None if main else object()
    return route


@pytest.mark.parametrize('host', [
    'b.www.walmart.com', 'client.px-cloud.net', 'js.px-cloud.net',
    'collector-pxu6b0qd2s.px-client.net', 'crcldu.com', 'js.crcldu.com',
    'i5.wal.co', 'fonts.googleapis.com', 'new-public-dependency.example',
])
def test_dependencies_are_not_limited_to_initial_domain_list(host):
    policy = network.BrowserNetwork('walmart')
    route = route_for('https://' + host + '/asset')
    policy.guard(route)
    route.continue_.assert_called_once()
    route.abort.assert_not_called()


def test_external_top_level_navigation_is_blocked_but_platform_allowed():
    policy = network.BrowserNetwork('walmart')
    external = route_for('https://external.example/', main=True)
    policy.guard(external)
    external.abort.assert_called_once()
    own = route_for('https://www.walmart.com/brand/test/1', main=True)
    policy.guard(own)
    own.continue_.assert_called_once()
    assert policy.public_info()['blocked_requests'] == 1


def request_tunnel(policy, authority, method='CONNECT'):
    connection = socket.socket()
    connection.settimeout(3)
    connection.connect(policy.server.server_address)
    connection.sendall(f'{method} {authority} HTTP/1.1\r\nHost: ignored\r\n\r\n'.encode())
    result = b''
    while b'\r\n\r\n' not in result:
        part = connection.recv(1024)
        if not part:
            break
        result += part
    return connection, result


@pytest.mark.parametrize('authority,method', [
    ('127.0.0.1:443', 'CONNECT'), ('[::1]:443', 'CONNECT'),
    ('169.254.169.254:443', 'CONNECT'), ('metadata.local:443', 'CONNECT'),
    ('good.example:80', 'CONNECT'), ('good.example', 'CONNECT'),
    ('user:password@good.example:443', 'CONNECT'),
    ('good.example:443/path', 'CONNECT'), ('good.example:443', 'GET'),
])
def test_proxy_itself_blocks_invalid_destinations(monkeypatch, authority, method):
    connect = MagicMock(side_effect=AssertionError('must not connect'))
    monkeypatch.setattr(network.socket, 'create_connection', connect)
    with network.BrowserNetwork('walmart') as policy:
        client, response = request_tunnel(policy, authority, method)
        client.close()
        assert b'403 Forbidden' in response
    connect.assert_not_called()


@pytest.mark.parametrize('address', ['127.0.0.1', '10.1.2.3', '169.254.169.254', '::1'])
def test_private_dns_answers_never_connect(monkeypatch, address):
    monkeypatch.setattr(network, 'public_address', lambda host: address)
    connect = MagicMock(side_effect=AssertionError('must not connect'))
    monkeypatch.setattr(network.socket, 'create_connection', connect)
    with network.BrowserNetwork('walmart') as policy:
        client, response = request_tunnel(policy, 'public-looking.example:443')
        client.close()
        assert b'403 Forbidden' in response
    connect.assert_not_called()


def test_mixed_public_private_dns_records_are_rejected(monkeypatch):
    monkeypatch.setattr(network.socket, 'getaddrinfo', lambda *args, **kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.1', 443)),
    ])
    with network.BrowserNetwork('walmart') as policy:
        client, response = request_tunnel(policy, 'mixed.example:443')
        client.close()
        assert b'403 Forbidden' in response


def test_tunnel_uses_validated_ip_preserves_bytes_and_closes(monkeypatch):
    resolves = []
    connected = []
    peer, upstream = socket.socketpair()
    def resolve(host):
        resolves.append(host)
        return '8.8.8.8'
    def connect(target, **kwargs):
        connected.append(target)
        return upstream
    monkeypatch.setattr(network, 'public_address', resolve)
    monkeypatch.setattr(network.socket, 'create_connection', connect)
    with network.BrowserNetwork('walmart') as policy:
        options = policy.launch_options()
        assert options['proxy']['bypass'] == '<-loopback>'
        assert '--disable-quic' in options['args']
        client, response = request_tunnel(policy, 'resource.example:443')
        assert b'200 Connection Established' in response
        payload = b'\x16\x03\x01\x00\x05hello'
        client.sendall(payload)
        peer.settimeout(3)
        assert peer.recv(1024) == payload
        peer.sendall(b'reply')
        assert client.recv(1024) == b'reply'
        assert resolves == ['resource.example']
        assert connected == [('8.8.8.8', 443)]
        assert policy.public_info() == {'policy': 'public-https-pinned-v1', 'connected': 1}
    assert not policy.thread.is_alive()
    assert client.recv(1024) == b''
    client.close()
    peer.close()


def test_reddit_encrypted_dns_avoids_bad_system_answer_and_caches(monkeypatch):
    monkeypatch.delenv('SKILL_FORGE_REDDIT_DNS_RESOLVER', raising=False)
    system = MagicMock(side_effect=AssertionError('must not use polluted system DNS'))
    monkeypatch.setattr(network, 'public_address', system)
    client = MagicMock()
    client.get.return_value.json.return_value = {'Status': 0, 'Answer': [
        {'type': 1, 'data': '151.101.1.140', 'TTL': 60}]}
    monkeypatch.setattr(network.httpx, 'Client', lambda **kwargs: client)
    with network.BrowserNetwork('reddit') as policy:
        assert policy.resolve('www.reddit.com') == '151.101.1.140'
        assert policy.resolve('www.reddit.com') == '151.101.1.140'
        assert policy.public_info()['dns_resolver'] == 'cloudflare'
    client.get.assert_called_once()
    client.close.assert_called_once()
    system.assert_not_called()


@pytest.mark.parametrize('answers', [[], [{'type': 1, 'data': '127.0.0.1'}],
    [{'type': 1, 'data': '151.101.1.140'}, {'type': 1, 'data': '10.0.0.1'}]])
def test_reddit_encrypted_dns_rejects_missing_or_private_answers(monkeypatch, answers):
    monkeypatch.delenv('SKILL_FORGE_REDDIT_DNS_RESOLVER', raising=False)
    client = MagicMock()
    client.get.return_value.json.return_value = {'Status': 0, 'Answer': answers}
    monkeypatch.setattr(network.httpx, 'Client', lambda **kwargs: client)
    with network.BrowserNetwork('reddit') as policy:
        with pytest.raises(ValueError, match='encrypted_dns_failed'):
            policy.resolve('www.reddit.com')
        assert policy.public_info()['dns_failures'] == 1


def test_reddit_system_dns_is_explicit_opt_out(monkeypatch):
    monkeypatch.setenv('SKILL_FORGE_REDDIT_DNS_RESOLVER', 'system')
    resolve = MagicMock(return_value='151.101.1.140')
    monkeypatch.setattr(network, 'public_address', resolve)
    assert network.BrowserNetwork('reddit').resolve('www.reddit.com') == '151.101.1.140'
    resolve.assert_called_once_with('www.reddit.com')

"""Shared, server-only SellerSprite credentials and bounded Streamable HTTP MCP."""
import json
import os
import re
import time
import math
from threading import Lock
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from contextlib import AbstractContextManager
from pathlib import Path

import httpx
from dotenv import dotenv_values

ENDPOINT = 'https://mcp.sellersprite.com/v2/mcp'
# Keep stored reports and frontend tool identifiers stable; only translate at
# the RPC boundary to the names advertised by SellerSprite's tools/list.
RPC_TOOL_NAMES = {
    'asin.detail': 'asin_detail',
    'asin.content.list': 'asin_content_list',
    'asin.review.list': 'asin_review_list',
}
ALLOWED_TOOLS = frozenset(RPC_TOOL_NAMES)
MAX_RESPONSE_BYTES = 6 * 1024 * 1024
REVIEW_CONTRACT = 2


def review_arguments(asin, marketplace, stars, size):
    return {'marketplace': marketplace, 'asin': asin, 'star': stars, 'page': 1,
            'size': size, 'sortField': 'LIKES', 'sortOrder': 'DESC'}


def business_error(value, tool):
    """Classify errors without persisting provider bodies, URLs or credentials."""
    text = json.dumps(value, ensure_ascii=False).lower()
    auth = any(term in text for term in ('unauthorized', 'forbidden', 'permission', '鉴权', '权限'))
    if auth:
        kind, message = 'permission', '卖家精灵评论或数据查询权限被拒绝，请管理员检查公共密钥的工具权限。'
    elif any(term in text for term in ('quota', 'insufficient', '余额不足', '额度不足', '配额')):
        kind, message = 'quota', '卖家精灵查询额度不足或受配额限制，请管理员检查服务商额度。'
    elif any(term in text for term in ('invalid', 'validation', 'unrecognized', 'unknown key', 'additional propert', '参数', '不支持的字段')):
        kind, message = 'arguments', '卖家精灵查询参数不符合当前接口要求，请更新接口适配。'
    else:
        kind, message = 'provider', '卖家精灵业务查询失败，请核对查询条件和服务商状态；未自动重发。'
    return ResearchError(message, auth=auth, diagnostic={'phase': 'query', 'error_type': kind, 'tool': tool})


class ResearchError(Exception):
    def __init__(self, message, uncertain=False, auth=False, diagnostic=None):
        super().__init__(message)
        self.message, self.uncertain, self.auth = message, uncertain, auth
        self.diagnostic = diagnostic or {}


class RequestPacer:
    """Share request spacing/cooldowns across accounts in this API process."""
    def __init__(self, interval=3.0, clock=None, sleep=None):
        self.interval, self.clock, self.sleep = interval, clock or time.monotonic, sleep or time.sleep
        self.lock, self.next_request, self.cooldown = Lock(), 0.0, 0.0

    def wait(self):
        with self.lock:
            remaining = self.cooldown - self.clock()
            if remaining > 0:
                raise ResearchError('卖家精灵处于限流冷却期，本次尚未提交查询。', diagnostic={
                    'error_type': 'rate_limit', 'business_query_started': False,
                    'retry_after_seconds': math.ceil(remaining)})
            delay = self.next_request - self.clock()
            if delay > 0: self.sleep(delay)
            self.next_request = self.clock() + self.interval

    def defer(self, seconds):
        with self.lock:
            self.cooldown = max(self.cooldown, self.clock() + seconds)


_SELLERSPRITE_PACER = RequestPacer()


def retry_after_seconds(value):
    try:
        seconds = int(value)
    except (ValueError, TypeError):
        try:
            seconds = math.ceil((parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            seconds = 60
    return max(1, min(seconds, 86400))


def shared_key():
    from app.shared_credentials import stored_key
    managed = stored_key('sellersprite')
    if managed is not None:
        return managed
    # Production uses its protected deployment environment; development uses backend/.env.
    path = Path(os.environ.get('SKILL_FORGE_DEPLOYMENT_ENV') or Path(__file__).resolve().parents[1] / '.env')
    return os.environ.get('SELLERSPRITE_MCP_SECRET_KEY') or dotenv_values(path).get('SELLERSPRITE_MCP_SECRET_KEY') or ''


def service_status():
    return {'name': 'ss_mcp', 'configured': bool(shared_key()), 'shared': True,
            'transport': 'streamable_http', 'max_asins': 5, 'max_reviews': 200,
            'review_scope': 'parent', 'tools': sorted(ALLOWED_TOOLS)}


def _decode(response, expected_id=None, partial=False):
    if response.status_code in (401, 403):
        raise ResearchError('卖家精灵鉴权或权限被拒绝，请联系管理员检查公共密钥和额度。', auth=True)
    if response.status_code == 429:
        raise ResearchError('卖家精灵请求频率受限（HTTP 429），已暂停该来源，本次未自动重发。',
                            diagnostic={'error_type': 'rate_limit'})
    if 300 <= response.status_code < 400:
        raise ResearchError(f'卖家精灵服务返回异常（HTTP {response.status_code}），并非有效 MCP 结果；未自动重发。',
                            uncertain=True, diagnostic={'error_type': 'http_redirect'})
    if response.status_code >= 400:
        raise ResearchError(f'卖家精灵请求失败（HTTP {response.status_code}），未自动重发。',
                            uncertain=response.status_code >= 500)
    if 'text/event-stream' not in response.headers.get('content-type', ''):
        return response.json()
    for event in response.text.replace('\r\n', '\n').split('\n\n'):
        data = '\n'.join(line[5:].lstrip() for line in event.splitlines() if line.startswith('data:'))
        if data:
            value = json.loads(data)
            if isinstance(value, dict) and ('result' in value or 'error' in value) and (expected_id is None or _matches_id(value, expected_id)):
                return value
    if partial:
        return None
    raise ResearchError('卖家精灵未返回匹配的 MCP 结果；未自动重发。', uncertain=True,
                        diagnostic={'error_type': 'rpc_response_mismatch', 'transport': 'sse'})


def _matches_id(value, expected_id):
    # JSON booleans/floats must not match our integer request identifiers.
    return type(value.get('id')) is type(expected_id) and value.get('id') == expected_id


def _response_shape(value):
    """Persist structure only, never arbitrary provider values or response IDs."""
    return {'response_type': type(value).__name__,
            'response_id_type': type(value.get('id')).__name__ if isinstance(value, dict) else 'absent',
            'response_fields': [key for key in ('id', 'jsonrpc', 'result', 'error', 'method', 'code', 'message')
                                if isinstance(value, dict) and key in value]}


def _http_diagnostic(response, body, headers):
    """Keep a bounded, redacted gateway explanation, never redirect credentials."""
    details = {'location_present': bool(response.headers.get('location'))}
    try:
        value = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return details
    if not isinstance(value, dict): return details
    if type(value.get('code')) is int: details['provider_code'] = value['code']
    message = value.get('message')
    if not isinstance(message, str): return details
    for secret in headers.values():
        if secret: message = message.replace(secret, '[redacted]')
    message = re.sub(r'https?://[^\s"<>]+', '[url]', message)
    message = re.sub(r'(?i)((?:secret[-_]key|api[-_]key|access[-_]token|authorization)[\s"\x27:=]+)[^\s"\x27&,<>]+', r'\1[redacted]', message)
    message = re.sub(r'[A-Za-z0-9_=-]{24,}', '[redacted]', message)
    details['provider_message'] = message[:240]
    return details


class SellerSpriteClient(AbstractContextManager):
    endpoint = ENDPOINT
    allowed_tools = ALLOWED_TOOLS
    rpc_tool_names = RPC_TOOL_NAMES
    def __init__(self, key=None, transport=None):
        key = key if key is not None else shared_key()
        if not key:
            raise ResearchError('管理员尚未配置公共卖家精灵 MCP。')
        self.headers = {'secret-key': key, 'Accept': 'application/json, text/event-stream'}
        self.client = httpx.Client(timeout=httpx.Timeout(150, connect=15), follow_redirects=False, transport=transport)
        self.sequence = 0
        # Mock transports remain immediate. Xiyou has an independent service.
        self.pacer = _SELLERSPRITE_PACER if transport is None and self.endpoint == ENDPOINT else None

    def _post(self, payload, notification=False):
        started = time.monotonic()
        business = payload['method'] == 'tools/call'
        phase = 'query' if business else 'initialize' if payload['method'] == 'initialize' else 'handshake'
        status = None
        body = bytearray()
        try:
            if business and self.pacer is not None:
                self.pacer.wait()
            with self.client.stream('POST', self.endpoint, headers=self.headers, json=payload) as response:
                status = response.status_code
                if response.headers.get('mcp-session-id'):
                    self.headers['Mcp-Session-Id'] = response.headers['mcp-session-id']
                if notification and response.status_code < 400:
                    return {}
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ResearchError('卖家精灵结果超过读取上限，未重复请求。', uncertain=business)
                    # An SSE response may stay open after the matching RPC result.
                    # Stop at that result instead of waiting for the stream to close.
                    if 'text/event-stream' in response.headers.get('content-type', '') and b'\n\n' in body.replace(b'\r\n', b'\n'):
                        complete = body.replace(b'\r\n', b'\n').rsplit(b'\n\n', 1)[0]
                        candidate = _decode(httpx.Response(status, headers={'content-type': 'text/event-stream'}, content=bytes(complete) + b'\n\n'), expected_id=payload.get('id'), partial=True)
                        if candidate is not None:
                            value = candidate
                            break
                else:
                    # iter_bytes already decompresses gzip/deflate. Copying the
                    # Content-Encoding header here would decode the same bytes twice.
                    value = _decode(httpx.Response(status, headers={'content-type': response.headers.get('content-type', '')}, content=bytes(body)), expected_id=payload.get('id'))
                if not isinstance(value, dict) or not _matches_id(value, payload.get('id')):
                    raise ResearchError('卖家精灵响应未匹配本次请求，未自动重发。', uncertain=business,
                                        diagnostic={'error_type': 'rpc_response_mismatch', **_response_shape(value)})
                if ('result' in value) == ('error' in value) or ('result' in value and not isinstance(value['result'], dict)):
                    raise ResearchError('卖家精灵返回的 MCP 响应结构异常，未自动重发。', uncertain=business,
                                        diagnostic={'error_type': 'invalid_response', **_response_shape(value)})
        except ResearchError as error:
            if status == 429:
                seconds = retry_after_seconds(response.headers.get('retry-after'))
                error.diagnostic['retry_after_seconds'] = seconds
                if self.pacer is not None: self.pacer.defer(seconds)
            if status is not None and status >= 300:
                error.diagnostic.update(_http_diagnostic(response, body, self.headers))
                if 300 <= status < 400:
                    error.message += ('查询结果与费用待确认。' if business else '尚未开始业务查询。')
                    if error.diagnostic.get('provider_message'):
                        error.message += '服务说明：' + error.diagnostic['provider_message']
            error.diagnostic = {'phase': phase, 'method': payload['method'], 'business_query_started': business,
                                'http_status': status, 'elapsed_seconds': round(time.monotonic() - started, 2), **error.diagnostic}
            if not business:
                error.uncertain = False
            raise
        except (httpx.ConnectTimeout, httpx.ConnectError) as error:
            raise ResearchError('无法连接卖家精灵 MCP，请检查服务器网络、代理和证书；尚未提交本次业务查询。',
                                diagnostic={'phase': phase, 'error_type': type(error).__name__, 'http_status': status}) from None
        except httpx.DecodingError:
            raise ResearchError('卖家精灵压缩响应解析失败，未重复请求。' + ('查询结果待确认。' if business else '尚未开始业务查询。'),
                                uncertain=business, diagnostic={'phase': phase, 'error_type': 'response_decoding', 'http_status': status}) from None
        except httpx.HTTPError as error:
            message = '卖家精灵查询响应超时或连接中断；可能已扣额度，未自动重发。' if business else '卖家精灵握手响应超时或连接中断，尚未开始业务查询。'
            raise ResearchError(message, uncertain=business, diagnostic={'phase': phase, 'error_type': type(error).__name__,
                                'http_status': status, 'elapsed_seconds': round(time.monotonic() - started, 2)}) from None
        except (ValueError, KeyError):
            raise ResearchError('卖家精灵返回格式异常，未自动重发。', uncertain=business,
                                diagnostic={'phase': phase, 'error_type': 'invalid_response', 'http_status': status}) from None
        if value.get('error'):
            # Do not reflect provider bodies, URLs or credentials into project records.
            rpc_error = value['error']
            code = rpc_error.get('code') if isinstance(rpc_error, dict) else None
            code = code if type(code) is int else None
            error_text = str(rpc_error).lower()
            auth = any(term in error_text for term in ('401', '403', 'unauthorized', 'forbidden', 'permission', '鉴权', '权限'))
            if auth:
                message = '卖家精灵鉴权或权限被拒绝，请联系管理员检查公共密钥和账号权限。'
            elif any(term in error_text for term in ('unknown tool', 'tool not found', 'no such tool', '工具不存在', '未找到工具')) or code == -32601:
                message = '卖家精灵 MCP 工具名称不匹配，请联系管理员更新接口适配。'
            elif code == -32602:
                message = '卖家精灵 MCP 查询参数不符合接口要求，请检查站点、ASIN 和接口适配。'
            elif any(term in error_text for term in ('quota', 'insufficient', '余额不足', '额度不足', '配额')):
                message = '卖家精灵账号额度不足或受配额限制，请检查服务商额度。'
            else:
                message = '卖家精灵 MCP 服务返回错误；未自动重发，请联系管理员查看错误类型。'
            diagnostic = {'phase': phase, 'http_status': status, 'rpc_code': code,
                          'elapsed_seconds': round(time.monotonic() - started, 2)}
            tool = payload.get('params', {}).get('name')
            if tool in self.rpc_tool_names.values():
                diagnostic['tool'] = tool
            raise ResearchError(message, auth=auth,
                                uncertain=business and not auth and code not in (-32600, -32601, -32602),
                                diagnostic=diagnostic)
        return value.get('result', {})

    def __enter__(self):
        try:
            result = self._post({'jsonrpc': '2.0', 'id': 0, 'method': 'initialize', 'params': {
                'protocolVersion': '2025-03-26', 'capabilities': {},
                'clientInfo': {'name': 'skill-forge', 'version': '1.0'}}})
            self.headers['MCP-Protocol-Version'] = result.get('protocolVersion', '2025-03-26')
            self._post({'jsonrpc': '2.0', 'method': 'notifications/initialized'}, notification=True)
            return self
        except Exception:
            self.client.close()
            raise

    def call(self, name, arguments):
        if name not in self.allowed_tools:
            raise ResearchError('此调研工具未启用。')
        self.sequence += 1
        result = self._post({'jsonrpc': '2.0', 'id': self.sequence, 'method': 'tools/call',
                             'params': {'name': self.rpc_tool_names.get(name, name), 'arguments': arguments}})
        if result.get('isError'):
            raise business_error(result, self.rpc_tool_names.get(name, name))
        if isinstance(result.get('structuredContent'), (dict, list)):
            data = result['structuredContent']
        else:
            text = '\n'.join(item.get('text', '') for item in result.get('content', []) if item.get('type') == 'text')
            try:
                data = json.loads(text)
            except ValueError:
                raise ResearchError('卖家精灵未返回可分析的数据，未自动重试。', uncertain=True) from None
        if isinstance(data, dict) and (data.get('success') is False or data.get('code') in (401, 403, '401', '403')):
            error = business_error(data, self.rpc_tool_names.get(name, name))
            if data.get('code') in (401, 403, '401', '403'):
                error = ResearchError('卖家精灵鉴权或权限被拒绝，请检查公共密钥和工具权限。', auth=True,
                                      diagnostic={'phase': 'query', 'error_type': 'permission', 'tool': name})
            raise error
        return data

    def __exit__(self, *args):
        self.client.close()

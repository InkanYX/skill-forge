"""Read public Reddit pages in a normal browser; never solve access challenges."""
import os
import re
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit

from app.category_sources import SourceError, evidence, relevant

_browser_lock = Lock()


def allowed_resource(url):
    """Keep browser requests on Reddit and its public challenge/static providers."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ''
        roots = ('reddit.com', 'redd.it', 'redditstatic.com', 'redditmedia.com', 'hcaptcha.com',
                 'arkoselabs.com', 'funcaptcha.com')
        return (parsed.scheme == 'https' and not parsed.username and not parsed.password
                and parsed.port in (None, 443)
                and (any(host == root or host.endswith('.' + root) for root in roots)
                     or host in ('www.google.com', 'www.gstatic.com', 'www.recaptcha.net', 'challenges.cloudflare.com')))
    except ValueError:
        return False


def post_url(value):
    """Accept only canonical public Reddit post/comment links, never arbitrary URLs."""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or parsed.hostname not in ('reddit.com', 'www.reddit.com')
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            return ''
        if not re.fullmatch(r'/r/[A-Za-z0-9_]+/comments/[A-Za-z0-9]+(?:/[A-Za-z0-9_%.-]+)*(?:/)?', parsed.path):
            return ''
        # Comments are sampled from the post, with their own permalinks saved later.
        path = parsed.path.split('/comment/')[0].rstrip('/') + '/'
        return urlunsplit(('https', 'www.reddit.com', path, '', ''))
    except (ValueError, TypeError):
        return ''


def blocked_reason(text):
    value = text.casefold()
    if any(x in value for x in ('blocked by network security', 'your request has been blocked', 'too many requests')):
        return 'Reddit 已通过网络安全策略拒绝当前连接；网站明确拒绝访问，等待或清理会话无法保证恢复。本轮已停止，未自动重试。'
    if any(x in value for x in ('prove your humanity', 'verify you are human', 'complete the challenge', '确认您是真人', '验证您是真人')):
        return 'Reddit 要求人工验证。'
    return ''


POST_SCRIPT = """() => {
  const post = document.querySelector('shreddit-post[view-context="CommentsPage"]') || document.querySelector('shreddit-post');
  if (!post) return null;
  const body = post.querySelector('[slot="text-body"]');
  return {title: post.getAttribute('post-title') || post.querySelector('h1')?.innerText || '',
    text: body?.innerText || '', published_at: post.getAttribute('created-timestamp') || '',
    post_id: post.id, advertised_comments: Number(post.getAttribute('comment-count') || 0),
    comments: [...document.querySelectorAll('shreddit-comment')].map(c => {
      const own = [...c.querySelectorAll('[id$="-post-rtjson-content"], [slot="comment"]')]
        .find(e => e.closest('shreddit-comment') === c);
      const text = own?.innerText || [...c.querySelectorAll('p')]
        .filter(e => e.closest('shreddit-comment') === c).map(e => e.innerText).join('\\n');
      return {text, url: c.getAttribute('permalink') || '', published_at: c.getAttribute('created') || '',
        comment_id: c.getAttribute('thingid') || '', parent_id: c.getAttribute('parentid') || post.id,
        is_op: c.hasAttribute('is-op'), score: Number(c.getAttribute('score') || 0)};
    })};
}"""


@contextmanager
def open_reddit_page(network, directory, *, manual):
    """Restore the December 8 launch options and native browser networking."""
    from playwright.sync_api import sync_playwright

    with ExitStack() as stack:
        runtime = stack.enter_context(sync_playwright())
        options = {'headless': not manual, 'viewport': {'width': 1400, 'height': 1000}}
        channel = os.environ.get('SKILL_FORGE_REDDIT_CHANNEL', '')
        if channel not in ('', 'chromium', 'chrome', 'msedge'):
            raise ValueError('Unsupported Reddit browser channel')
        if channel in ('chrome', 'msedge'):
            options['channel'] = channel
        context = runtime.chromium.launch_persistent_context(str(directory), **options)
        stack.callback(context.close)

        def guard(route):
            if allowed_resource(route.request.url):
                route.continue_()
            else:
                route.abort()

        context.route('**/*', guard)
        # The dedicated profile belongs to this owner. Reuse its first page;
        # do not clear cookies or attach to a person's ordinary Chrome session.
        page = context.pages[0] if context.pages else context.new_page()
        page.set_default_timeout(15000)
        yield page


class RedditNativeNetwork:
    """Diagnostics only; use the browser's existing OS network configuration."""

    platform = 'reddit'

    def public_info(self):
        return {'policy': 'reddit-native-browser-v1', 'dns_resolver': 'browser',
                'forward_proxy': False, 'launch_config': '2026-12-08'}


class RedditBrowser:
    def __init__(self, directory, progress):
        self.directory, self.progress = directory, progress
        self.stack = None
        self.stage = 'startup'
        self.homepage_ready = False

    def record_denial(self, text):
        """Save the matched phrase and stage, without cookies or page content."""
        matched = re.search(r'blocked by network security|your request has been blocked|too many requests|'
                            r'prove your humanity|verify you are human|complete the challenge|确认您是真人|验证您是真人',
                            text, re.IGNORECASE)
        self.progress(access_check={'stage': self.stage,
            'matched_phrase': matched.group(0) if matched else '',
            'classification': 'page_text_match'})

    def __enter__(self):
        self.headed = os.environ.get('SKILL_FORGE_REDDIT_HEADED',
            os.environ.get('SKILL_FORGE_MONITOR_MANUAL_VERIFICATION', '0')) == '1'
        self.stack = ExitStack()
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            network = RedditNativeNetwork()
            self.network = network
            self.page = self.stack.enter_context(open_reddit_page(network, self.directory, manual=self.headed))
            self.progress(browser_driver='Playwright', browser_session='owner-persistent', network=network.public_info())
            return self
        except Exception:
            self.stack.close()
            raise SourceError('Reddit 独立浏览器启动失败；请检查 Playwright 对应浏览器是否已安装、桌面采集进程及专用会话是否被占用。') from None

    def __exit__(self, *_):
        if self.stack:
            self.stack.close()

    def check_verification(self):
        verified = False
        text = self.page.locator('body').inner_text(timeout=15000)
        reason = blocked_reason(text)
        if reason:
            self.record_denial(text)
        if reason and '人工验证' in reason:
            if not self.headed:
                raise SourceError('Reddit 要求人工验证；当前为无窗口模式，没有打开验证窗口。请启用桌面采集进程后手动重试。', fatal=True)
            self.page.bring_to_front()
            self.progress(phase='verification_required', message='请在服务器桌面的 Reddit 浏览器窗口中完成人工验证；本轮最多等待 3 分钟，完成后自动继续。')
            end = time.monotonic() + 180
            while reason and '人工验证' in reason and time.monotonic() < end:
                if self.page.is_closed():
                    raise SourceError('Reddit 人工验证窗口已关闭；本轮已结束，请手动重新采集。', fatal=True)
                self.page.wait_for_timeout(1000)
                reason = blocked_reason(self.page.locator('body').inner_text(timeout=5000))
            if not reason:
                verified = True
                self.progress(phase='reading', message='人工验证已完成，继续官网采集。')
            elif '人工验证' in reason:
                reason = 'Reddit 人工验证等待已结束，浏览器窗口已关闭；本轮未取得新内容，请手动重新采集并在等待期间完成验证。'
        if reason:
            raise SourceError(reason, fatal=True)
        return verified

    def open(self, url):
        response = None
        stage = 'navigation'
        try:
            response = self.page.goto(url, wait_until='domcontentloaded', timeout=35000)
            self.progress(http_status=getattr(response, 'status', None))
            stage = 'verification'
            # A 403 challenge can still be completed by the human in this exact
            # context. A plain access denial remains terminal, without retries.
            verified = self.check_verification()
            if response and response.status in (401, 403, 429) and not (response.status == 403 and verified):
                raise SourceError(f'Reddit 返回 HTTP {response.status}，本轮停止，未自动重试。', fatal=True)
        except SourceError as error:
            if response and response.status in (401, 403, 429) and '人工验证' not in str(error):
                raise SourceError(f'Reddit 返回 HTTP {response.status}。{error}', fatal=True) from None
            raise
        except Exception as error:
            diagnostic = self.network.public_info()
            # Persist the failing stage without storing provider URLs, cookies
            # or raw browser exception arguments.
            self.progress(network=diagnostic, browser_error={'stage': stage, 'type': type(error).__name__})
            if diagnostic.get('dns_failures'):
                message = 'Reddit 加密 DNS 解析失败；请检查服务器到 DNS 服务的 HTTPS 连接。'
            elif diagnostic.get('connection_timeouts'):
                message = 'Reddit 网络连接超时；解析已完成，但当前网络出口未能连接目标站点。'
            elif isinstance(error, TimeoutError) or type(error).__name__ == 'TimeoutError':
                message = 'Reddit 浏览器页面控制通道超时；页面未完成读取，不能认定为 DNS 故障或人工验证等待。'
            else:
                message = 'Reddit 页面连接或动态加载失败；未取得可读搜索页，不能当作没有搜索结果。'
            raise SourceError(message + '本轮已停止，未自动重复请求。', fatal=True) from None

    def search(self, query):
        # Start with the official home page in the same persistent session.
        # A denial here is terminal: never navigate around it to search.
        if not self.homepage_ready:
            self.stage = 'homepage'
            self.progress(phase='opening_homepage', message='正在打开 Reddit 官网首页。')
            self.open('https://www.reddit.com/')
            self.homepage_ready = True
        try:
            # The successful December 8 reader used this official search page.
            # Dynamic/hidden homepage inputs are not a reliable prerequisite.
            # Recheck the existing page before any subsequent query as well.
            self.check_verification()
            self.stage = 'search_navigation'
            self.progress(phase='searching', message='首页检查通过，正在搜索 Reddit 官网帖子：' + query)
            self.open('https://www.reddit.com/search/?' + urlencode({'q': query, 'type': 'posts'}))
            self.stage = 'search_results'
            self.page.wait_for_function("() => document.querySelector('a[href*=\"/comments/\"]') || /blocked by network security|prove your humanity|no results|找不到结果/i.test(document.body.innerText)", timeout=20000)
            self.check_verification()
            return self.page.locator('a[href*="/comments/"]').evaluate_all(
                '(links) => links.map(a => ({url:a.href,title:a.innerText || a.getAttribute("aria-label") || ""}))')
        except SourceError:
            raise
        except Exception as error:
            self.progress(browser_error={'stage': self.stage, 'type': type(error).__name__})
            raise SourceError('Reddit 官网搜索结果未完成加载；已停止本轮，未把首页内容当作搜索结果。', fatal=True) from None

    def post(self, url, comment_limit):
        self.stage = 'post'
        self.open(url)
        try:
            self.page.locator('shreddit-post').wait_for(state='attached', timeout=20000)
            # A comment shell can exist before the text arrives. Wait for body text, not node count.
            try:
                self.page.wait_for_function("""() => [...document.querySelectorAll('shreddit-comment')].some(c =>
                    [...c.querySelectorAll('p')].some(p => p.closest('shreddit-comment') === c && p.innerText.trim()))""", timeout=18000)
            except Exception:
                pass
            data = self.page.evaluate(POST_SCRIPT)
            if not data:
                raise SourceError('Reddit 未加载出帖子正文。')
            comments = {x['comment_id']: x for x in data['comments'] if x['text'].strip()}
            # Bounded normal scrolling; no hidden/private endpoints or automated challenge handling.
            for _ in range(3):
                if len(comments) >= comment_limit:
                    break
                self.page.evaluate('() => window.scrollBy(0, 900)')
                self.page.wait_for_timeout(1200)
                latest = self.page.evaluate(POST_SCRIPT)
                if latest:
                    comments.update({x['comment_id']: x for x in latest['comments'] if x['text'].strip()})
            data['comments'] = list(comments.values())[:comment_limit]
            return data
        except SourceError:
            raise
        except Exception:
            raise SourceError('Reddit 帖子或评论尚未完成动态加载，已保留此前取得的内容。') from None


def collect_reddit(settings, directory, progress=None, session_factory=RedditBrowser):
    progress = progress or (lambda **_: None)
    result = {'status': 'running', 'strategy': 'reddit-official-browser', 'browser_driver': 'Playwright', 'discovered': 0, 'attempted': 0,
              'succeeded': 0, 'scanned_comments': 0, 'filtered_comments': 0, 'pages': [], 'searches': [], 'warnings': [],
              'scope': '官网搜索后读取实际帖子及已加载评论；仅为有上限的公开样本，未遍历全部评论。评论中的参数、争议和更正属于用户陈述，未经独立核实。'}
    rows, seen_rows, queue, seen_posts = [], set(), [], set()
    since = datetime.now(timezone.utc) - timedelta(days=settings['days'])
    limit, comment_limit = settings['page_limit'], min(100, settings.get('comments_per_video', 100))
    if not _browser_lock.acquire(blocking=False):
        return [], {**result, 'status': 'failed', 'error': '另一个 Reddit 浏览器采集正在运行，请稍后重试。'}

    def notify(**extra):
        # Keep diagnostics in the final result too: the category worker replaces
        # its progress snapshot with this result once collection finishes.
        result.update({key: extra[key] for key in ('http_status', 'browser_error', 'browser_driver', 'browser_session', 'access_check') if key in extra})
        progress(**{**result, **extra})

    def enqueue(items):
        for item in items:
            url = post_url(item['url'] if isinstance(item, dict) else item)
            if url and url not in seen_posts:
                seen_posts.add(url)
                queue.append(url)
        result['discovered'] = len(seen_posts)

    def save_item(url, text, title, published, parent, kind, **metadata):
        if not text.strip() or text.strip().casefold() in ('[deleted]', '[removed]'):
            return False
        if published:
            try:
                stamp = datetime.fromisoformat(published.replace('Z', '+00:00'))
                stamp = stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp
                if stamp < since:
                    return False
            except ValueError:
                published = ''
        item = evidence('reddit', url, text, title, published, parent=parent, kind=kind)
        item.update(acquisition='official_browser', provider='Reddit', **metadata)
        if item['id'] not in seen_rows:
            seen_rows.add(item['id'])
            rows.append(item)
        return True

    try:
        with session_factory(Path(directory), notify) as browser:
            deadline = time.monotonic() + 480
            enqueue(settings.get('seed_urls', []))
            for query in settings['keywords'][:2]:
                if not queue:
                    notify(phase='searching', message='正在 Reddit 官网搜索：' + query)
                    found = browser.search(query)
                    enqueue(found)
                    result['searches'].append({'query': query, 'provider': 'reddit-official-browser', 'found': len(queue)})
                while queue and result['succeeded'] < limit and result['attempted'] < min(30, limit * 3) and time.monotonic() < deadline:
                    url = queue.pop(0)
                    result['attempted'] += 1
                    notify(phase='reading', message='正在读取帖子正文及评论。')
                    try:
                        data = browser.post(url, comment_limit)
                        if not relevant(data['title'] + ' ' + data['text'], settings['keywords']):
                            raise SourceError('帖子正文与品类关键词不相关，未纳入证据。')
                        before = len(rows)
                        save_item(url, data['text'], data['title'], data['published_at'], url, 'post', post_id=data['post_id'])
                        for comment in data['comments']:
                            result['scanned_comments'] += 1
                            permalink = urljoin('https://www.reddit.com', comment['url'])
                            if not post_url(permalink) or not save_item(permalink, comment['text'], data['title'], comment['published_at'], url,
                                    'comment', comment_id=comment['comment_id'], parent_id=comment.get('parent_id', ''), is_op=comment.get('is_op', False)):
                                result['filtered_comments'] += 1
                        count = len(rows) - before
                        if count:
                            result['succeeded'] += 1
                        result['pages'].append({'url': url, 'status': 'succeeded' if count else 'empty', 'retrieved': count,
                            'advertised_comments': data.get('advertised_comments', 0), 'loaded_comments': len(data['comments'])})
                        notify(phase='reading', message=f'已读取 {result["succeeded"]} 个帖子，获得 {len(rows)} 条原文证据。')
                    except SourceError as error:
                        result['pages'].append({'url': url, 'status': 'skipped', 'reason': str(error)})
                        if error.fatal:
                            raise
                if result['succeeded'] >= limit or time.monotonic() >= deadline:
                    break
        result['status'] = 'succeeded' if result['succeeded'] >= limit else 'partial' if rows else 'empty'
        if not rows:
            result['warnings'].append('官网搜索及正文读取未获得符合条件的公开证据。')
    except SourceError as error:
        result.update(status='partial' if rows else 'verification_required' if '人工验证' in str(error) else 'failed', error=str(error))
        result['warnings'].append(str(error))
    except Exception:
        result.update(status='partial' if rows else 'failed', error='Reddit 浏览器采集中断，未重复发送请求。')
    finally:
        if 'browser' in locals() and getattr(browser, 'network', None) is not None:
            result['network'] = browser.network.public_info()
        _browser_lock.release()
    result.update(phase='finished', retrieved=len(rows))
    return rows, result

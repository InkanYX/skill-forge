"""Read public Reddit pages in a normal browser; never solve access challenges."""
import os
import re
import time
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
        return 'Reddit 拒绝了当前浏览器连接；本轮已停止，未自动重试。'
    if any(x in value for x in ('prove your humanity', 'verify you are human', 'complete the challenge', '确认您是真人', '验证您是真人')):
        return 'Reddit 要求人工验证。请在服务器弹出的独立 Chrome 窗口中完成验证，采集会自动继续；不会自动点击验证码。'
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


class RedditBrowser:
    def __init__(self, directory, progress):
        self.directory, self.progress = directory, progress
        self.runtime = self.context = None

    def __enter__(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise SourceError('Reddit 浏览器依赖未安装；请安装项目依赖及 Playwright Chromium。') from None
        self.headed = os.environ.get('SKILL_FORGE_REDDIT_HEADED') == '1'
        self.runtime = sync_playwright().start()
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            options = {'headless': not self.headed, 'viewport': {'width': 1400, 'height': 1000}}
            channel = os.environ.get('SKILL_FORGE_REDDIT_CHANNEL', '')
            if channel in ('chrome', 'msedge'):
                options['channel'] = channel
            self.context = self.runtime.chromium.launch_persistent_context(str(self.directory), **options)
            self.context.route('**/*', lambda route: route.continue_() if allowed_resource(route.request.url) else route.abort())
            self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
            self.page.set_default_timeout(15000)
            return self
        except Exception:
            self.runtime.stop()
            raise SourceError('Reddit 独立浏览器启动失败；请检查浏览器安装、显示环境或会话目录是否被占用。') from None

    def __exit__(self, *_):
        try:
            if self.context:
                self.context.close()
        finally:
            if self.runtime:
                self.runtime.stop()

    def open(self, url):
        try:
            response = self.page.goto(url, wait_until='domcontentloaded', timeout=35000)
            if response and response.status in (401, 403, 429):
                raise SourceError(f'Reddit 返回 HTTP {response.status}，本轮停止，未自动重试。', fatal=True)
            text = self.page.locator('body').inner_text(timeout=15000)
            reason = blocked_reason(text)
            if reason and '人工验证' in reason and self.headed:
                self.progress(phase='verification_required', message=reason)
                end = time.monotonic() + 180
                while reason and time.monotonic() < end:
                    self.page.wait_for_timeout(1000)
                    reason = blocked_reason(self.page.locator('body').inner_text(timeout=5000))
                if not reason:
                    self.progress(phase='reading', message='人工验证已完成，继续官网采集。')
            if reason:
                raise SourceError(reason, fatal=True)
        except SourceError:
            raise
        except Exception:
            raise SourceError('Reddit 页面连接或加载失败；本轮未重复请求，请检查服务器浏览器网络。', fatal=True) from None

    def search(self, query):
        self.open('https://www.reddit.com/search/?' + urlencode({'q': query, 'type': 'posts'}))
        try:
            # Use the public search page. Reddit also renders a hidden input[name=q],
            # so filling the first matching input can time out despite a working session.
            self.page.wait_for_function("() => document.querySelector('a[href*=\"/comments/\"]') || /blocked by network security|prove your humanity|no results|找不到结果/i.test(document.body.innerText)", timeout=20000)
            reason = blocked_reason(self.page.locator('body').inner_text())
            if reason:
                raise SourceError(reason, fatal=True)
            return self.page.locator('a[href*="/comments/"]').evaluate_all(
                '(links) => links.map(a => ({url:a.href,title:a.innerText || a.getAttribute("aria-label") || ""}))')
        except SourceError:
            raise
        except Exception:
            raise SourceError('Reddit 官网搜索尚未加载出可读取结果；未使用搜索摘要替代正文。') from None

    def post(self, url, comment_limit):
        self.open(url)
        try:
            self.page.wait_for_selector('shreddit-post', state='attached', timeout=20000)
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
                self.page.mouse.wheel(0, 900)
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
    result = {'status': 'running', 'strategy': 'reddit-official-browser', 'discovered': 0, 'attempted': 0,
              'succeeded': 0, 'scanned_comments': 0, 'filtered_comments': 0, 'pages': [], 'searches': [], 'warnings': [],
              'scope': '官网搜索后读取实际帖子及已加载评论；仅为有上限的公开样本，未遍历全部评论。评论中的参数、争议和更正属于用户陈述，未经独立核实。'}
    rows, seen_rows, queue, seen_posts = [], set(), [], set()
    since = datetime.now(timezone.utc) - timedelta(days=settings['days'])
    limit, comment_limit = settings['page_limit'], min(100, settings.get('comments_per_video', 100))
    if not _browser_lock.acquire(blocking=False):
        return [], {**result, 'status': 'failed', 'error': '另一个 Reddit 浏览器采集正在运行，请稍后重试。'}

    def notify(**extra):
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
        _browser_lock.release()
    result.update(phase='finished', retrieved=len(rows))
    return rows, result

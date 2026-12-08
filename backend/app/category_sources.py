"""Bounded public-source collection. Search snippets are never review evidence."""
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit, unquote
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

import httpx
from dotenv import dotenv_values

from app.image_provider import pinned_url
from app.shared_credentials import stored_key

AGENT = 'SkillForgeResearchBot/1.0'
BLOCKED = ('youtube.com', 'youtu.be')
SOCIAL_DOMAINS = {'reddit': ('reddit.com',), 'facebook': ('facebook.com',), 'instagram': ('instagram.com',)}


def platform_for_url(url):
    host = (urlsplit(url).hostname or '').lower()
    return next((name for name, domains in SOCIAL_DOMAINS.items()
                 if any(host == domain or host.endswith('.' + domain) for domain in domains)), 'web')


def source_key(provider):
    managed = stored_key(provider)
    if managed is not None:
        return managed
    name = {'youtube': 'YOUTUBE_API_KEY', 'brave': 'BRAVE_SEARCH_API_KEY'}[provider]
    path = Path(os.environ.get('SKILL_FORGE_DEPLOYMENT_ENV') or Path(__file__).resolve().parents[1] / '.env')
    return os.environ.get(name) or dotenv_values(path).get(name) or ''


class SourceError(Exception):
    def __init__(self, message, *, fatal=False):
        super().__init__(message)
        self.fatal = fatal


class SourceRedirect(SourceError):
    def __init__(self, url):
        super().__init__('来源需要跳转。')
        self.url = url


class PublicReader:
    def __init__(self):
        self.client = httpx.Client(timeout=httpx.Timeout(18, connect=6), follow_redirects=False, trust_env=False)
        self.robots = {}
        self.last_read = {}

    def close(self):
        self.client.close()

    def get(self, url, headers=None, limit=1500000, redirects=3, missing_ok=False):
        # Resolve/pin every hop, including redirects, before transmitting anything.
        for _ in range(redirects + 1):
            try:
                target, host_headers, extensions = pinned_url(url)
                with self.client.stream('GET', target, headers={**(headers or {}), **host_headers,
                        'User-Agent': AGENT}, extensions=extensions) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        next_url = urljoin(url, response.headers.get('location', ''))
                        if redirects == 0 and not headers:
                            raise SourceRedirect(next_url)
                        # Do not carry credentials to a redirected origin.
                        if headers or urlsplit(next_url).netloc != urlsplit(url).netloc:
                            raise SourceError('来源发生跨站跳转，已跳过。')
                        url = next_url
                        continue
                    if missing_ok and response.status_code in (404, 410):
                        return b'', 'text/plain', url
                    if response.status_code != 200:
                        reason = ''
                        if urlsplit(url).hostname == 'www.googleapis.com':
                            error_body = bytearray()
                            for chunk in response.iter_bytes():
                                error_body.extend(chunk[:max(0, 20000-len(error_body))])
                                if len(error_body) >= 20000:
                                    break
                            try:
                                errors = json.loads(error_body).get('error', {}).get('errors', [])
                                reason = errors[0].get('reason', '') if errors else ''
                            except (ValueError, TypeError, AttributeError):
                                pass
                        labels = {'commentsDisabled': '该视频关闭了评论', 'videoNotFound': '视频不可用',
                            'quotaExceeded': 'YouTube API 配额已用完', 'dailyLimitExceeded': 'YouTube API 当日配额已用完',
                            'keyInvalid': 'YouTube API Key 无效', 'accessNotConfigured': '尚未启用 YouTube API',
                            'forbidden': '接口权限被拒绝'}
                        suffix = '（' + labels[reason] + '）' if reason in labels else ''
                        raise SourceError(f'来源返回 HTTP {response.status_code}{suffix}，未重试。',
                            fatal=response.status_code in (401, 403) and reason != 'commentsDisabled')
                    raw = bytearray()
                    deadline = time.monotonic() + 25
                    for chunk in response.iter_bytes():
                        if len(raw) + len(chunk) > limit:
                            raise SourceError('来源响应超过读取体积上限。')
                        if time.monotonic() > deadline:
                            raise SourceError('来源响应超时。')
                        raw.extend(chunk)
                    return bytes(raw), response.headers.get('content-type', ''), url
            except SourceError:
                raise
            except httpx.TimeoutException:
                raise SourceError('连接或读取来源超时，未重试。') from None
            except Exception:
                raise SourceError('无法连接公开来源，未重试。') from None
        raise SourceError('来源重定向过多。')

    def json(self, url, headers=None):
        raw, _, _ = self.get(url, headers=headers)
        try:
            return json.loads(raw)
        except ValueError:
            raise SourceError('来源未返回有效 JSON。') from None

    def check_rules(self, url):
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None, 443):
            raise SourceError('来源不是公开 HTTPS 标准端口地址。')
        host = (urlsplit(url).hostname or '').lower()
        if any(host == suffix or host.endswith('.' + suffix) for suffix in BLOCKED):
            raise SourceError('此社交平台需授权接口，未绕过登录或访问限制。')
        origin = f'https://{urlsplit(url).netloc}'
        if origin not in self.robots:
            try:
                raw, _, _ = self.get(origin + '/robots.txt', limit=200000, missing_ok=True)
                rules = RobotFileParser()
                rules.parse(raw.decode('utf-8', errors='replace').splitlines())
                self.robots[origin] = rules
            except SourceError as error:
                self.robots[origin] = str(error)
        rules = self.robots[origin]
        if isinstance(rules, str):
            raise SourceError('无法确认 robots 规则：' + rules)
        if not rules.can_fetch(AGENT, url):
            raise SourceError('来源 robots 规则明确禁止采集此页面。')
        interval = max(1, rules.crawl_delay(AGENT) or 0)
        if interval > 10:
            raise SourceError('来源要求较长采集间隔，本轮跳过。')
        delay = interval - (time.monotonic() - self.last_read.get(origin, 0))
        if delay > 0:
            time.sleep(delay)
        self.last_read[origin] = time.monotonic()

    def page(self, url):
        visited = set()
        for _ in range(4):
            if url in visited:
                raise SourceError('来源发生循环跳转。')
            visited.add(url)
            self.check_rules(url)
            try:
                raw, content_type, final = self.get(url, redirects=0, limit=3000000)
                break
            except SourceRedirect as redirect:
                # Each destination is independently checked for robots, public DNS and HTTPS.
                url = redirect.url
        else:
            raise SourceError('来源重定向过多。')
        if 'text/html' not in content_type:
            raise SourceError('来源不是可读取的 HTML 页面。')
        parser = PageText()
        charset = re.search(r'charset=["\x27]?([\w-]+)', content_type, re.I)
        encoding = charset.group(1) if charset else 'utf-8'
        try:
            parser.feed(raw.decode(encoding, errors='replace'))
        except LookupError:
            parser.feed(raw.decode('utf-8', errors='replace'))
        text = re.sub(r'\s+', ' ', ' '.join(parser.parts)).strip()
        platform = platform_for_url(final)
        kind = 'page'
        if platform != 'web':
            if not social_permalink(final, platform):
                raise SourceError('来源跳转到登录页、个人主页或列表页，未取得公开帖文。')
            structured = parser.public_post_text()
            if structured:
                text, kind = structured, 'post'
            elif parser.description and len(parser.description) >= 60:
                text, kind = parser.description, 'post_excerpt'
            else:
                raise SourceError('未取得可核对的公开帖文正文；页面可能需要登录或 JavaScript。')
            if any(x in text.casefold() for x in ('log in to facebook', 'log into facebook', 'log in to instagram',
                    'sign up to see', '登录以继续', '登录 instagram', '登录 facebook')):
                raise SourceError('来源仅返回登录提示，未获取帖文。')
        if len(text) < (60 if kind != 'page' else 180) or any(x in text.lower() for x in ('verify you are human', 'enable javascript and cookies', 'checking your browser')):
            raise SourceError('正文不足或遇到访问验证，未绕过限制。')
        return {'title': ' '.join(parser.title).strip()[:250], 'text': text[:10000],
                'published_at': parser.published, 'url': final, 'kind': kind}


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.in_title = False
        self.parts, self.title = [], []
        self.published = ''
        self.description = ''
        self.ld_blocks, self.ld_buffer = [], None

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'nav', 'footer', 'header', 'noscript', 'svg'):
            self.hidden += 1
        if tag == 'title':
            self.in_title = True
        attrs = dict(attrs)
        if tag == 'script' and attrs.get('type', '').lower() == 'application/ld+json':
            self.ld_buffer = []
        if tag == 'meta' and attrs.get('property', attrs.get('name')) in ('og:description', 'description'):
            if not self.description or attrs.get('property') == 'og:description':
                self.description = attrs.get('content', '')
        if tag == 'meta' and attrs.get('property', attrs.get('name')) in ('article:published_time', 'datePublished', 'date'):
            self.published = attrs.get('content', '')[:80]

    def handle_endtag(self, tag):
        if tag == 'script' and self.ld_buffer is not None:
            self.ld_blocks.append(''.join(self.ld_buffer))
            self.ld_buffer = None
        if tag in ('script', 'style', 'nav', 'footer', 'header', 'noscript', 'svg'):
            self.hidden = max(0, self.hidden - 1)
        if tag == 'title':
            self.in_title = False

    def handle_data(self, data):
        if self.ld_buffer is not None:
            self.ld_buffer.append(data)
        if self.in_title:
            self.title.append(data)
        elif not self.hidden:
            self.parts.append(data)

    def public_post_text(self):
        found = []
        def walk(value, depth=0):
            if depth > 12:
                return
            if isinstance(value, list):
                for item in value[:100]:
                    walk(item, depth+1)
            elif isinstance(value, dict):
                kinds = value.get('@type', [])
                kinds = [kinds] if isinstance(kinds, str) else kinds
                if not isinstance(kinds, list):
                    kinds = []
                if any(k in ('SocialMediaPosting', 'DiscussionForumPosting', 'Article', 'Comment') for k in kinds):
                    body = value.get('articleBody') or value.get('text')
                    if isinstance(body, str) and len(body.strip()) >= 30:
                        found.append(body.strip())
                    if not self.published:
                        self.published = value.get('datePublished', '') if isinstance(value.get('datePublished'), str) else ''
                for key in ('@graph', 'mainEntity', 'mainEntityOfPage', 'comment'):
                    if key in value:
                        walk(value[key], depth+1)
        for block in self.ld_blocks:
            try:
                walk(json.loads(block))
            except (ValueError, RecursionError):
                continue
        return re.sub(r'\s+', ' ', '\n'.join(dict.fromkeys(found))).strip()[:10000]


def evidence(source, url, text, title='', published_at='', parent='', kind='discussion'):
    clean = re.sub(r'\s+', ' ', text).strip()
    digest = hashlib.sha256((source + '\0' + clean.casefold()).encode()).hexdigest()
    return {'id': 'ev-' + digest[:24], 'source': source, 'url': url, 'title': title[:250],
            'text': clean[:10000], 'published_at': published_at, 'parent': parent or url,
            'kind': kind, 'collected_at': datetime.now(timezone.utc).isoformat()}


def collect_youtube(reader, settings):
    key = source_key('youtube')
    if not key:
        raise SourceError('管理员尚未配置 YouTube API Key。')
    since = datetime.now(timezone.utc) - timedelta(days=settings['days'])
    target = settings['video_limit']
    per_video = settings['comments_per_video']
    queries = list(dict.fromkeys([settings['keywords'][0],
        settings['keywords'][-1] + ' review', settings['keywords'][0] + ' problems']))
    rows, warnings, videos, seen, candidates = [], [], [], set(), []
    attempts, row_ids, public_links = [], set(), {}
    calls = search_calls = scanned = filtered = statistics_calls = 0
    fatal = False
    deadline = time.monotonic() + 300

    def fetch(endpoint, params):
        nonlocal calls
        calls += 1
        data = reader.json('https://www.googleapis.com/youtube/v3/' + endpoint + '?' + urlencode({**params, 'key': key}))
        if data.get('error'):
            raise SourceError('YouTube 返回接口错误，请检查团队数据源权限或额度。')
        return data

    for query in queries:
        # Incrementally discover more videos only if previous candidates were insufficient.
        if len(videos) >= target or fatal or len(attempts) >= target * 3 or time.monotonic() >= deadline:
            break
        try:
            search_calls += 1
            result = fetch('search', {'part': 'snippet', 'type': 'video', 'q': query,
                'maxResults': min(50, max(10, target * 2)), 'regionCode': settings['market'],
                'relevanceLanguage': settings['language'], 'order': 'relevance'})
        except SourceError as error:
            warnings.append(f'视频搜索失败：{error}')
            break
        for video in result.get('items', []):
            video_id = video.get('id', {}).get('videoId', '')
            if re.fullmatch(r'[\w-]{11}', video_id) and video_id not in seen:
                seen.add(video_id)
                candidates.append(video)
        try:
            if candidates:
                statistics_calls += 1
            stats = fetch('videos', {'part': 'statistics,snippet', 'id': ','.join(x['id']['videoId'] for x in candidates)}) if candidates else {}
            counts = {x['id']: int(x.get('statistics', {}).get('commentCount', 0))
                      for x in stats.get('items', []) if isinstance(x.get('id'), str)}
            for item in stats.get('items', []):
                snippet = item.get('snippet', {})
                for link in re.findall(r'https?://[^\s<>"\[\]{}]+', snippet.get('description', '')):
                    link = link.rstrip('.,);')
                    entry, _ = candidate({'url': link, 'title': snippet.get('title', '')}, settings['keywords'], platform_for_url(link))
                    if entry and len(public_links) < 30 and len(link) <= 1500:
                        public_links.setdefault(link, {'url': entry['url'], 'title': snippet.get('title', ''),
                                                       'discovered_via': 'youtube-description'})
            # Prefer videos with actual discussions over SEO lists with only one comment.
            candidates.sort(key=lambda x: counts.get(x['id']['videoId'], -1), reverse=True)
        except SourceError as error:
            warnings.append(f'视频评论数量读取失败：{error}')
            if error.fatal:
                fatal = True
                break
        # Failed/empty videos do not consume the successful-video target; attempts remain bounded.
        while candidates and len(videos) < target and len(attempts) < target * 3 and time.monotonic() < deadline:
            video = candidates.pop(0)
            video_id = video['id']['videoId']
            title = video.get('snippet', {}).get('title', '')
            count, pages, token, tokens = 0, 0, '', set()
            detail = {'video_id': video_id, 'title': title, 'retrieved': 0, 'pages': 0, 'status': 'empty'}
            try:
                for _ in range(4):
                    if time.monotonic() >= deadline:
                        break
                    params = {'part': 'snippet', 'videoId': video_id, 'maxResults': min(100, per_video - count),
                              'order': 'time', 'textFormat': 'plainText'}
                    if token:
                        params['pageToken'] = token
                    comments = fetch('commentThreads', params)
                    pages += 1
                    reached_old = False
                    for item in comments.get('items', []):
                        comment = item.get('snippet', {}).get('topLevelComment', {})
                        snippet = comment.get('snippet', {})
                        published = snippet.get('publishedAt', '')
                        scanned += 1
                        try:
                            timestamp = datetime.fromisoformat(published.replace('Z', '+00:00'))
                            if timestamp.tzinfo is None:
                                timestamp = timestamp.replace(tzinfo=timezone.utc)
                            if timestamp < since:
                                filtered += 1
                                reached_old = True
                                continue
                        except (ValueError, TypeError):
                            filtered += 1
                            continue
                        text = snippet.get('textOriginal') or snippet.get('textDisplay', '')
                        if text.strip():
                            row = evidence('youtube', f'https://www.youtube.com/watch?v={video_id}&lc={comment.get("id", "")}',
                                text, title, published, parent=video_id, kind='comment')
                            if row['id'] not in row_ids:
                                rows.append(row)
                                row_ids.add(row['id'])
                                count += 1
                        if count >= per_video:
                            break
                    next_token = comments.get('nextPageToken', '')
                    if reached_old or count >= per_video or not next_token or next_token in tokens:
                        break
                    tokens.add(next_token)
                    token = next_token
                detail['status'] = 'succeeded' if count else 'empty'
                if count:
                    videos.append(video_id)
                else:
                    detail['reason'] = '未获取到所选时间范围内的有效顶层评论，已补位。'
            except SourceError as error:
                detail.update(status='failed', reason=str(error))
                warnings.append(f'{video_id}：{error}')
                if count:
                    videos.append(video_id)
                # Quota/auth rejection must not fan out across candidates.
                if error.fatal:
                    fatal = True
            detail.update(retrieved=count, pages=pages)
            attempts.append(detail)
            if fatal:
                break
    if not rows:
        warnings.append('未获得有效评论；请查看各视频的失败或时间过滤记录。')
    if time.monotonic() >= deadline:
        warnings.append('已达到本轮 YouTube 采集时间预算，保留已获取评论。')
    return rows, {'status': 'empty' if not rows else 'partial' if warnings or len(videos) < target else 'succeeded',
        'warnings': warnings, 'calls': calls, 'search_calls': search_calls, 'statistics_calls': statistics_calls, 'queries': queries[:search_calls],
        'discovered': len(seen), 'attempted': len(attempts), 'succeeded': len(videos),
        'scanned_comments': scanned, 'filtered_comments': filtered, 'videos': attempts,
        'public_links': list(public_links.values()),
        'scope': '按评论发布时间筛选，也读取老视频的新评论；分页采集顶层评论，不含回复。数量为有限样本，不代表全站。'}


def discover(reader, query, days, market='US', language='en'):
    key = source_key('brave')
    if key:
        data = reader.json('https://api.search.brave.com/res/v1/web/search?' + urlencode({
            'q': query, 'count': 20, 'country': market, 'search_lang': language,
            'freshness': f'{(datetime.now(timezone.utc)-timedelta(days=days)):%Y-%m-%d}to{datetime.now(timezone.utc):%Y-%m-%d}'}),
            headers={'X-Subscription-Token': key})
        return [{'url': x.get('url', ''), 'title': x.get('title', ''), 'description': x.get('description', '')}
                for x in data.get('web', {}).get('results', [])], 'brave'
    # Public RSS discovery is best effort; never claim its availability or completeness.
    raw, _, _ = reader.get('https://www.bing.com/search?' + urlencode({
        'q': query, 'format': 'rss', 'cc': market, 'setlang': language}), limit=500000)
    try:
        root = ElementTree.fromstring(raw)
        return [{'url': x.findtext('link', ''), 'title': x.findtext('title', ''),
                 'description': x.findtext('description', '')} for x in root.findall('./channel/item')], 'public-rss'
    except ElementTree.ParseError:
        raise SourceError('公开搜索未返回可用链接，可配置 Brave Search 或提供允许读取的种子链接。') from None


class SearchLinks(HTMLParser):
    """Read only public search links; snippets are discovery metadata, never evidence."""
    def __init__(self):
        super().__init__()
        self.results, self.active = [], None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a' and 'result__a' in attrs.get('class', '').split():
            href = urljoin('https://html.duckduckgo.com', attrs.get('href', ''))
            href = parse_qs(urlsplit(href).query).get('uddg', [href])[0]
            self.active = {'url': href, 'title': ''}

    def handle_data(self, data):
        if self.active is not None:
            self.active['title'] += data

    def handle_endtag(self, tag):
        if tag == 'a' and self.active is not None:
            self.results.append(self.active)
            self.active = None


def alternative_discover(reader, query):
    raw, _, _ = reader.get('https://html.duckduckgo.com/html/?' + urlencode({'q': query}), limit=1000000)
    parser = SearchLinks()
    parser.feed(raw.decode('utf-8', errors='replace'))
    if not parser.results:
        raise SourceError('备用公开搜索未返回可用链接，可能遇到验证或搜索不可用。')
    return parser.results[:20]


def relevant(text, keywords):
    clean = unquote(re.sub('<[^>]+>', ' ', text)).casefold()
    # A material/adjective alone ("metal") must not make an unrelated result relevant.
    generic = {'metal', 'steel', 'wood', 'wooden', 'plastic', 'outdoor', 'indoor', 'portable',
               'large', 'small', 'heavy', 'duty', 'white', 'black', 'best', 'new', 'with', 'for', 'the', 'and'}
    for keyword in keywords:
        tokens = [token for token in re.findall(r'[^\W_]+', keyword.casefold())
                  if len(token) >= 3 or (len(token) >= 2 and re.search(r'[\u3400-\u9fff\u3040-\u30ff]', token))]
        anchors = [token for token in tokens if token not in generic] or tokens
        if anchors and sum(token in clean for token in anchors) >= min(2, len(anchors)):
            return True
    return False


def social_permalink(url, platform):
    parsed = urlsplit(url)
    if platform == 'reddit':
        return '/comments/' in parsed.path
    if platform == 'instagram':
        return bool(re.match(r'^/(p|reel|reels)/[^/]+', parsed.path))
    return bool(re.search(r'/(posts|videos|permalink)/[^/]+', parsed.path) or
                (parsed.path.endswith(('permalink.php', 'story.php', 'photo.php')) and
                 any(key in parse_qs(parsed.query) for key in ('story_fbid', 'fbid'))))


def collection_queries(keywords, platform):
    """Discover permalinks externally; do not depend on a platform's search UI."""
    if platform == 'web':
        return list(dict.fromkeys([f'"{keywords[0]}" owner review', f'"{keywords[-1]}" problems forum',
            f'"{keywords[min(1,len(keywords)-1)]}" discussion experience',
            f'"{keywords[min(2,len(keywords)-1)]}" complaints']))
    domain = SOCIAL_DOMAINS[platform][0]
    # Start broad: requiring "owner review" or "forum" on every social query
    # excluded ordinary posts before their bodies could be checked.
    return list(dict.fromkeys([f'site:{domain} {keywords[0]}',
        f'site:{domain} "{keywords[-1]}" problems',
        f'site:{domain} {keywords[min(1,len(keywords)-1)]} review',
        f'site:{domain} {keywords[min(2,len(keywords)-1)]} experience']))


def collect_public_forums(reader, settings):
    """Use the public Stack Exchange API, with actual bodies rather than snippets."""
    rows, searches, warnings, seen = [], [], [], set()
    since = int((datetime.now(timezone.utc) - timedelta(days=settings['days'])).timestamp())
    for site in ('diy', 'outdoors'):
        if len(rows) >= settings['page_limit']:
            break
        query = settings['keywords'][0]
        try:
            data = reader.json('https://api.stackexchange.com/2.3/search/advanced?' + urlencode({
                'site': site, 'q': query, 'filter': 'withbody', 'pagesize': min(30, settings['page_limit'] * 3),
                'fromdate': since, 'sort': 'relevance', 'order': 'desc'}))
            if data.get('error_id'):
                raise SourceError('公开论坛接口拒绝请求，本轮未重试。')
            items = data.get('items', [])
            searches.append({'query': query, 'provider': 'stackexchange-' + site, 'found': len(items)})
            for item in items:
                entry, _ = candidate(item.get('link', ''), settings['keywords'])
                if not entry or urlsplit(entry['url']).hostname != site + '.stackexchange.com':
                    continue
                parser = PageText()
                parser.feed(item.get('body', ''))
                title_parser = PageText()
                title_parser.feed(item.get('title', ''))
                title = ' '.join(title_parser.parts).strip()
                text = re.sub(r'\s+', ' ', ' '.join(parser.parts)).strip()
                if len(text) < 180 or not relevant(title + ' ' + text, settings['keywords']):
                    continue
                created = item.get('creation_date')
                if not isinstance(created, (int, float)) or created < since:
                    continue
                row = evidence('web', entry['url'], text, title,
                    datetime.fromtimestamp(created, timezone.utc).isoformat(), kind='page')
                if row['id'] not in seen:
                    row.update(acquisition='official_public_api', provider='Stack Exchange',
                               scope='论坛问题正文；未获取该帖全部回答或评论。')
                    rows.append(row)
                    seen.add(row['id'])
                if len(rows) >= settings['page_limit']:
                    break
            if data.get('backoff') or data.get('quota_remaining') == 0:
                warnings.append('公开论坛接口要求等待或额度已用完，本轮停止接口调用。')
                break
        except SourceError as error:
            searches.append({'query': query, 'provider': 'stackexchange-' + site, 'found': 0, 'error': str(error)})
            warnings.append('免费论坛接口：' + str(error))
            if error.fatal:
                break
    return rows, searches, warnings


def candidate(item, keywords, platform='web'):
    if isinstance(item, str):
        item = {'url': item}
    try:
        parsed = urlsplit(item.get('url', ''))
        host = (parsed.hostname or '').lower()
        if parsed.scheme not in ('http', 'https') or not host or parsed.username or parsed.password or parsed.port not in (None, 80, 443):
            return None, '链接格式或端口不支持。'
        if host in ('translate.google.com', 'www.bing.com', 'bing.com', 'google.com', 'www.google.com'):
            return None, '搜索或翻译工具页，不是品类讨论。'
        if host in ('amzn.to', 'temu.com', 'www.temu.com', 'share.temu.com', 'amzn.eu', 'a.co') or re.search(r'(^|\.)amazon\.[a-z.]+$', host):
            return None, '商品购买或推广链接；站内评论应通过评论数据源采集。'
        if any(host == suffix or host.endswith('.' + suffix) for suffix in BLOCKED):
            return None, '平台需要授权数据源，公开网页采集不支持。'
        actual_platform = platform_for_url(item.get('url', ''))
        if actual_platform != platform:
            return None, '链接属于其他来源，请在对应平台独立采集。'
        if platform != 'web' and not social_permalink(item.get('url', ''), platform):
            return None, '不是公开帖文链接（个人主页、搜索和登录页不作为证据）。'
        if re.search(r'\.(pdf|jpg|jpeg|png|zip|mp4)(?:$|\?)', parsed.path, re.I):
            return None, '不是可采集的讨论网页。'
        metadata = ' '.join([item.get('title', ''), item.get('description', ''), unquote(parsed.path)])
        # Legacy bare URLs and user seeds are still checked against the fetched body.
        if (item.get('title') or item.get('description')) and not relevant(metadata, keywords):
            return None, '搜索结果与品类关键词不相关。'
        normalized = urlunsplit(('https', host, parsed.path or '/', parsed.query, ''))
        score = sum(word in metadata.casefold() for word in ('forum', 'thread', 'discussion', 'review', 'owner', 'problem', '论坛', '评测'))
        return {**item, 'url': normalized, 'score': score}, ''
    except ValueError:
        return None, '链接格式无效。'


def collect_web(reader, settings, platform='web'):
    keywords = settings['keywords']
    queries = collection_queries(keywords, platform)
    warnings, search_runs, excluded, attempts, rows = [], [], [], [], []
    queued, seen, normalized_seen, body_ids, domain_attempts, domain_success = [], set(), set(), set(), {}, {}
    limit, budget = settings['page_limit'], min(40, settings['page_limit'] * 4)
    deadline = time.monotonic() + (120 if platform != 'web' else 240)
    since = datetime.now(timezone.utc) - timedelta(days=settings['days'])
    discovered = 0

    def enqueue(items, seed=False):
        nonlocal discovered
        for item in items:
            original = item if isinstance(item, dict) else {'url': item}
            raw_url = original.get('url', '')
            if raw_url in seen:
                continue
            seen.add(raw_url)
            discovered += 1
            entry, reason = candidate(original, keywords, platform)
            if entry:
                if entry['url'] in normalized_seen:
                    continue
                normalized_seen.add(entry['url'])
                entry['seed'] = seed
                queued.append(entry)
            else:
                excluded.append({'url': raw_url, 'status': 'filtered', 'reason': reason})
        queued.sort(key=lambda x: (not x.get('seed'), -x['score']))

    def consume():
        while queued and len(rows) < limit and len(attempts) < budget and time.monotonic() < deadline:
            # Prefer domain diversity, but allow another page after one failed thread.
            queued.sort(key=lambda x: (not x.get('seed'), domain_attempts.get(urlsplit(x['url']).hostname, 0), -x['score']))
            entry = queued.pop(0)
            url, host = entry['url'], urlsplit(entry['url']).hostname
            if domain_attempts.get(host, 0) >= (budget if platform != 'web' else 3) or domain_success.get(host, 0) >= (limit if platform != 'web' else 2):
                excluded.append({'url': url, 'status': 'filtered', 'reason': '已达到该网站的本轮采集上限。'})
                continue
            domain_attempts[host] = domain_attempts.get(host, 0) + 1
            try:
                page = reader.page(url)
                if platform_for_url(page['url']) != platform:
                    raise SourceError('页面跳转到其他来源，未计入当前平台。')
                final_entry, final_reason = candidate(page['url'], keywords, platform)
                if not final_entry:
                    raise SourceError(final_reason)
                if not relevant(page['title'] + ' ' + page['text'], keywords):
                    raise SourceError('正文与品类关键词不相关，未纳入证据。')
                if page['published_at']:
                    try:
                        published = datetime.fromisoformat(page['published_at'].replace('Z', '+00:00'))
                        if published.tzinfo is None:
                            published = published.replace(tzinfo=timezone.utc)
                        if published < since:
                            raise SourceError('页面发布时间早于选定范围。')
                    except ValueError:
                        page['published_at'] = ''
                row = evidence(platform, page['url'], page['text'], page['title'], page['published_at'], kind=page.get('kind', 'page'))
                if row['id'] in body_ids:
                    raise SourceError('正文与已保存页面重复，未重复计数。')
                body_ids.add(row['id'])
                rows.append(row)
                domain_success[host] = domain_success.get(host, 0) + 1
                attempts.append({'url': url, 'status': 'succeeded', 'final_url': page['url']})
            except SourceError as error:
                attempts.append({'url': url, 'status': 'skipped', 'reason': str(error)})

    enqueue(settings['seed_urls'], seed=True)
    # Public video descriptions can discover relevant owner blogs even if free search is unavailable.
    # These links are not evidence until their actual allowed page body is read and checked.
    enqueue(settings.get('discovered_urls', [])[:30])
    consume()
    if platform == 'web' and len(rows) < limit and hasattr(reader, 'json'):
        # An official body endpoint is independent of the unreliable RSS search.
        forum_rows, forum_searches, forum_warnings = collect_public_forums(reader, {**settings, 'page_limit': limit - len(rows)})
        search_runs.extend(forum_searches)
        warnings.extend(forum_warnings)
        discovered += sum(x['found'] for x in forum_searches)
        for row in forum_rows:
            if row['id'] not in body_ids:
                rows.append(row)
                body_ids.add(row['id'])
                attempts.append({'url': row['url'], 'status': 'succeeded', 'via': 'official_public_api'})
    for query in queries:
        if len(rows) >= limit or len(attempts) >= budget or time.monotonic() >= deadline:
            break
        try:
            found, method = discover(reader, query, settings['days'], settings.get('market', 'US'), settings.get('language', 'en'))
            accepted = sum(candidate(item, keywords, platform)[0] is not None for item in found)
            search_runs.append({'query': query, 'provider': method, 'found': len(found), 'relevant': accepted})
            if found and not accepted:
                warnings.append(f'搜索返回 {len(found)} 个候选，但没有相关的可采集页面：{query}')
            enqueue(found)
            consume()
        except SourceError as error:
            warnings.append(f'搜索失败：{error}')
            search_runs.append({'query': query, 'provider': 'primary', 'found': 0, 'error': str(error)})
    # Two bounded fallback searches, no API keys or login; do not retry rejected requests.
    if len(rows) < limit and len(attempts) < budget:
        for query in queries[:2]:
            if len(rows) >= limit or len(attempts) >= budget or time.monotonic() >= deadline:
                break
            try:
                found = alternative_discover(reader, query)
                search_runs.append({'query': query, 'provider': 'duckduckgo-public', 'found': len(found),
                                    'relevant': sum(candidate(item, keywords, platform)[0] is not None for item in found)})
                enqueue(found)
                consume()
            except SourceError as error:
                warnings.append(str(error))
                search_runs.append({'query': query, 'provider': 'duckduckgo-public', 'found': 0, 'error': str(error)})
                break
    if not rows:
        if not attempts:
            warnings.append('链接发现失败：没有找到符合品类和来源条件的正文链接，尚未进入页面读取阶段。')
        else:
            warnings.append('页面读取未成功：已找到并尝试读取链接，但未取得符合条件的正文；请查看逐项原因。')
        warnings.append('搜索摘要不会作为原文证据。可补充公开讨论链接或配置 Brave Search。')
    if time.monotonic() >= deadline:
        warnings.append('已达到本轮网页采集时间预算，保留已获取内容。')
    return rows, {'status': 'empty' if not rows else 'partial' if len(rows) < limit or warnings else 'succeeded',
        'warnings': warnings, 'pages': attempts, 'excluded': excluded, 'searches': search_runs,
        'discovered': discovered, 'attempted': len(attempts), 'succeeded': len(rows), 'filtered': len(excluded),
        'discovery': ' / '.join(dict.fromkeys(x['provider'] for x in search_runs)) or 'seed-links',
        'strategy': 'external-search-then-read',
        'queries': [x['query'] for x in search_runs],
        'scope': '按有效页面数补位，失败不占成功目标；仅读取无需登录且允许采集的内容。社媒按帖文/公开摘要计数，未遍历完整评论；网页按页计数，不能当作独立买家评论。日期未知页面无法确认时间范围。'}

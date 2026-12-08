from datetime import datetime, timedelta, timezone

import pytest

from app.category_sources import SourceError
from app.reddit_browser import allowed_resource, blocked_reason, collect_reddit, post_url, _browser_lock

URL = 'https://www.reddit.com/r/carport/comments/abc/metal_carport/'
SETTINGS = {'keywords': ['metal carport'], 'days': 365, 'page_limit': 1,
            'comments_per_video': 30, 'seed_urls': []}


def post():
    stamp = datetime.now(timezone.utc).isoformat()
    return {'title': 'Metal carport snow failure', 'text': 'My metal carport roof collapsed after the first snow.',
            'published_at': stamp, 'post_id': 't3_abc', 'advertised_comments': 1500,
            'comments': [{'text': 'The installation manual needs clearer anchoring instructions.',
                'url': '/r/carport/comments/abc/comment/xyz/', 'published_at': stamp,
                'comment_id': 't1_xyz', 'parent_id': 't3_abc', 'is_op': True}]}


class Browser:
    def __init__(self, directory, progress):
        self.progress = progress

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def search(self, query):
        assert query == 'metal carport'
        return [{'url': URL}, {'url': URL + '?utm_source=search'}, {'url': 'https://private.example/thread'}]

    def post(self, url, limit):
        assert url == URL and limit == 30
        return post()


@pytest.mark.parametrize('url', ['http://www.reddit.com/r/x/comments/abc/',
    'https://reddit.com.evil.test/r/x/comments/abc/', 'https://127.0.0.1/r/x/comments/abc/',
    'https://user:password@reddit.com/r/x/comments/abc/', 'https://reddit.com:8443/r/x/comments/abc/',
    'https://www.reddit.com/search/?q=carport', 'https://www.reddit.com/user/someone/'])
def test_post_url_rejects_other_destinations(url):
    assert not post_url(url)


def test_post_url_normalizes_comment_to_thread():
    assert post_url('https://reddit.com/r/carport/comments/abc/metal_carport/comment/xyz/?x=1') == URL


def test_official_search_post_and_comments_are_independent_evidence(tmp_path):
    progress = []
    rows, result = collect_reddit(SETTINGS, tmp_path, lambda **v: progress.append(v), Browser)
    assert len(rows) == 2 and {x['kind'] for x in rows} == {'post', 'comment'}
    assert all(x['acquisition'] == 'official_browser' and x['source'] == 'reddit' for x in rows)
    comment = next(x for x in rows if x['kind'] == 'comment')
    assert comment['is_op'] and comment['parent'] == URL and comment['url'].endswith('/comment/xyz/')
    assert result['discovered'] == result['attempted'] == result['succeeded'] == 1
    assert result['scanned_comments'] == 1 and result['status'] == 'succeeded'
    assert result['pages'][0]['advertised_comments'] == 1500
    assert result['pages'][0]['loaded_comments'] == 1
    assert progress[0]['phase'] == 'searching'


def test_dates_and_deleted_comments_are_filtered(tmp_path):
    class Dated(Browser):
        def post(self, *_):
            data = post()
            data['published_at'] = (datetime.now(timezone.utc) - timedelta(days=500)).isoformat()
            data['comments'] += [{**data['comments'][0], 'comment_id': 't1_deleted', 'text': '[deleted]'}]
            return data
    rows, result = collect_reddit(SETTINGS, tmp_path, session_factory=Dated)
    assert len(rows) == 1 and rows[0]['kind'] == 'comment'
    assert result['filtered_comments'] == 1


def test_verification_is_not_empty_search_success_and_no_retry(tmp_path):
    class Challenge(Browser):
        def search(self, _):
            raise SourceError('Reddit 要求人工验证。', fatal=True)
    rows, result = collect_reddit(SETTINGS, tmp_path, session_factory=Challenge)
    assert not rows and result['status'] == 'verification_required'
    assert result['attempted'] == 0 and '人工验证' in result['error']


def test_access_denied_preserves_already_read_records(tmp_path):
    class Partial(Browser):
        def search(self, _):
            return [{'url': URL}, {'url': URL.replace('/abc/', '/def/')}]

        def post(self, url, limit):
            if '/def/' in url:
                raise SourceError('Reddit 拒绝了当前浏览器连接。', fatal=True)
            return post()
    rows, result = collect_reddit({**SETTINGS, 'page_limit': 2}, tmp_path, session_factory=Partial)
    assert len(rows) == 2 and result['status'] == 'partial'
    assert result['attempted'] == 2 and result['succeeded'] == 1


def test_browser_profile_not_shared_with_concurrent_collection(tmp_path):
    with _browser_lock:
        rows, result = collect_reddit(SETTINGS, tmp_path, session_factory=Browser)
    assert not rows and result['status'] == 'failed' and '正在运行' in result['error']


def test_challenge_and_network_denial_distinct():
    assert '人工验证' in blocked_reason('Prove your humanity. Complete the challenge below.')
    assert '拒绝' in blocked_reason("You've been blocked by network security.")
    assert not blocked_reason('Metal carport discussion and owner replies')


@pytest.mark.parametrize('url', ['http://www.reddit.com/', 'https://reddit.com.attacker.test/',
    'https://127.0.0.1/admin', 'https://169.254.169.254/latest/meta-data/',
    'https://user:secret@www.reddit.com/', 'https://www.reddit.com:8443/'])
def test_browser_resource_requests_reject_arbitrary_destinations(url):
    assert not allowed_resource(url)


def test_browser_allows_reddit_static_and_normal_challenge_resources():
    assert allowed_resource('https://www.reddit.com/search/?q=metal+carport')
    assert allowed_resource('https://www.redditstatic.com/script.js')
    assert allowed_resource('https://newassets.hcaptcha.com/captcha.js')

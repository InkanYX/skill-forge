"""Related Walmart links: reproducible text evidence and local image matching."""
import io
import json
import re
import time
from collections import Counter
from urllib.parse import urlsplit

from PIL import Image, ImageOps, ImageStat
from sqlalchemy import select

from app.competitor_monitor_models import MonitorRun
from app.monitor_images import features, local_match

STOP = set('a an the and or for with of in on to by from this that is are it its your our new outdoor '
           'heavy duty premium quality durable product products piece pack set inch inches ft feet'.split())


def tokens(value):
    value = re.sub(r'\bcar[ -]+ports?\b', 'carport', value.casefold())
    return [v[:-1] if v.endswith('s') and not v.endswith(('ss', 'us')) else v
        for v in re.findall(r'(?<![a-z0-9])[a-z][a-z0-9]+', value) if v not in STOP and len(v) > 2]


def source_profile(session, target, scope='mine'):
    """First identified, enriched observation is immutable even after later edits."""
    from app.competitor_monitor import monitor_read
    fallback = enriched_fallback = None
    settings = json.loads(target.settings)
    for run in session.scalars(monitor_read(select(MonitorRun).where(MonitorRun.target_id == target.id,
            MonitorRun.owner_id == target.owner_id, MonitorRun.status.in_(('succeeded', 'partial')))
            .order_by(MonitorRun.created_at, MonitorRun.id), scope)):
        obs = json.loads(run.observation)
        snapshot = json.loads(run.snapshot)
        if snapshot.get('url') != target.url or any(snapshot.get(k, '') != settings.get(k, '') for k in ('variant', 'seller_id')):
            continue
        if obs.get('item_id') and str(obs['item_id']) != target.item_id: continue
        if not obs.get('identity_verified') or not obs.get('title') or not obs.get('images'): continue
        profile = {'target_id': target.id, 'run_id': run.id, 'item_id': target.item_id,
            'platform': target.platform, 'url': target.url, 'title': obs['title'],
            'brand': obs.get('brand') or json.loads(target.settings).get('brand', ''),
            'bullets': obs.get('bullets', []), 'images': obs['images'][:20],
            'observed_at': obs.get('observed_at') or run.created_at,
            'gallery_complete': bool(obs.get('gallery_complete')), 'enriched': bool(obs.get('profile_version'))}
        if profile['enriched'] and profile['bullets']: return profile
        if profile['enriched'] and enriched_fallback is None: enriched_fallback = profile
        if fallback is None: fallback = profile
    return enriched_fallback or fallback


def public_profile(profile, scope='mine'):
    if not profile: return None
    from app.competitor_monitor import _file_url
    return {**{k: v for k, v in profile.items() if k != 'images'},
        'images': [{'position': v.get('position', i+1),
            'preview_url': _file_url(profile['target_id'], v['file'], scope)}
            for i, v in enumerate(profile['images'])]}


def queries(profile, keywords=None):
    """Broad discovery must not exclude a candidate just because its brand changed."""
    if keywords:
        base = list(dict.fromkeys(v.strip() for v in keywords if v.strip()))[:2]
    else:
        words = list(dict.fromkeys(tokens(profile['title'])))
        brand_words = set(tokens(profile['brand']))
        words = [v for v in words if v not in brand_words]
        base = [' '.join(words[:6])]
        common = Counter(tokens(' '.join(profile.get('bullets', []))))
        detail = [v for v, _ in common.most_common() if v not in brand_words and v not in words[:2]][:2]
        alternate = ' '.join(list(dict.fromkeys(words[:2] + detail)))
        if alternate and alternate != base[0]: base.append(alternate)
    result = ([{'brand': profile['brand'], 'keyword': (profile['brand'] + ' ' + base[0]).strip(),
                'route': 'related_brand_text'}] if profile['brand'] and base and base[0] else [])
    result += [{'brand': '', 'keyword': value, 'route': 'related_broad'} for value in base if value]
    return result[:3]


def text_evidence(profile, candidate):
    left = set(tokens(profile['title'] + ' ' + ' '.join(profile.get('bullets', []))))
    right = set(tokens(candidate['title'] + ' ' + ' '.join(candidate.get('bullets', []))))
    # Dice overlap is a retrieval heuristic, never a probability of identical products.
    overlap = sorted(left & right)
    score = 2 * len(overlap) / max(1, len(left) + len(right))
    norm = lambda v: re.sub(r'\W+', '', v.casefold())
    brand = 'same' if profile['brand'] and candidate.get('brand') and norm(profile['brand']) == norm(candidate['brand']) else (
        'different' if profile['brand'] and candidate.get('brand') else 'unknown')
    sizes = lambda s: set(re.findall(r'\b\d+(?:\.\d+)?\s*[x×]\s*\d+(?:\.\d+)?(?:\s*[x×]\s*\d+(?:\.\d+)?)?', s.casefold()))
    a, b = sizes(profile['title']), sizes(candidate['title'])
    return {'brand': brand, 'text_overlap': round(score, 3), 'shared_terms': overlap[:12],
        'spec_difference': bool(a and b and {re.sub(r'\s+', '', v).replace('×', 'x') for v in a} !=
            {re.sub(r'\s+', '', v).replace('×', 'x') for v in b})}


def pair_match(left, right, a, b):
    if a['sha256'] == b['sha256'] or a['pixels'] == b['pixels']:
        return {'kind': 'exact', 'method': 'file' if a['sha256'] == b['sha256'] else 'pixels'}
    distance = (int(a['phash'], 16) ^ int(b['phash'], 16)).bit_count()
    # Flat placeholders and blank backgrounds must not count as perceptual matches.
    def informative(raw):
        with Image.open(io.BytesIO(raw)) as image:
            gray = ImageOps.exif_transpose(image).convert('L').resize((128, 128))
            return ImageStat.Stat(gray).stddev[0] >= 12
    if not informative(left) or not informative(right): return None
    if distance <= 6:
        return {'kind': 'similar', 'method': 'phash', 'distance': distance}
    for first, second in ((left, right), (right, left)):
        detail = local_match(first, second)
        if detail.get('valid_region') and detail.get('inliers', 0) >= 20 and detail.get('inlier_ratio', 0) >= .5 and detail.get('area_ratio', 0) >= .1:
            return {'kind': 'similar', 'method': 'local_features', 'inliers': detail['inliers']}
    return None


def compare_candidate(profile, row, destination, checkpoint, reader_factory=None):
    """Keep downloaded evidence locally. All image requests are pinned and host-scoped."""
    from app.category_sources import PublicReader
    from app.monitor_collector import IMAGE_HOSTS
    evidence = text_evidence(profile, row)
    root = destination.parents[1] / 'competitor-monitor' / profile['target_id']
    source = []
    source_bytes = 0
    for image in profile['images']:
        path = (root / image['file']).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file(): continue
        try:
            if path.stat().st_size > 20*1024*1024 or source_bytes + path.stat().st_size > 100*1024*1024: continue
            raw = path.read_bytes()
            source_bytes += len(raw)
            feature = features(raw)
            if feature['sha256'] != image['features']['sha256']: continue
            source.append((image, raw, feature))
        except Exception: continue
    matches, downloaded, warnings = [], [], []
    checked, expected = 0, len(profile['images']) * len(row.get('images', [])[:20])
    reader = (reader_factory or PublicReader)()
    deadline = time.monotonic() + 45
    try:
        for index, url in enumerate(row.get('images', [])[:20]):
            checkpoint()
            if time.monotonic() >= deadline:
                warnings.append('本商品图片比较达到时间上限。'); break
            try:
                parsed = urlsplit(url)
                if parsed.scheme != 'https' or parsed.hostname not in IMAGE_HOSTS['walmart'] or parsed.port not in (None, 443) or parsed.username or parsed.password:
                    raise ValueError('Invalid image host')
                raw, _, _ = reader.get(url, limit=20*1024*1024, redirects=0)
                feature = features(raw)
                if min(feature['width'], feature['height']) < 160: raise ValueError('Too small')
                key = f"candidate-{row['item_id']}-{index+1:03}.bin"
                (destination / key).write_bytes(raw)
                downloaded.append({'position': index+1, 'file': key})
                for image, original, original_feature in source:
                    checkpoint()
                    if time.monotonic() >= deadline: break
                    checked += 1
                    match = pair_match(original, raw, original_feature, feature)
                    if match: matches.append({**match, 'source_file': image['file'], 'candidate_file': key,
                        'source_position': image.get('position'), 'candidate_position': index+1})
            except Exception as error:
                from app.monitor_collector import CollectionError
                if isinstance(error, CollectionError): raise
                warnings.append(f'第 {index+1} 张图片未完成下载或比较。')
    finally: reader.close()
    matches.sort(key=lambda m: m['kind'] != 'exact')
    complete = bool(expected and checked == expected and row.get('gallery_complete') and profile.get('gallery_complete'))
    image_kind = 'exact' if any(m['kind'] == 'exact' for m in matches) else 'similar' if matches else 'none' if complete else 'unverified'
    strong_text = evidence['text_overlap'] >= .36 and len(evidence['shared_terms']) >= 3
    related = image_kind in ('exact', 'similar') or strong_text or evidence['brand'] == 'same' and len(evidence['shared_terms']) >= 2
    reasons = []
    if evidence['brand'] == 'same': reasons.append('详情页品牌相同')
    elif evidence['brand'] == 'different': reasons.append('品牌不同，仍保留图片和文案关联证据')
    if evidence['shared_terms']: reasons.append('标题/主要特征共同词：' + ', '.join(evidence['shared_terms'][:6]))
    if image_kind == 'exact': reasons.append('发现文件或像素完全相同的图片')
    elif image_kind == 'similar': reasons.append('发现疑似相似图片，需并排复核')
    if evidence['spec_difference']: reasons.append('标题规格存在差异，请核对尺寸或配置')
    if not source: warnings.append('来源图片证据缺失，未作图片相似性结论。')
    row.update(status='matched' if related else 'review', reason='；'.join(reasons) or '暂未发现足够关联证据。',
        similarity={**evidence, 'level': 'high' if image_kind == 'exact' else 'possible' if related else 'insufficient',
            'image_status': image_kind, 'matches': matches[:6], 'checked_pairs': checked, 'expected_pairs': expected,
            'coverage': 'complete' if complete else 'partial', 'warnings': warnings},
        local_images=downloaded)
    return row

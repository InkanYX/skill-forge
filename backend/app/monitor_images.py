"""Deterministic image evidence, set changes and conservative reuse review."""
import hashlib
import io
import time
from PIL import Image, ImageOps
from app.image_provider import MAX_IMAGE, MAX_PIXELS

ALGORITHM = 'monitor-images-v1'


def features(raw):
    if not raw or len(raw) > MAX_IMAGE:
        raise ValueError('图片为空或超过20MB。')
    with Image.open(io.BytesIO(raw)) as original:
        if original.format not in ('PNG', 'JPEG', 'WEBP') or original.width * original.height > MAX_PIXELS:
            raise ValueError('图片格式不支持或超过2000万像素。')
        image = ImageOps.exif_transpose(original).convert('RGBA')
        image.load()
    pixels = hashlib.sha256(f'{image.width}x{image.height}:RGBA:'.encode()+image.tobytes()).hexdigest()
    # OpenCV is a locked dependency. DCT and ORB never call a remote model.
    import cv2
    import numpy as np
    rgb = Image.new('RGB', image.size, 'white')
    rgb.paste(image, mask=image.getchannel('A'))
    gray = np.array(rgb.convert('L').resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float32)
    dct = cv2.dct(gray)[:8, :8]
    threshold = float(np.median(dct.flatten()[1:]))
    phash = sum(int(value > threshold) << index for index, value in enumerate(dct.flatten()))
    return {'sha256': hashlib.sha256(raw).hexdigest(), 'pixels': pixels,
        'phash': f'{phash:016x}', 'width': image.width, 'height': image.height}


def local_match(left, right):
    import cv2
    import numpy as np
    def gray(raw):
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert('L')
            image.thumbnail((1600, 1600))
            return np.array(image)
    a, b = gray(left), gray(right)
    orb = cv2.ORB_create(nfeatures=1800, WTA_K=2)
    ka, da = orb.detectAndCompute(a, None); kb, db = orb.detectAndCompute(b, None)
    if da is None or db is None or len(ka) < 20 or len(kb) < 20:
        return {'informative': False, 'inliers': 0}
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    matches = [pair[0] for pair in pairs if len(pair)==2 and pair[0].distance < .75*pair[1].distance]
    if len(matches) < 4:
        return {'informative': True, 'inliers': 0}
    src = np.float32([ka[m.queryIdx].pt for m in matches]).reshape(-1, 1, 2)
    dst = np.float32([kb[m.trainIdx].pt for m in matches]).reshape(-1, 1, 2)
    matrix, mask = cv2.findHomography(src, dst, cv2.RANSAC, 3)
    if matrix is None or mask is None or not np.isfinite(matrix).all():
        return {'informative': True, 'inliers': 0}
    corners = np.float32([[0,0],[a.shape[1],0],[a.shape[1],a.shape[0]],[0,a.shape[0]]]).reshape(-1,1,2)
    projected = cv2.perspectiveTransform(corners, matrix).reshape(-1,2)
    area = abs(cv2.contourArea(projected))/(b.shape[0]*b.shape[1])
    inside = bool(np.all(projected >= -3) and np.all(projected[:,0] <= b.shape[1]+3) and np.all(projected[:,1] <= b.shape[0]+3))
    return {'informative': True, 'inliers': int(mask.sum()), 'inlier_ratio': float(mask.mean()),
        'area_ratio': float(area), 'valid_region': inside and cv2.isContourConvex(projected),
        'region': [[round(float(x)/b.shape[1],4), round(float(y)/b.shape[0],4)] for x,y in projected]}


def compare_gallery(current, previous, tolerance=4):
    """Only compare complete inventories, and preserve positions to detect reorder."""
    a, b = current.get('images', []), previous.get('images', [])
    if not current.get('gallery_complete') or not previous.get('gallery_complete'):
        return {'status': 'unverified', 'reason': '画廊未完整采集，不判定图片已恢复或没有变化。'}
    used, changes = set(), []
    for index, item in enumerate(a):
        exact = next((i for i, old in enumerate(b) if i not in used and item['features']['pixels']==old['features']['pixels']), None)
        near = [] if exact is not None else [(i, (int(item['features']['phash'],16)^int(old['features']['phash'],16)).bit_count()) for i,old in enumerate(b) if i not in used]
        closest = min(near, key=lambda x:x[1]) if near else None
        matched = exact if exact is not None else closest[0] if closest and closest[1] <= tolerance else None
        if matched is None:
            changes.append({'kind':'added_or_replaced', 'position':index+1, 'current':item['file']})
        else:
            used.add(matched)
            if matched != index:
                changes.append({'kind':'reordered', 'position':index+1, 'previous_position':matched+1,
                    'current':item['file'], 'previous':b[matched]['file']})
            if exact is None:
                # Perceptual closeness is not proof of no change: show for review.
                changes.append({'kind':'review_difference', 'position':index+1,
                    'current':item['file'], 'previous':b[matched]['file'], 'phash_distance':closest[1]})
    changes.extend({'kind':'removed', 'previous_position':i+1, 'previous':old['file']} for i,old in enumerate(b) if i not in used)
    return {'status':'changed' if changes else 'unchanged', 'changes':changes,
        'previous_count':len(b), 'current_count':len(a)}


def compare_references(images, references, read, budget=2000, seconds=75):
    if not references:
        return {'status':'unconfigured', 'coverage':'unconfigured', 'findings':[]}
    findings, completed, uncertain = [], 0, False
    deadline=time.monotonic()+seconds
    for image in images:
        raw = None
        for ref in references:
            if completed >= budget or time.monotonic()>=deadline:
                return {'status':'review_required' if findings else 'unverified', 'coverage':'partial',
                    'findings':findings, 'completed_pairs':completed, 'expected_pairs':len(images)*len(references), 'reason':'比较预算已用尽。'}
            completed += 1
            f, r = image['features'], ref['features']
            exact = 'exact_file_match' if f['sha256']==r['sha256'] else 'exact_pixel_match' if f['pixels']==r['pixels'] else None
            detail = {}
            distance = (int(f['phash'],16)^int(r['phash'],16)).bit_count()
            if not exact:
                raw = raw or read(image['file'])
                detail = local_match(read(ref['file']), raw)
                uncertain |= not detail['informative']
            candidate = not exact and (distance <= 8 or detail.get('valid_region') and detail.get('inliers',0)>=20 and detail.get('inlier_ratio',0)>=.5 and detail.get('area_ratio',0)>=.1)
            if exact or candidate:
                findings.append({'reference_id':ref['id'], 'reference_name':ref['name'], 'image':image['file'],
                    'reference_file':ref['file'], 'match_type':exact or 'review_required', 'phash_distance':distance,
                    'local':detail})
    return {'status': 'exact_match' if any(f['match_type'].startswith('exact_') for f in findings) else 'review_required' if findings or uncertain else 'no_match_found',
        'coverage':'complete', 'findings':findings, 'completed_pairs':completed, 'expected_pairs':len(images)*len(references),
        'reason':'非精确命中仅供人工复核；低信息图片不能排除复用。' if uncertain else ''}

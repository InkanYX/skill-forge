"""Resolve explicitly selected revision assets and compose without regenerating them."""
import hashlib
import io
import json

from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from app.image_provider import GenerationError, MAX_IMAGE


class RevisionAsset(BaseModel):
    material_id: str
    usage: str = Field(min_length=1, max_length=1000)
    # Normalized [left, top, right, bottom]; fit inside without stretching/cropping.
    box: tuple[float, float, float, float] | None = None


def prepare_assets(storage, directory, profile, plan, project_id, materials, reads, artwork):
    from app.creation_materials import material_path, generation_reference
    if plan.image_mode == 'composite' and not plan.selected_assets:
        raise GenerationError('原图合成未选择具体素材，未提交生图。')
    if not plan.selected_assets:
        return ''
    if not profile['revision_context'].get('read_uploaded_materials'):
        raise GenerationError('本轮未授权读取产品资料，不能将上传文件用于作图。')
    lookup = {item['id']: item for item in materials}
    viewed = {item['material_id'] for item in reads if item.get('method') == 'image'}
    selected, content = [], []
    for asset in plan.selected_assets:
        item = lookup.get(asset.material_id)
        if not item or asset.material_id not in viewed:
            raise GenerationError('选用素材不在本轮已查看的授权资料中，请先查看再选用。')
        if not item['media_type'].startswith('image/'):
            raise GenerationError('作图素材需选择上传的实际图片；PDF 可用于分析，不能冒充图片原件。')
        if any(entry['material_id'] == asset.material_id for entry in selected):
            raise GenerationError('同一素材重复选用，请合并用途后重试。')
        box = asset.box
        if plan.image_mode == 'composite' and (box is None or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)):
            raise GenerationError('原图合成缺少有效放置区域，请说明放置位置。')
        try:
            raw = material_path(storage, project_id, asset.material_id).read_bytes()
        except OSError:
            raise GenerationError('选定的素材原件缺失，未改用其他图片。') from None
        if hashlib.sha256(raw).hexdigest() != item['digest']:
            raise GenerationError('选定的素材原件已改变，未改用其他图片。')
        prepared = generation_reference(raw)
        content.append(prepared)
        selected.append({'material_id': asset.material_id, 'name': item['name'],
            'usage': asset.usage, 'role': 'product', 'box': box,
            'original_sha256': item['digest'], 'sha256': hashlib.sha256(prepared).hexdigest()})
    manifest = [{'role': 'edit_target', 'usage': 'Current artwork; edit this canvas.',
                 'sha256': hashlib.sha256(artwork).hexdigest()}, *selected]
    for index, raw in enumerate(content, start=2):
        (directory / f'reference-{index}.png').write_bytes(raw)
    profile.update(reference_manifest=manifest, revision_assets=selected, revision_image_mode=plan.image_mode)
    (directory / 'revision-assets.json').write_text(json.dumps({'mode': plan.image_mode,
        'references': manifest}, ensure_ascii=False, indent=2), encoding='utf-8')
    if plan.image_mode == 'composite':
        return ''
    return '\n\nActual image inputs (all supplied with this edit request):\n' + '\n'.join(
        f'Image {i}: {entry["usage"]}' for i, entry in enumerate(manifest, start=1))


def compose_assets(directory, profile, prompt, reference):
    """Paste actual asset pixels, keeping aspect ratio/alpha and preserving the canvas."""
    if any((directory / ('result.' + ext)).exists() for ext in ('png', 'jpg', 'webp')):
        raise GenerationError('结果文件已存在，未覆盖原图。', True)
    refs = reference if isinstance(reference, list) else [reference]
    assets = profile.get('revision_assets', [])
    if not assets or len(refs) != len(assets) + 1:
        raise GenerationError('合成素材不完整，未替换成无参考生图。')
    with Image.open(io.BytesIO(refs[0])) as source:
        canvas = ImageOps.exif_transpose(source).convert('RGBA')
    placements = []
    for raw, asset in zip(refs[1:], assets):
        if hashlib.sha256(raw).hexdigest() != asset['sha256']:
            raise GenerationError('合成素材校验失败，未使用其他图片。')
        box = asset.get('box')
        if box is None or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
            raise GenerationError('合成位置无效。')
        left, top, right, bottom = [round(v * canvas.size[i % 2]) for i, v in enumerate(box)]
        if right <= left or bottom <= top:
            raise GenerationError('合成区域过小。')
        with Image.open(io.BytesIO(raw)) as source:
            layer = ImageOps.exif_transpose(source).convert('RGBA')
        layer = ImageOps.contain(layer, (right-left, bottom-top), Image.Resampling.LANCZOS)
        x, y = left + (right-left-layer.width)//2, top + (bottom-top-layer.height)//2
        canvas.alpha_composite(layer, (x, y))
        placements.append({'material_id': asset['material_id'], 'pixels': [x, y, layer.width, layer.height]})
    stream = io.BytesIO()
    canvas.save(stream, 'PNG')
    raw = stream.getvalue()
    if len(raw) > MAX_IMAGE:
        raise GenerationError('合成结果超过图片保存上限，未覆盖原图。')
    (directory / 'prompt.txt').write_text(prompt, encoding='utf-8')
    (directory / 'result.png').write_bytes(raw)
    preview = Image.new('RGBA', canvas.size, 'white')
    preview.alpha_composite(canvas)
    preview.thumbnail((1024, 1024))
    preview.convert('RGB').save(directory / 'preview.jpg', 'JPEG', quality=75, optimize=True)
    result = {'method': 'local_composite', 'mode': 'composite', 'image_api_called': False,
        'native_pixels': list(canvas.size), 'native_format': 'png', 'output_file': 'result.png',
        'output_sha256': hashlib.sha256(raw).hexdigest(), 'placements': placements,
        'references': profile['reference_manifest'], 'review': {'status': 'pending'}}
    (directory / 'execution.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result

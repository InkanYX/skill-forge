import io

import pytest
from fastapi import HTTPException
from PIL import Image

from app.creation_materials import inspect_material, generation_reference, MAX_REFERENCE_BYTES


def test_camera_jpg_above_twenty_megapixels_retains_original():
    output = io.BytesIO()
    with Image.new('RGB', (6000, 4000), '#a2b5c8') as image:
        image.save(output, format='JPEG')
    raw = output.getvalue()
    assert inspect_material(raw, '实拍.JPG') == (raw, 'image/jpeg', 1)


def test_broken_jpg_reports_decode_failure():
    with pytest.raises(HTTPException) as error:
        inspect_material(b'not a jpeg', 'broken.jpg')
    assert error.value.status_code == 422
    assert '无法解码' in error.value.detail


def test_camera_mpo_with_jpg_extension_retains_original():
    output = io.BytesIO()
    with Image.new('RGB', (100, 80), '#a2b5c8') as first, Image.new('RGB', (100, 80), '#c8b5a2') as second:
        first.save(output, format='MPO', save_all=True, append_images=[second])
    raw = output.getvalue()
    with Image.open(io.BytesIO(raw)) as image:
        assert image.format == 'MPO'
    assert inspect_material(raw, 'camera.jpg') == (raw, 'image/jpeg', 1)


def test_oversized_jpg_reports_pixel_limit(monkeypatch):
    from app import creation_materials
    monkeypatch.setattr(creation_materials, 'MAX_MATERIAL_PIXELS', 100)
    output = io.BytesIO()
    with Image.new('RGB', (11, 10)) as image:
        image.save(output, format='JPEG')
    with pytest.raises(HTTPException) as error:
        inspect_material(output.getvalue(), 'large.jpeg')
    assert '8000 万像素' in error.value.detail


def test_generation_reference_scales_large_camera_jpg_without_changing_original():
    output = io.BytesIO()
    Image.new('RGB', (6000, 4000), '#a2b5c8').save(output, 'JPEG')
    raw = output.getvalue()
    result = generation_reference(raw)
    assert len(result) <= MAX_REFERENCE_BYTES == 10 * 1024 * 1024
    with Image.open(io.BytesIO(result)) as image:
        assert image.format == 'PNG'
        assert image.width * image.height <= 20_000_000
        assert abs(image.width / image.height - 1.5) < .001
    with Image.open(io.BytesIO(raw)) as image:
        assert image.size == (6000, 4000)


def test_generation_reference_accepts_mpo_primary_frame():
    output = io.BytesIO()
    Image.new('RGB', (100, 80), 'red').save(output, 'MPO', save_all=True,
        append_images=[Image.new('RGB', (100, 80), 'blue')])
    result = generation_reference(output.getvalue())
    with Image.open(io.BytesIO(result)) as image:
        assert image.format == 'PNG' and image.size == (100, 80)
        assert image.getpixel((50, 40))[0] > 240


def test_generation_reference_reduces_bytes_and_retains_alpha(monkeypatch):
    from app import creation_materials
    monkeypatch.setattr(creation_materials, 'MAX_REFERENCE_BYTES', 5000)
    image = Image.effect_noise((300, 200), 100).convert('RGBA')
    image.putalpha(120)
    output = io.BytesIO(); image.save(output, 'PNG')
    assert len(output.getvalue()) > 5000
    result = generation_reference(output.getvalue())
    assert len(result) <= 5000
    with Image.open(io.BytesIO(result)) as final:
        assert final.width < 300 and final.mode == 'RGBA'

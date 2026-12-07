import importlib.util
from pathlib import Path


path = Path(__file__).resolve().parents[1] / 'resources/builtin-skills/premium-product-image-workflow/scripts/lint_product_prompt.py'
spec = importlib.util.spec_from_file_location('scene_prompt_lint', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_main_scene_accepts_purpose_props_and_negative_exclusions():
    prompt = ('Create a carport in a landscaped driveway. Include an unbranded car at a realistic scale. '
              'Do not add people, text, logos or badges. Output: square PNG.')
    assert module.lint(prompt, 'main-image') == []


def test_main_scene_rejects_affirmative_people_or_title_requests():
    for instruction in ('Add a person beside the carport.', 'Place title text above the product.'):
        issues = module.lint(instruction + '\nOutput: PNG.', 'main-image')
        assert any(level == 'error' for level, _ in issues)

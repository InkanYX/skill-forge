"""Verify staged ecom contracts without calling model providers."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from app.creation_projects import Brief
from app.image_workflows import definitions, normalize, canvas

catalog = next(item for item in definitions() if item['id'] == 'ecom-details-image')
assert catalog['defaults']['template'] == 'auto'
assert len(catalog['templates']) == 25
assert 'ecom_template' in Brief.model_json_schema()['$defs']['Shot']['properties']
single = normalize({'mode': 'isolated', 'workflow': 'ecom-details-image', 'options': {
    'scope': 'single', 'template': '04-detail-macro', 'purpose': 'material', 'canvas': '2400x1350'}})
assert canvas(single) == '2400x1350'
print('Ecom verified: single-image scope, 25 templates, automatic defaults, per-shot overrides; paid calls=0.')

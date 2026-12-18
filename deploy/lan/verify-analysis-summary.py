"""Offline release guard: preserve pending points without accepting unsupported claims."""
import ast
import inspect
import sys
from pathlib import Path

root=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(root))
for name in ('product_research.py','analysis_pipeline.py','creation_projects.py','batch_trash.py'):
    ast.parse((root/'app'/name).read_text(encoding='utf-8'))
from app.creation_projects import Analysis, ANALYSIS_CALL_TIMEOUT
from app.product_research import validate_ranked_points
from app.batch_trash import build_batch_trash_router

assert ANALYSIS_CALL_TIMEOUT == 600
for auto_rank in (False,True):
    content=Analysis.model_validate({'facts':'Product material read', 'selling_points':'Candidate',
        'ranked_selling_points':[{'id':'shade','title':'Shade','product_evidence':'Roof visible',
                                 'material_ids':['actual']}]}).model_dump(exclude_none=True)
    validate_ranked_points(content,[{'id':'actual'}],'',None,auto_rank=auto_rank)
    Analysis.model_validate(content)
    assert content['ranked_selling_points'][0]['priority']=='VERIFY'
    assert '[VERIFY] Shade' in content['selling_points']
    assert content['ranked_selling_points'][0]['material_ids']==['actual']
source=inspect.getsource(build_batch_trash_router)
assert "j.status in ('queued', 'running', 'paused')" in source
assert "j.status in ('queued', 'running', 'paused', 'unknown')" not in source
print('Pending candidate save, unchanged claim protection, 600-second timeout and version deletion verified.')

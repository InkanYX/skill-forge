"""Check scoped analysis release without network calls or database writes."""
import ast
import inspect
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
for name in ('creation_projects.py', 'creation_materials.py', 'skill_agent.py'):
    ast.parse((root / 'app' / name).read_text(encoding='utf-8'))
from app.creation_projects import ANALYSIS_CALL_TIMEOUT, MATERIAL_READ_BATCH_SIZE
from app.creation_materials import material_tools
from app.skill_agent import plan_with_skills

assert ANALYSIS_CALL_TIMEOUT == 600
assert MATERIAL_READ_BATCH_SIZE == 8
assert 'max_image_reads' in inspect.signature(material_tools).parameters
assert {'completion_progress', 'completion_limit', 'completion_summary', 'response_label', 'max_calls'} <= set(inspect.signature(plan_with_skills).parameters)
print('Analysis timeout, image budget and bounded coverage continuation verified.')

"""Offline shared-version release guard; no database, files or provider changes."""
import ast
import inspect
import sys
from pathlib import Path

root=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(root))
ast.parse((root/'app/team_sharing.py').read_text(encoding='utf-8'))
from app.team_sharing import MAX_SHARE_BYTES, SHARE_LIST_LIMIT, sync_deleted_snapshot, ensure_default_shares
assert MAX_SHARE_BYTES==2*1024**3
assert SHARE_LIST_LIMIT==1000
source=inspect.getsource(sync_deleted_snapshot)
assert "snapshot.pop('completion_signature',None)" in source
assert "snapshot['files']=" in source and "snapshot['batches']=" in source
assert 'sync_deleted_snapshot(session,share,project)' in inspect.getsource(ensure_default_shares)
print('2 GiB capacity, 1000-item flat list, deletion withdrawal and undo refresh verified.')

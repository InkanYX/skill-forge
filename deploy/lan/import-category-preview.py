"""One-time additive import of local research; never replace production rows."""
import json
import os
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.category_research import CategoryStudy, now
from app.database import UserAccount, AdminIntegration, database_url, make_engine
from app.model_configs import FileConfigStore
from cryptography.fernet import Fernet


def main():
    root = Path(sys.argv[1])
    snapshot = root / '.cache/category-research-local/research.sqlite'
    if not snapshot.is_file():
        print(json.dumps({'research_imported': 0, 'local_snapshot': False}))
        return
    source = make_engine('sqlite:///file:' + snapshot.as_posix() + '?mode=ro&uri=true')
    target = make_engine(database_url())
    added = skipped = 0
    integrations = []
    try:
        with Session(source) as incoming, Session(target) as outgoing, outgoing.begin():
            owners = set(outgoing.scalars(select(UserAccount.id)))
            for row in incoming.scalars(select(CategoryStudy)):
                if row.owner_id not in owners or outgoing.get(CategoryStudy, row.id) is not None:
                    skipped += 1
                    continue
                data = json.loads(row.content)
                data.pop('pending_product', None)
                data.pop('pending_sources', None)
                data.pop('collection_round', None)
                active = row.status in ('queued', 'running')
                outgoing.add(CategoryStudy(id=row.id, owner_id=row.owner_id, title=row.title,
                    status='failed' if active else row.status, action=row.action,
                    error='从本地迁移后保留已保存内容，请手动继续；未自动重发任务。' if active else row.error,
                    content=json.dumps(data, ensure_ascii=False), created_at=row.created_at, updated_at=now()))
                added += 1
            # The preview's team source configuration was previously local-only.
            # Preserve any production override; re-encrypt missing sources using
            # production key material without printing or exporting plaintext.
            for provider in ('youtube', 'brave'):
                if outgoing.get(AdminIntegration, provider) is not None:
                    continue
                row = incoming.get(AdminIntegration, provider)
                if row is None or not row.encrypted_key:
                    continue
                local_key = root / '.cache/category-research-local/data/admin-integrations/config-encryption.key'
                key = Fernet(local_key.read_bytes()).decrypt(row.encrypted_key.encode())
                destination = FileConfigStore(Path(os.environ['SKILL_FORGE_DATA_DIR']) / 'admin-integrations')
                if not destination.key_path.is_file() and outgoing.scalar(select(AdminIntegration.id).where(
                        AdminIntegration.encrypted_key != '').limit(1)):
                    raise RuntimeError('Production integration encryption key is missing; restore it before import.')
                cipher = destination._cipher()
                encrypted = cipher.encrypt(key).decode()
                if cipher.decrypt(encrypted.encode()) != key:
                    raise RuntimeError('Imported integration verification failed.')
                outgoing.add(AdminIntegration(id=provider, enabled=row.enabled, revision=1, encrypted_key=encrypted))
                integrations.append(provider)
        print(json.dumps({'research_imported': added, 'existing_or_unknown_owner_skipped': skipped,
                          'missing_team_integrations_imported': integrations}))
    finally:
        source.dispose()
        target.dispose()


if __name__ == '__main__':
    main()

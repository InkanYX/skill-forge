"""Only shared MCP credentials; private account connections are never read here."""
from sqlalchemy.orm import Session
from app.database import AdminIntegration
from app.model_configs import FileConfigStore

_runtime = None


def configure(engine, directory):
    global _runtime
    _runtime = (engine, FileConfigStore(directory / 'admin-integrations')) if engine else None


def stored_key(provider):
    if _runtime is None:
        return None
    engine, store = _runtime
    with Session(engine) as session:
        row = session.get(AdminIntegration, provider)
        if row is None:
            return None  # Preserve existing environment configuration until overridden.
        if not row.enabled:
            return ''
        if row.encrypted_key and not store.key_path.is_file():
            return ''
        try:
            return store._cipher().decrypt(row.encrypted_key.encode()).decode() if row.encrypted_key else ''
        except Exception:
            return ''  # Never silently use an older environment key on decryption failure.

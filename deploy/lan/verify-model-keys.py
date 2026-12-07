"""Read-only deployment verification; outputs counts, never credentials."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from dotenv import dotenv_values
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import ImageConfiguration, database_url, data_directory, make_engine
from app.image_configurations import ImageConfigStore


def main():
    expected = dotenv_values(os.environ['SKILL_FORGE_DEPLOYMENT_ENV'])
    directory = data_directory()
    if database_url() != expected.get('DATABASE_URL') or directory.resolve() != Path(expected['SKILL_FORGE_DATA_DIR']).resolve():
        raise RuntimeError('Deployment environment mismatch.')
    engine = make_engine(database_url())
    try:
        store = ImageConfigStore(engine, directory)
        with Session(engine) as session:
            rows = list(session.scalars(select(ImageConfiguration)))
            saved = sum(bool(row.encrypted_api_key) for row in rows)
            for row in rows:
                if row.encrypted_api_key and not store.key(row.id, row.revision):
                    raise RuntimeError('A stored credential could not be resolved.')
        print(json.dumps({'encrypted_profiles': saved, 'legacy_profiles_need_first_save': len(rows)-saved, 'status': 'ready'}))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()

"""Loopback preview on its own SQLite snapshot. Never starts image workers."""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

import uvicorn
from dotenv import dotenv_values
from sqlalchemy import inspect, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.database import Base, CreationDocument, CreationProject, make_engine
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.cache' / 'category-research-local'
DATABASE = DIRECTORY / 'research.sqlite'
DATA = DIRECTORY / 'data'


def bootstrap():
    if DATABASE.exists():
        print('Local research database already exists; preserved.')
        return
    config = ROOT / '.lan-runtime' / 'deployment.env'
    if not config.is_file():
        config = ROOT / 'backend' / '.env'
    values = dotenv_values(config)
    if not values.get('DATABASE_URL'):
        raise RuntimeError('Source database configuration unavailable; no source data changed.')
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    temporary = DIRECTORY / 'research-preparing.sqlite'
    if temporary.exists():
        raise RuntimeError('An incomplete local snapshot exists; inspect before retrying.')
    source = make_engine(values['DATABASE_URL'])
    target = make_engine('sqlite:///' + temporary.as_posix())
    try:
        Base.metadata.create_all(target)
        copied = {}
        # A consistent read-only PostgreSQL transaction. Never migrate/write the source.
        with source.connect() as incoming, target.begin() as outgoing:
            if source.dialect.name == 'postgresql':
                incoming.exec_driver_sql('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            tables = set(inspect(incoming).get_table_names())
            for name in ('user_accounts', 'model_configurations', 'image_configurations', 'admin_integrations'):
                if name not in tables:
                    continue
                table = Base.metadata.tables[name]
                existing = {c['name'] for c in inspect(incoming).get_columns(name)}
                columns = [c for c in table.columns if c.name in existing]
                rows = [dict(x) for x in incoming.execute(select(*columns)).mappings()]
                if rows:
                    outgoing.execute(table.insert(), rows)
                copied[name] = len(rows)
            products = [dict(x) for x in incoming.execute(select(CreationProject.__table__).where(
                CreationProject.kind == 'product', CreationProject.deleted_at.is_(None))).mappings()]
            if products:
                outgoing.execute(CreationProject.__table__.insert(), products)
                ids = [x['id'] for x in products]
                cards = [dict(x) for x in incoming.execute(select(CreationDocument.__table__).where(
                    CreationDocument.project_id.in_(ids), CreationDocument.stage == 'analysis')).mappings()]
                if cards:
                    outgoing.execute(CreationDocument.__table__.insert(), cards)
            copied['product_cards'] = len(products)
        source_data = Path(values.get('SKILL_FORGE_DATA_DIR') or ROOT / 'backend' / 'data')
        for relative in ('config-encryption.key', 'admin-integrations/config-encryption.key'):
            original = source_data / relative
            if original.is_file():
                destination = DATA / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(original, destination)
        # Preserve environment-backed team credentials as encrypted local records.
        from app.database import AdminIntegration
        from app.model_configs import FileConfigStore
        from sqlalchemy.orm import Session
        with Session(target) as session, session.begin():
            for provider, variable in (('sellersprite', 'SELLERSPRITE_MCP_SECRET_KEY'), ('xiyou', 'XIYOU_MCP_TOKEN'),
                                       ('youtube', 'YOUTUBE_API_KEY'), ('brave', 'BRAVE_SEARCH_API_KEY')):
                if session.get(AdminIntegration, provider) is None and values.get(variable):
                    cipher = FileConfigStore(DATA / 'admin-integrations')._cipher()
                    session.add(AdminIntegration(id=provider, enabled=True, revision=1,
                        encrypted_key=cipher.encrypt(values[variable].encode()).decode()))
        print(json.dumps({'local_snapshot': True, 'copied': copied, 'source_modified': False}))
    finally:
        source.dispose()
        target.dispose()
    temporary.replace(DATABASE)


def preview():
    if not DATABASE.is_file():
        raise RuntimeError('Run category_preview.py --bootstrap first.')
    # Explicit SQLite URL/data directory; no production environment is loaded by app startup.
    os.environ['SKILL_FORGE_ALLOWED_ORIGINS'] = 'http://127.0.0.1:5194,http://localhost:5194'
    os.environ['SKILL_FORGE_ALLOWED_HOSTS'] = '127.0.0.1,localhost,testserver'
    # The isolated desktop preview can present a verification challenge to its operator.
    # Profiles are private to this preview and each account; never reuse a personal Chrome profile.
    os.environ.setdefault('SKILL_FORGE_REDDIT_HEADED', '1')
    os.environ.setdefault('SKILL_FORGE_REDDIT_CHANNEL', 'chrome')
    return create_app(DATA, db_url='sqlite:///' + DATABASE.as_posix(), enable_auth=True,
                      start_image_worker=False, start_category_worker=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--bootstrap', action='store_true')
    args = parser.parse_args()
    if args.bootstrap:
        bootstrap()
    else:
        uvicorn.run(preview(), host='127.0.0.1', port=8021, access_log=False)

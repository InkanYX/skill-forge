from pathlib import Path
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from app.database import make_engine


def test_sales_migration_roundtrip(tmp_path):
    url='sqlite:///'+(tmp_path/'migration.sqlite').as_posix()
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.attributes['database_url']=url
    command.upgrade(config,'head')
    engine=make_engine(url)
    inspector=inspect(engine)
    assert {'sales_reports','sales_facts'}.issubset(inspector.get_table_names())
    assert {v['name'] for v in inspector.get_columns('sales_reports')}=={'id','owner_id','author','filename','file_hash','status','kind','account','marketplace','currency','start','end','family','shared','archived','payload','metadata_json','report','created_at','committed_at'}
    command.downgrade(config,'0031_material_registry')
    assert 'sales_facts' not in inspect(engine).get_table_names()
    command.upgrade(config,'head')
    assert 'sales_facts' in inspect(engine).get_table_names()
    engine.dispose()

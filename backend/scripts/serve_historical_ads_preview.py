"""Run an isolated, persistent local historical advertising preview."""
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))


def main():
    import uvicorn
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.main import create_app
    from app.database import Base, make_engine, UserAccount
    from app.auth import initialize_admin
    from app.historical_ads_worker import HistoricalAdWorker

    folder = ROOT / '.cache' / 'historical-ads-local-preview'
    folder.mkdir(parents=True, exist_ok=True)
    engine = make_engine('sqlite:///' + (folder / 'test.db').as_posix())
    # Keep local page reads responsive while large imports write to this test database.
    with engine.connect() as connection:
        connection.exec_driver_sql('PRAGMA journal_mode=WAL')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        exists = session.scalar(select(UserAccount.id).limit(1)) is not None
    if not exists:
        password = secrets.token_urlsafe(18)
        initialize_admin(engine, 'history-preview', password)
        with Session(engine) as session, session.begin():
            account = session.scalar(select(UserAccount).where(UserAccount.username == 'history-preview'))
            account.must_change_password = False
        print('Local preview account: history-preview', flush=True)
        print('Local preview temporary password: ' + password, flush=True)
    os.environ['SKILL_FORGE_ALLOWED_ORIGINS'] = 'http://127.0.0.1:5189'
    app = create_app(folder / 'data', db_url=str(engine.url), enable_auth=True,
                     enable_standard=False, start_image_worker=False)
    worker = HistoricalAdWorker(engine, folder / 'data')
    worker.start()
    try:
        uvicorn.run(app, host='127.0.0.1', port=8077, log_level='warning')
    finally:
        worker.stop()
        engine.dispose()


if __name__ == '__main__':
    main()

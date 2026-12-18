"""Run collection in the logged-in desktop session for manual verification."""
import logging
import os
import signal
from threading import Event

from app.database import database_url, data_directory, make_engine
from app.monitor_engine import MonitorWorker
from app.category_research import CategoryWorker
from app.image_configurations import ImageConfigStore


def main():
    logging.basicConfig(level=logging.INFO)
    url = database_url()
    if not url:
        raise RuntimeError('Monitoring requires a configured database.')
    engine = make_engine(url)
    worker = MonitorWorker(engine, data_directory())
    category_worker = None
    if os.environ.get('SKILL_FORGE_CATEGORY_EXTERNAL_WORKER') == '1':
        store = ImageConfigStore(engine, data_directory())
        store.auth_enabled = True
        category_worker = CategoryWorker(store)
    stopped = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())
    try:
        worker.start()
        if category_worker:
            category_worker.start()
        logging.info('Interactive competitor monitor worker started.')
        if category_worker:
            logging.info('Interactive category research worker started (Reddit: DrissionPage).')
        while not stopped.wait(1):
            if not worker.thread.is_alive():
                raise RuntimeError('Monitoring thread stopped unexpectedly.')
            if category_worker and not category_worker.thread.is_alive():
                raise RuntimeError('Category research thread stopped unexpectedly.')
    finally:
        if category_worker:
            category_worker.stop()
        worker.stop()
        if not worker.thread.is_alive() and (category_worker is None or not category_worker.thread.is_alive()):
            engine.dispose()


if __name__ == '__main__':
    main()

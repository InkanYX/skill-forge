"""Queue one real Reddit run in the isolated local website, without text-model calls."""
import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy.orm import Session
from app.category_research import CategoryStudy, now
from app.database import make_engine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-study', required=True)
    args = parser.parse_args()
    path = Path(__file__).resolve().parents[2] / '.cache/category-research-local/research.sqlite'
    if not path.is_file():
        raise RuntimeError('Isolated preview database is missing.')
    engine = make_engine('sqlite:///' + path.as_posix())
    with Session(engine) as session, session.begin():
        original = session.get(CategoryStudy, args.from_study)
        if not original:
            raise RuntimeError('Source study not found.')
        settings = json.loads(original.content)['settings']
        settings.update(sources=['reddit'], page_limit=2, comments_per_video=30, seed_urls=[])
        identifier = str(uuid4())
        session.add(CategoryStudy(id=identifier, owner_id=original.owner_id, title='Reddit 官网浏览器实际采集验证',
            status='queued', action='collect', error='', created_at=now(), updated_at=now(),
            content=json.dumps({'settings': settings, 'evidence': [], 'source_results': {}}, ensure_ascii=False)))
    engine.dispose()
    print(json.dumps({'study': identifier, 'url': 'http://127.0.0.1:5194/#/category-research?study=' + identifier + '&step=collect'}))


if __name__ == '__main__':
    main()

"""Bounded, local-preview-only source verification; never prints credentials."""
import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy.orm import Session
from app.category_research import CategoryStudy, StudyInput, now
from app.category_sources import PublicReader, collect_web, collect_youtube
from app.reddit_browser import collect_reddit
from app.database import make_engine
from app.shared_credentials import configure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-study', required=True)
    parser.add_argument('--youtube', action='store_true')
    parser.add_argument('--web', action='store_true')
    parser.add_argument('--page-limit', type=int, choices=range(1, 16), default=3)
    parser.add_argument('--analyze', action='store_true', help='Queue one real text-model analysis in the local preview after collection.')
    for platform in ('reddit', 'facebook', 'instagram'):
        parser.add_argument('--' + platform, action='store_true')
    args = parser.parse_args()
    if not any(getattr(args, name) for name in ('youtube', 'web', 'reddit', 'facebook', 'instagram')):
        parser.error('Select at least one public source.')
    directory = Path(__file__).resolve().parents[2] / '.cache' / 'category-research-local'
    if not (directory / 'research.sqlite').is_file():
        raise RuntimeError('Local preview database not found.')
    engine = make_engine('sqlite:///' + (directory / 'research.sqlite').as_posix())
    configure(engine, directory / 'data')
    with Session(engine) as session:
        original = session.get(CategoryStudy, args.from_study)
        if original is None:
            raise RuntimeError('Local study not found.')
        settings = json.loads(original.content)['settings']
        owner, title = original.owner_id, original.title
    settings.update(video_limit=3, comments_per_video=100, page_limit=args.page_limit,
                    sources=[x for x in ('youtube', 'web', 'reddit', 'facebook', 'instagram') if getattr(args, x)])
    settings = StudyInput(title=title, **settings).model_dump(exclude={'title'})
    reader = PublicReader()
    rows, results = {}, {}
    try:
        for name in settings['sources']:
            print(json.dumps({'source': name, 'state': 'started'}), flush=True)
            try:
                local_settings = {**settings, 'discovered_urls': results.get('youtube', {}).get('public_links', [])}
                if name == 'reddit':
                    import os
                    os.environ.setdefault('SKILL_FORGE_REDDIT_HEADED', '1')
                    os.environ.setdefault('SKILL_FORGE_REDDIT_CHANNEL', 'chrome')
                    items, result = collect_reddit(local_settings, directory / 'data' / 'reddit-browser' / owner,
                        lambda **value: print(json.dumps({'source': name, 'phase': value.get('phase'), 'message': value.get('message')}, ensure_ascii=True), flush=True))
                else:
                    items, result = collect_youtube(reader, local_settings) if name == 'youtube' else collect_web(reader, local_settings, name)
                for row in items:
                    rows[row['id']] = row
                results[name] = {**result, 'retrieved': len(items), 'finished_at': now()}
                print(json.dumps({'source': name, **results[name]}, ensure_ascii=True), flush=True)
            except Exception as error:
                # Only collector-controlled errors are safe to expose.
                from app.category_sources import SourceError
                results[name] = {'status': 'failed', 'error': str(error) if isinstance(error, SourceError) else 'Probe failed.', 'retrieved': 0}
                print(json.dumps({'source': name, **results[name]}, ensure_ascii=True), flush=True)
    finally:
        reader.close()
    identifier = str(uuid4())
    with Session(engine) as session, session.begin():
        session.add(CategoryStudy(id=identifier, owner_id=owner,
            title=title[:85] + (' · 免费论坛完整链路验证' if args.analyze else ' · 采集优化验证'),
            status='queued' if rows and args.analyze else 'collected' if rows else 'failed',
            action='analyze' if rows and args.analyze else 'collect', error='', created_at=now(), updated_at=now(),
            content=json.dumps({'settings': settings, 'evidence': list(rows.values()), 'source_results': results}, ensure_ascii=False)))
    print(json.dumps({'saved_local_study': identifier, 'evidence_count': len(rows), 'text_analysis_queued': bool(rows and args.analyze)}), flush=True)
    engine.dispose()


if __name__ == '__main__':
    main()

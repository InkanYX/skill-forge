"""Reproduce report validation against saved evidence, never call an MCP source."""
import argparse
import importlib.util
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--backend-root', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--draft-file', help='Reuse a saved draft; do not call the text model.')
    parser.add_argument('--saved-attempt', type=int, help='Use a stored report attempt index, e.g. -1; do not call the model.')
    args = parser.parse_args()
    sys.path.insert(0, args.backend_root)
    from sqlalchemy.orm import Session
    from app.database import database_url, data_directory, make_engine
    from app.image_configurations import ImageConfigStore
    from app.market_insights import MarketQuery
    from app.joint_research import SYSTEM, REPORT_CONTRACT, context_for, model_step, skill_bundle
    spec = importlib.util.spec_from_file_location('report_validation', Path(__file__).parents[1] / 'app/joint_report_validation.py')
    validation = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validation)
    engine = make_engine(database_url())
    try:
        with Session(engine) as session:
            row = session.get(MarketQuery, args.run_id)
            if row is None: raise ValueError('调研不存在。')
            result, config, owner = json.loads(row.result), json.loads(row.arguments), row.owner_id
        bundle = skill_bundle()
        payload = {'task': '根据保存证据编写完整报告', 'config': config, 'sample': result.get('candidates', []),
                   'selected_asins': result.get('selected_asins', []), 'evidence': context_for(result), 'output_contract': REPORT_CONTRACT}
        if args.saved_attempt is not None:
            draft = result['report_attempts'][args.saved_attempt]['draft']
        elif args.draft_file:
            draft = json.loads(Path(args.draft_file).read_text(encoding='utf-8'))
        else:
            draft = model_step(ImageConfigStore(engine, data_directory()), owner, SYSTEM + '\n' + bundle['instructions'], payload)
        output = Path(args.output)
        output.mkdir(parents=True, exist_ok=True)
        # Save generated diagnostics before compilation; never save connection settings.
        (output / 'report-draft.json').write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding='utf-8')
        issues = []
        try: validation.validate_report_references(result['calls'], draft)
        except validation.ReportEvidenceError as exc: issues = exc.issues
        compilation_error = ''
        if not issues:
            from app.joint_research_report import make_report
            try:
                report = make_report(config, result, draft)
                (output / 'market_report.html').write_text(report['html'], encoding='utf-8')
                (output / 'market_report.md').write_text(report['markdown'], encoding='utf-8')
            except ValueError as exc: compilation_error = str(exc)
        (output / 'reference-issues.json').write_text(json.dumps(issues, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'run_id': args.run_id, 'reference_issues': issues, 'compilation_error': compilation_error,
                          'mcp_calls': 0, 'text_model_calls': 0 if args.draft_file or args.saved_attempt is not None else 1}, ensure_ascii=False))
    finally: engine.dispose()


if __name__ == '__main__': main()

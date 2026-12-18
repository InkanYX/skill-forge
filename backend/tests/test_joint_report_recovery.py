import copy
import json

import pytest
from sqlalchemy.orm import Session

from app.joint_research import context_for, process_joint
from app.joint_report_validation import ReportEvidenceError, validate_report_references
from app.market_insights import MarketQuery
from test_joint_research import (ASIN, CONFIG, PARENT, Seller, Xiyou, accounts, db,
                                 discovery, execute, job, read, report_draft)


def report_job(db):
    identifier = job(db)
    execute(db, identifier, discovery())
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        result = json.loads(row.result)
        result.update(phase='report', selected_asins=[ASIN])
        row.result = json.dumps(result)
        session.commit()
    return identifier


def test_reference_errors_include_exact_report_field(db):
    identifier = report_job(db)
    calls = read(db, identifier)[1]['calls']
    draft = report_draft()
    draft['charts'][0]['series'][0]['points'][0]['ref'] = None
    del draft['charts'][0]['series'][0]['points'][1]['label_ref']
    draft['sections'][0]['refs'] = 'C001#'
    with pytest.raises(ReportEvidenceError) as error:
        validate_report_references(calls, draft)
    issues = error.value.issues
    assert any(i['path'] == 'report.charts[0].series[0].points[0].ref' and i['reference'] is None for i in issues)
    assert any(i['path'] == 'report.charts[0].series[0].points[1].label_ref' for i in issues)
    assert any(i['path'] == 'report.sections[0].refs' for i in issues)


def test_report_draft_saved_before_one_bounded_repair_without_mcp(db):
    identifier = report_job(db)
    good = report_draft(); good['charts'] = []
    bad = copy.deepcopy(good); bad['products'][0]['fields']['price'] = 'C001#/missing_price'
    payloads = []
    def model(system, payload):
        payloads.append(payload)
        # Persistence happens before another model request.
        if len(payloads) == 2:
            saved = read(db, identifier)[1]['report_attempts'][0]
            assert saved['status'] == 'failed' and saved['draft'] == bad
            assert payload['validation_errors'][0]['path'] == 'report.products[0].fields.price'
            assert 'previous_draft' not in payload and 'output_contract' not in payload
            assert payload['fragments'] == [{'path': 'report.products[0]', 'value': bad['products'][0]}]
            return {'patches': [{'path': 'report.products[0].fields.price', 'value': good['products'][0]['fields']['price']}]}
        return bad
    process_joint(db, identifier, model=model)
    status, result, error = read(db, identifier)
    assert status == 'succeeded', error
    assert len(payloads) == 2 and len(Seller.calls) == 1 and not Xiyou.calls
    assert [a['status'] for a in result['report_attempts']] == ['failed', 'succeeded']
    assert len(result['versions']) == 1
    assert result['report_attempts'][1]['draft'] == good
    assert result['report_attempts'][1]['kind'] == 'field_repair'
    assert all(a['model_seconds'] >= 0 and a['compile_seconds'] >= 0 for a in result['report_attempts'])


def test_missing_optional_product_rating_does_not_abort_report(db):
    from app.joint_research_report import make_report
    identifier = report_job(db)
    result = read(db, identifier)[1]
    draft = copy.deepcopy(report_draft()); draft['charts'] = []
    draft['products'][0]['fields'].update(rating=None, revenue=None, parent_asin=None)
    compiled = make_report(CONFIG, result, draft)
    assert 'rating' not in compiled['products'][0]
    assert 'revenue' not in compiled['products'][0]
    draft['products'][0]['fields']['asin'] = None
    with pytest.raises(ReportEvidenceError): make_report(CONFIG, result, draft)


def test_second_bad_report_stops_and_preserves_both_drafts(db):
    identifier = report_job(db)
    bad = report_draft(); bad['charts'] = []; bad['sections'][0]['refs'] = [None]
    attempts = []
    def model(*_):
        attempts.append(1)
        if len(attempts) == 2:
            return {'patches': [{'path': 'report.sections[0].refs[0]', 'value': None}]}
        return copy.deepcopy(bad)
    process_joint(db, identifier, model=model)
    status, result, error = read(db, identifier)
    assert status == 'partial' and len(attempts) == 2
    assert 'report.sections[0].refs[0]' in error
    assert len(result['report_attempts']) == 2 and not result['versions']
    assert len(result['calls']) == 1


def test_refresh_keeps_history_and_only_explicit_round_allows_requery(db):
    identifier = job(db)
    execute(db, identifier, discovery())
    old_call = copy.deepcopy(read(db, identifier)[1]['calls'][0])
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        result = json.loads(row.result)
        result.update(phase='discovery', collection_round=1)
        row.result = json.dumps(result); session.commit()
    execute(db, identifier, discovery())
    result = read(db, identifier)[1]
    assert len(result['calls']) == 2 and result['calls'][0] == old_call
    assert result['calls'][1]['collection_round'] == 1
    assert len(result['sample_history']) == 1
    evidence = context_for(result)
    assert evidence[0]['superseded_by'] == 'C002' and 'response' not in evidence[0]
    assert 'response' in evidence[1]
    with Session(db) as session:
        row = session.get(MarketQuery, identifier)
        result['phase'] = 'discovery'; row.result = json.dumps(result); session.commit()
    execute(db, identifier, discovery())
    assert len(Seller.calls) == 2 and '重复' in read(db, identifier)[2]


def test_can_return_to_samples_continue_collection_and_refresh_after_report(accounts, monkeypatch):
    admin, _, engine, _ = accounts
    monkeypatch.setattr('app.joint_research.shared_key', lambda: 'test')
    monkeypatch.setattr('app.market_insights.xiyou_key', lambda: 'test')
    monkeypatch.setattr('app.image_configurations.ImageConfigStore.resolve_text', lambda *a: ('unused','test','text'))
    from uuid import uuid4
    response = admin.post('/api/market-insights/research', json={**CONFIG, 'request_id': str(uuid4()), 'accept_cost': True})
    assert response.status_code == 201, response.text
    identifier = response.json()['id']
    execute(engine, identifier, discovery())
    base = '/api/market-insights/research/' + identifier
    response = admin.post(base+'/continue', json={'action':'confirm_sample','selected_asins':[ASIN],'accept_cost':True})
    assert response.status_code == 200
    execute(engine, identifier, [{'complete':True}])
    admin.post(base+'/continue', json={'action':'report'})
    draft = report_draft(); draft['charts'] = []
    execute(engine, identifier, [draft])
    original = read(engine, identifier)[1]
    assert len(original['versions']) == 1
    # Merely opening the run is read-only.
    assert admin.get(base).status_code == 200
    assert read(engine, identifier)[1] == original
    # User may select an earlier stage and re-confirm from complete.
    response = admin.post(base+'/continue', json={'action':'confirm_sample','selected_asins':[ASIN],'accept_cost':True})
    assert response.status_code == 200, response.text
    execute(engine, identifier, [{'complete':True}])
    response = admin.post(base+'/continue', json={'action':'continue','phase':'enrichment','accept_cost':True})
    assert response.status_code == 200 and response.json()['phase'] == 'enrichment'
    execute(engine, identifier, [{'complete':True}])
    # No data update without explicit cost consent.
    assert admin.post(base+'/continue', json={'action':'refresh','phase':'enrichment'}).status_code == 422
    response = admin.post(base+'/continue', json={'action':'refresh','phase':'enrichment','accept_cost':True})
    assert response.status_code == 200, response.text
    result = read(engine, identifier)[1]
    assert result['calls'] == original['calls'] and result['versions'] == original['versions']
    assert result['collection_round'] == 1 and len(result['refresh_history']) == 1
    assert admin.post(base+'/continue', json={'action':'refresh','phase':'enrichment','accept_cost':True}).status_code == 409
    old = admin.get(base+'/artifacts/research_data.json?version=1').json()
    assert len(old['calls']) == 1 and old['selected_asins'] == [ASIN]

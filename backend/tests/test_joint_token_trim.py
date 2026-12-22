"""Lossless request compaction: preserve facts, live schemas and raw evidence."""
import copy
import json

from app.joint_collection_context import planning_catalogs
from app.joint_research import guard_call
from test_joint_report_data import fixture
from test_joint_research import CONFIG, ASIN


def test_catalog_projection_preserves_complete_nested_schema_and_intent():
    tool = {'name': 'asin_sales_trend', 'title': '销量趋势', 'description': '按父体与子体区分，不能混合',
        'inputSchema': {'type': 'object', 'required': ['marketplace', 'asin'],
            'properties': {'marketplace': {'enum': ['US']}, 'asin': {'type': 'string'},
                'metrics': {'type': 'array', 'items': {'enum': ['parentSales', 'childSales']}},
                'monthRange': {'$ref': '#/$defs/range'}},
            '$defs': {'range': {'type': 'object', 'properties': {'startDate': {'type': 'string'}}}},
            'additionalProperties': False, 'x-provider-rules': {'keep': True}},
        'annotations': {'readOnlyHint': True},
        'outputSchema': {'description': 'large output documentation'*1000}, '_meta': {'display': 'unused'}}
    catalogs = {'sellersprite': {'asin_sales_trend': tool}}
    before = copy.deepcopy(catalogs)
    projected = planning_catalogs(catalogs)
    compact = projected['sellersprite']['asin_sales_trend']
    assert compact['inputSchema'] == tool['inputSchema']
    assert compact['description'] == tool['description']
    assert compact['annotations'] == tool['annotations']
    assert 'outputSchema' not in compact and '_meta' not in compact
    assert catalogs == before
    args = {'marketplace': 'US', 'asin': ASIN, 'metrics': ['parentSales']}
    for menu in (catalogs, projected):
        guard_call(CONFIG, fixture(), 'enrichment', 'sellersprite', 'asin_sales_trend', args,
                   menu['sellersprite']['asin_sales_trend']['inputSchema'])


def test_catalog_projection_follows_runtime_source_pause_and_does_not_restore_tools():
    catalogs = {'sellersprite': {'asin_sales_trend': {'inputSchema': {'type': 'object'}}},
                'xiyou': {'get_asin_info': {'description': '保留工具用途', 'inputSchema': {'type': 'object'}}}}
    assert planning_catalogs(catalogs)['sellersprite']
    catalogs['sellersprite'] = {}  # actual runtime rate-limit pause
    assert planning_catalogs(catalogs)['sellersprite'] == {}
    assert planning_catalogs(catalogs)['xiyou'] == catalogs['xiyou']


def test_compact_json_roundtrips_unicode_whitespace_strings_and_model_parameters(monkeypatch):
    from app.category_research import model_json
    captured = {}
    class Store:
        def resolve_text(self, owner): return 'https://example.invalid', 'not-a-real-key', 'configured-model'
        def parameters(self, owner, kind): return {'temperature': 0.3, 'max_tokens': 8192}
    def chat(base, key, model, messages, **kwargs):
        captured.update(model=model, messages=messages, **kwargs)
        return {'content': '{"ok":true}'}
    monkeypatch.setattr('app.agent_runtime._chat', chat)
    payload = {'text': '保留 空格\n换行和 "引号"', 'values': [0, None, False, {'nested': 'x'}]}
    assert model_json(Store(), 'owner', 'unchanged system', payload) == {'ok': True}
    sent = captured['messages'][1]['content']
    assert json.loads(sent) == payload
    assert len(sent) < len(json.dumps(payload, ensure_ascii=False))
    assert captured['messages'][0]['content'] == 'unchanged system'
    assert captured['parameters'] == {'temperature': 0.3, 'max_tokens': 8192}
    assert captured['timeout'] == 600 and captured['model'] == 'configured-model'

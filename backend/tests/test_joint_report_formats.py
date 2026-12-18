import copy

import pytest

from app.joint_research import process_joint
from app.joint_research_report import make_report
from app.joint_report_validation import ReportValidationError
from test_joint_research import ASIN, CONFIG, PRODUCTS, Seller, Xiyou, db, read, report_draft
from test_joint_report_recovery import report_job


def chart_fixture(source_date='2026-01', value=120):
    result = {'selected_asins':[ASIN], 'usage':{'sellersprite':1,'xiyou':1}, 'calls':[
        {'id':'C001','status':'succeeded','provider':'sellersprite','tool':'asin_list','arguments':{},
         'created_at':'2026-12-17T08:00:00Z','billing':{'chargedUnits':1},'response':{'data':{'items':PRODUCTS}}},
        {'id':'C002','status':'succeeded','provider':'xiyou','tool':'get_asin_order_trends','arguments':{},
         'created_at':'2026-12-17T08:01:00Z','billing':{'cost_credits':1},
         'response':{'data':{'series':[{'date':source_date,'value':value}]}}},
    ]}
    draft = copy.deepcopy(report_draft())
    draft['charts'][0]['series'] = [{'name':'研究期销量', 'points':[
        {'label_ref':'C002#/data/series/0/date','ref':'C002#/data/series/0/value'}]}]
    return result, draft


@pytest.mark.parametrize('label', [None, '', '   '])
def test_empty_chart_label_is_generated_from_source(label):
    result, draft = chart_fixture()
    draft['charts'][0]['series'][0]['points'][0]['label'] = label
    report = make_report(CONFIG, result, draft)
    assert report['charts'][0]['series'][0]['points'][0]['label'] == '2026-01'


@pytest.mark.parametrize('source,expected', [
    ('2026-1','2026-01'), ('2026/01','2026-01'), ('2026年1月','2026-01'),
    ('202601','2026-01'), (202601,'2026-01'), ('20260102','2026-01-02'),
    ('2026/1/2','2026-01-02'), ('2026年1月2日','2026-01-02'),
    ('2026-01-02T00:00:00Z','2026-01-02'),
])
def test_unambiguous_source_dates_are_normalized(source, expected):
    result, draft = chart_fixture(source)
    report = make_report(CONFIG, result, draft)
    assert report['charts'][0]['series'][0]['points'][0]['label'] == expected


def test_equivalent_date_display_formats_and_real_mismatch():
    result, draft = chart_fixture('2026-01-02')
    point = draft['charts'][0]['series'][0]['points'][0]
    point['label'] = '2026年1月'
    assert make_report(CONFIG,result,draft)['charts'][0]['series'][0]['points'][0]['label'] == '2026-01'
    point['label'] = '2026-02'
    with pytest.raises(ReportValidationError) as exc: make_report(CONFIG,result,draft)
    assert exc.value.issues[0]['path'] == 'report.charts[0].series[0].points[0].label'
    result['calls'][1]['response']['data']['series'][0]['date'] = '2026-02-30'
    point.pop('label')
    with pytest.raises(ReportValidationError, match='有效的年月'): make_report(CONFIG,result,draft)


def test_non_date_source_names_are_preserved_and_decoded():
    result, draft = chart_fixture(' A &amp; B ')
    draft['charts'][0]['series'][0]['points'][0]['label'] = 'A & B'
    assert make_report(CONFIG,result,draft)['charts'][0]['series'][0]['points'][0]['label'] == 'A & B'


@pytest.mark.parametrize('raw,unit,expected', [
    ('1,234.50','件',1234.5), (' $1,234.50 ','美元',1234.5), ('12.5%','%',12.5),
    (None,'件',None), ('N/A','件',None), ('--','件',None), ('','件',None), ('0','件',0),
])
def test_source_number_formats_keep_missing_distinct_from_zero(raw, unit, expected):
    result,draft = chart_fixture(value=raw)
    draft['charts'][0]['unit'] = unit
    assert make_report(CONFIG,result,draft)['charts'][0]['series'][0]['points'][0]['value'] == expected


@pytest.mark.parametrize('raw,scale,unit', [
    ('1,23',1,'件'), ('12.5%',100,'%'), (20,100,'%'), (True,1,'件'),
    (120,True,'件'), (120,False,'件'), (120,100,'件'), (float('inf'),1,'件'),
    ({'value':120},1,'件'),
])
def test_ambiguous_numbers_and_incorrect_percentage_scales_have_field_diagnostics(raw, scale, unit):
    result,draft = chart_fixture(value=raw)
    draft['charts'][0]['unit'] = unit
    draft['charts'][0]['series'][0]['points'][0]['scale'] = scale
    with pytest.raises(ReportValidationError) as exc: make_report(CONFIG,result,draft)
    assert exc.value.issues[0]['path'].startswith('report.charts[0].series[0].points[0].')


def test_null_optional_groups_and_null_source_cells_do_not_abort_report():
    result,draft = chart_fixture()
    for key in ('charts','voc','highlights','scorecard','limitations'): draft[key] = None
    draft['tables'] = [{'columns':[{'key':'rating','label':'评分'}], 'rows':[{'cells':{'rating':{'ref':None}}}]}]
    original = copy.deepcopy(draft)
    report = make_report(CONFIG,result,draft)
    assert report['tables'][0]['rows'][0]['rating']['value'] is None
    assert draft == original # never rewrite the stored failed draft
    draft['tables'] = [{'columns':None,'rows':None}]
    assert not make_report(CONFIG,result,draft)['tables']


@pytest.mark.parametrize('patch,path', [
    ({'charts':'bad'},'report.charts'), ({'charts':[None]},'report.charts[0]'),
    ({'charts':[{'series':'bad'}]},'report.charts[0].series'),
    ({'charts':[{'series':[{'points':[None]}]}]},'report.charts[0].series[0].points[0]'),
    ({'tables':[{'columns':[{'label':'缺列键'}]}]},'report.tables[0].columns[0].key'),
    ({'tables':[{'columns':[], 'rows':[{'cells':[]}]}]},'report.tables[0].rows[0].cells'),
    ({'highlights':[{'ref':'C001#/data/items/0/sales','period':None,'scope':'样本'}]},'report.highlights[0]'),
    ({'scorecard':[{'dimension':'竞争强度','score':11,'refs':[]}]},'report.scorecard[0].score'),
    ({'sections':[{'body':'无证据','refs':None}]},'report.sections'),
])
def test_invalid_shapes_and_metadata_have_paths_instead_of_generic_crashes(patch,path):
    result,draft = chart_fixture()
    draft.update(patch)
    with pytest.raises(ReportValidationError) as exc: make_report(CONFIG,result,draft)
    assert exc.value.issues[0]['path'] == path


def test_duplicate_labels_cannot_silently_merge_different_source_points():
    result,draft = chart_fixture()
    data = result['calls'][1]['response']['data']['series']
    data.append({'date':'2026-01','value':999})
    draft['charts'][0]['series'][0]['points'].append({'label_ref':'C002#/data/series/1/date','ref':'C002#/data/series/1/value'})
    with pytest.raises(ReportValidationError,match='重复标签'): make_report(CONFIG,result,draft)


def test_semantic_validation_is_repaired_once_without_source_queries(db):
    identifier = report_job(db)
    good = copy.deepcopy(report_draft()); good['charts'] = []
    bad = copy.deepcopy(good); bad['tables'] = [{'columns':[{'label':'缺列键'}], 'rows':[]}]
    payloads = []
    def model(system,payload):
        payloads.append(payload)
        return bad if len(payloads)==1 else {'patches': [
            {'path': 'report.tables[0].columns[0].key', 'value': 'value'}]}
    process_joint(db,identifier,model=model)
    status,result,error = read(db,identifier)
    assert status=='succeeded',error
    assert len(payloads)==2 and payloads[1]['validation_errors'][0]['path']=='report.tables[0].columns[0].key'
    assert len(Seller.calls)==1 and not Xiyou.calls


def test_semantic_repair_stops_after_second_failure(db):
    identifier = report_job(db)
    bad = copy.deepcopy(report_draft()); bad['charts']=[]; bad['tables']=[{'columns':[{}]}]
    attempts=[]
    def model(*_):
        attempts.append(1)
        return bad if len(attempts)==1 else {'patches': [
            {'path': 'report.tables[0].columns[0].key', 'value': None}]}
    process_joint(db,identifier,model=model)
    status,result,error=read(db,identifier)
    assert status=='partial' and len(attempts)==2
    assert 'report.tables[0].columns[0].key' in error
    assert len(result['report_attempts'])==2 and len(result['calls'])==1

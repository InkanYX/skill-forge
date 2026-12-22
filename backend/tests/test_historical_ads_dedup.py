"""Business-level overlap decisions and dashboard reconciliation."""
from test_historical_ads import client, ROW, HEADERS, URL, content, parsed, activate
from app.historical_ads_worker import process_import


def row(period=None, term=None, sku=None, spend=None):
    value = [*ROW]
    if period is not None: value[1] = period
    if term is not None: value[9] = term
    if sku is not None: value[11] = sku
    if spend is not None: value[15] = spend
    return value


def test_exact_duplicates_and_strict_containment_preserve_outer_period(client):
    http, engine, root = client
    inner = row('2026-06-03 - 2026-06-07', spend='1.00')
    data = content([inner, ROW, ROW, row('2026-07-01 - 2026-07-31')])
    identifier = parsed(http, engine, root, data)
    summary = http.get(URL+'/imports/'+identifier).json()['summary']['dedup']
    assert (summary['included_rows'], summary['duplicate_rows'], summary['contained_rows']) == (2, 1, 1)
    activate(http, identifier)
    stats = http.post(URL+'/analyze', json={}).json()
    assert stats['rows'] == 2 and stats['totals']['spend'] == 4.6
    assert stats['dedup']['contained'] == 1 and stats['dedup']['duplicate'] == 1
    original = http.post(URL+'/analyze', json={'raw':True}).json()
    assert original['rows'] == 4 and original['totals']['spend'] == 7.9
    facts = http.get(URL+'/facts', params={'batch_id':identifier,'dedup_status':'contained'}).json()
    assert facts['total'] == 1 and facts['items'][0]['dedup_reference'] == 3
    assert http.get(URL+'/imports/'+identifier+'/file').content == data


def test_partial_overlap_and_equal_period_conflicts_do_not_choose_arbitrary_winner(client):
    http, engine, root = client
    values = [row('2026-01-01 - 2026-06-30'), row('2026-05-01 - 2026-12-31'),
              row(term='another keyword'), row(term='another keyword', spend='9.00'),
              row(sku='different-sku')]
    identifier = parsed(http, engine, root, content(values));activate(http,identifier)
    data = http.post(URL+'/analyze', json={}).json()
    assert data['rows'] == 1 and data['totals']['spend'] == 2.3
    assert data['dedup']['overlap'] == 4
    held = http.get(URL+'/facts',params={'batch_id':identifier,'dedup_status':'overlap'}).json()
    assert held['total'] == 4
    assert {x['row'] for x in held['items']} == {2,3,4,5}


def test_touching_dates_chain_and_separate_nonoverlap(client):
    http, engine, root = client
    values = [row('2026-01-01 - 2026-01-10'), row('2026-01-10 - 2026-01-20'),
              row('2026-01-19 - 2026-01-30'), row('2026-02-01 - 2026-02-28')]
    identifier = parsed(http, engine, root, content(values));activate(http,identifier)
    stats = http.post(URL+'/analyze',json={}).json()
    assert stats['rows'] == 1 and stats['dedup']['overlap'] == 3


def test_missing_identifiers_keep_different_product_titles_separate(client):
    http, engine, root = client
    values=[]
    for title in ('Canopy Black', 'Canopy Gray'):
        value=row();value[10]=value[11]='';values.append([*value,title])
    identifier = parsed(http,engine,root,content(values,[*HEADERS,'推广的商品名称']));activate(http,identifier)
    assert http.post(URL+'/analyze',json={}).json()['rows']==2


def test_product_identity_missing_does_not_blindly_drop_nested_period(client):
    http, engine, root = client
    outer=row();outer[10]=outer[11]=''
    inner=row('2026-06-03 - 2026-06-07');inner[10]=inner[11]=''
    identifier=parsed(http,engine,root,content([outer,inner]));activate(http,identifier)
    result=http.post(URL+'/analyze',json={}).json()
    assert result['rows']==0 and result['dedup']['overlap']==2 and result['dedup']['contained']==0


def test_extra_metrics_differ_are_not_exact_duplicates_and_reprocess_is_stable(client):
    http, engine, root = client
    other=row();other[19]='6.00'
    identifier=parsed(http,engine,root,content([ROW,other]));activate(http,identifier)
    assert http.post(URL+'/analyze',json={}).json()['dedup']['overlap']==2
    http.post(URL+'/imports/'+identifier+'/process',json={});process_import(engine,root,identifier)
    activate(http,identifier)
    assert http.post(URL+'/analyze',json={}).json()['dedup']['overlap']==2
    assert not list((root/'historical-ads').glob('ha-dedup-*'))


def test_year_filter_never_prorates_cross_year_parent(client):
    http, engine, root = client
    values=[row('2025-12-01 - 2026-12-31'),row('2026-02-01 - 2026-03-01')]
    identifier=parsed(http,engine,root,content(values));activate(http,identifier)
    all_data=http.post(URL+'/analyze',json={}).json()
    assert all_data['rows']==1
    within=http.post(URL+'/analyze',json={'start':'2026-01-01','end':'2026-12-31'}).json()
    assert within['rows']==0 and within['dedup']['contained']==1
    assert http.post(URL+'/analyze',json={'raw':True,'start':'2026-01-01','end':'2026-12-31'}).json()['rows']==1


def test_annual_trend_counts_cross_month_intervals_once_and_never_splits_cross_year(client):
    http,engine,root=client
    values=[row('2026-01-01 - 2026-06-30'), row('2026-07-01 - 2026-12-31'),
            row('2025-12-01 - 2026-01-03',term='other keyword')]
    identifier=parsed(http,engine,root,content(values));activate(http,identifier)
    annual=http.post(URL+'/analyze',json={'trend_period':'year'}).json()
    assert annual['rows']==3 and annual['trend_excluded_rows']==1
    assert annual['trend']==[{'month':'2026','metrics':annual['items'][0]['metrics']}]
    assert annual['trend'][0]['metrics']['spend']==4.6
    monthly=http.post(URL+'/analyze',json={'trend_period':'month'}).json()
    assert monthly['trend']==[] and monthly['trend_excluded_rows']==3
    assert http.post(URL+'/analyze',json={'trend_period':'week'}).status_code==422


def test_contained_row_never_survives_a_conflicting_outer_component(client):
    http,engine,root=client
    values=[row('2026-01-01 - 2026-06-30'),row('2026-02-01 - 2026-03-31'),
            row('2026-05-01 - 2026-12-31')]
    identifier=parsed(http,engine,root,content(values));activate(http,identifier)
    stats=http.post(URL+'/analyze',json={}).json()
    assert stats['rows']==0 and stats['dedup']['contained']==1 and stats['dedup']['overlap']==2


def test_short_period_higher_metric_is_a_conflict_not_covered(client):
    http,engine,root=client
    identifier=parsed(http,engine,root,content([ROW,row('2026-06-03 - 2026-06-07',spend='99.00')]))
    activate(http,identifier)
    result=http.post(URL+'/analyze',json={}).json()
    assert result['rows']==0 and result['dedup']['contained']==0 and result['dedup']['overlap']==2

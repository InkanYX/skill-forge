import pytest
from test_historical_ads import client, ROW, URL, content, parsed, activate


def test_keyword_matching_filters_totals_rows_and_trends(client):
    http, engine, root = client
    rows = []
    for term, period in [
        ('bike tent', ROW[1]),
        (' Bike   Tent ', '2026年7月1日 - 2026年7月31日'),
        ('large bike tent', ROW[1]),
        ('tent bike', ROW[1]),
    ]:
        row = [*ROW]; row[9] = term; row[1] = period; rows.append(row)
    activate(http, parsed(http, engine, root, content(rows)))
    def analyze(mode, q='  BIKE   tent '):
        response = http.post(URL+'/analyze', json={'q': q, 'match_mode': mode, 'trend_period': 'month'})
        assert response.status_code == 200, response.text
        return response.json()
    exact = analyze('exact')
    broad = analyze('broad')
    assert exact['rows'] == 2 and exact['total'] == 1
    assert broad['rows'] == 3 and broad['total'] == 2
    assert exact['totals']['spend'] == 4.6
    assert broad['totals']['spend'] == 6.9
    assert sum(point['metrics']['spend'] for point in exact['trend']) == pytest.approx(4.6)
    assert sum(point['metrics']['spend'] for point in broad['trend']) == pytest.approx(6.9)
    assert exact['search'] == {'q': 'bike tent', 'match_mode': 'exact'}
    assert analyze('exact')['rows'] == 2  # Cached modes must stay isolated.
    assert analyze('exact', ' ')['rows'] == analyze('broad', '')['rows'] == 4
    assert analyze('exact', 'bike')['rows'] == 0
    assert http.post(URL+'/analyze', json={'match_mode': 'invalid'}).status_code == 422


@pytest.mark.parametrize('query', ['50%', 'bike_tent'])
def test_broad_search_treats_sql_wildcards_literally(client, query):
    http, engine, root = client
    rows = []
    for term in ['50%', 'save 50% today', '500', 'bike_tent', 'large bike_tent', 'bike tent']:
        row = [*ROW]; row[9] = term; rows.append(row)
    activate(http, parsed(http, engine, root, content(rows)))
    for mode, count in [('exact', 1), ('broad', 2)]:
        data = http.post(URL+'/analyze', json={'q': query, 'match_mode': mode}).json()
        assert data['rows'] == count

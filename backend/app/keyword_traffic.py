"""Strict source contracts for ASIN traffic; scores and word counts stay distinct."""
import math
from datetime import date

from app.sellersprite import ResearchError

POSITIONS = ('or', 'sp', 'sb', 'sbv', 'oor', 'sor', 'ac')


def validate_traffic_result(data, parameters):
    def require(condition):
        if not condition:
            raise ResearchError('西柚流量对象、日期或指标格式与请求不符，结果及扣费待确认；不会自动重发。', uncertain=True)

    def count(value):
        return type(value) is int and value >= 0

    def target(row):
        require(isinstance(row, dict) and row.get('asin') == parameters['asin'] and row.get('country') == parameters['country'])

    def in_range(value):
        try:
            return isinstance(value, str) and date.fromisoformat(value).isoformat() == value and parameters['start_date'] <= value <= parameters['end_date']
        except ValueError:
            return False

    kind = parameters['kind']
    if kind in ('traffic_summary', 'keyword_counts'):
        entities = data.get('entities')
        require(isinstance(entities, list) and len(entities) <= 1)
        if not entities: return  # Valid empty coverage is different from zero traffic.
        entity = entities[0]
        target(entity)
        if kind == 'traffic_summary':
            for key in ('organicTraffic', 'advertisingTraffic', 'totalTraffic', 'organicSearchTermCount', 'advertisingSearchTermCount',
                        'previous7DaysOrganicTraffic', 'previous7DaysAdvertisingTraffic', 'previous7DaysTotalTraffic'):
                require(count(entity.get(key)))
            require(entity['organicTraffic'] + entity['advertisingTraffic'] == entity['totalTraffic'])
            for key in ('organicTrafficRatio','advertisingTrafficRatio','organicTrafficGrowthRate','advertisingTrafficGrowthRate','totalTrafficGrowthRate'):
                value = entity.get(key)
                require(value is None or value in ('NaN', 'Infinity', '-Infinity') or
                        type(value) in (int, float) and math.isfinite(value))
            return
        require(entity.get('cycle') in ('daily', ''))
    else:
        entity = data
        target(entity)
    trends = entity.get('trends')
    require(isinstance(trends, list))
    seen = set()
    for row in trends:
        require(isinstance(row, dict))
        if kind == 'traffic':
            day = row.get('date')
            require(in_range(day) and day not in seen)
            for key, names in (('summaryTraffic', ('organic', 'advertising')), ('positionTraffic', POSITIONS)):
                values = row.get(key)
                require(isinstance(values, dict) and all(count(values.get(name)) for name in names))
        else:
            cycle = row.get('cycleDate')
            require(isinstance(cycle, dict))
            day = cycle.get('startDate')
            require(in_range(day) and cycle.get('endDate') == day and day not in seen)
            for group, key in (('summary','position'), ('positions','position'), ('rankTier','tier'), ('organicTrafficAcquisitionRateTier','tier')):
                values = row.get(group)
                require(isinstance(values, list))
                keys = set()
                for value in values:
                    require(isinstance(value, dict) and isinstance(value.get(key), str) and bool(value[key]) and count(value.get('count')))
                    require(value[key] not in keys)
                    keys.add(value[key])
        seen.add(day)


def keyword_metrics(row):
    """Normalize only documented fields, including saved raw results from older versions."""
    def obj(value): return value if isinstance(value, dict) else {}
    def numeric(value, signed=False):
        if isinstance(value, bool) or value is None: return None
        try: value = float(value)
        except (ValueError, TypeError, OverflowError): return None
        return value if math.isfinite(value) and (signed or value >= 0) else None
    summary = obj(row.get('trafficSummary'))
    traffic = obj(summary.get('traffic'))
    acquisition = obj(summary.get('trafficAcquisitionRate'))
    return {'keyword_zh': row.get('searchTermZh') if isinstance(row.get('searchTermZh'), str) else None,
        'traffic_score': numeric(traffic.get('total')), 'organic_score': numeric(traffic.get('organic')),
        'advertising_score': numeric(traffic.get('advertising')),
        'acquisition_rate': numeric(acquisition.get('total')), 'organic_acquisition_rate': numeric(acquisition.get('organic')),
        'advertising_acquisition_rate': numeric(acquisition.get('advertising')),
        'traffic_growth': numeric(traffic.get('totalGrowthRate'), signed=True),
        'source_state': row.get('searchTermDiffState') if row.get('searchTermDiffState') in ('entry','dropOff','unchanged') else None}

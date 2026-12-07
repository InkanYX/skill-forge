import io
from datetime import datetime

import pytest
import xlwt
from fastapi import HTTPException

from app.sales_workbooks import read_sales_workbook
from test_auth import accounts
from test_sales_analysis import BASE, HEADERS, ROW, ADS, ADROW, link, analyze


def legacy_workbook(headers, rows):
    book = xlwt.Workbook()
    sheet = book.add_sheet('数据')
    for r, values in enumerate([headers, *rows]):
        for c, value in enumerate(values):
            style = xlwt.easyxf(num_format_str='YYYY-MM-DD') if isinstance(value, datetime) else xlwt.Style.default_style
            sheet.write(r, c, value, style)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


@pytest.mark.parametrize('ads', [False, True])
def test_xls_preview_commit_metrics_and_original(accounts, ads):
    client, _, _, _ = accounts
    link(client)
    row = [datetime(2026, 11, 3), *ADROW[1:]] if ads else ROW
    raw = legacy_workbook(ADS if ads else HEADERS, [row])
    filename = '2026-11-01至2026-11-07.xls'
    response = client.post(BASE+'/imports/preview', files={'file': (filename, raw, 'application/vnd.ms-excel')})
    assert response.status_code == 200, response.text
    preview = response.json()
    sheet = preview['sheets'][0]
    assert sheet['kind'] == ('ads' if ads else 'business')
    settings = {'sheet': sheet['sheet'], 'kind': sheet['kind'], 'account': 'AM01', 'marketplace': 'US',
                'currency': 'USD', 'start': '2026-11-01', 'end': '2026-11-07',
                'mapping': sheet['mapping'], 'selected_sales': ['甲']}
    result = client.post(BASE+'/imports/'+preview['id']+'/confirm', json=settings)
    assert result.status_code == 200, result.text
    download = client.get(BASE+'/imports/'+preview['id']+'/file')
    assert download.status_code == 200 and download.content == raw
    assert '.xls' in download.headers['content-disposition']
    data = analyze(client, kind=sheet['kind'])
    metrics = data['totals']
    if ads:
        assert metrics['spend'] == 5.1
        assert data['trend'][0]['period'] == '2026-11-03'
    else:
        assert metrics['sessions'] == 10 and metrics['page_views'] == 20
        assert metrics['units'] == 2 and metrics['orders'] == 2
        assert metrics['unit_session_rate'] == 0.2
        assert data['trend'][0]['metrics']['unit_session_rate'] == 0.2


def test_invalid_xls_and_column_limit():
    for raw in (b'invalid excel', legacy_workbook(['x']*201, [])):
        with pytest.raises(HTTPException) as error:
            read_sales_workbook(raw)
        assert error.value.status_code == 422


def test_weighted_conversion_and_zero_sessions():
    from app.sales_analysis import totals
    assert totals([{'units':'2','sessions':'10'}, {'units':'3','sessions':'90'}])['unit_session_rate'] == 0.05
    assert totals([{'units':'0','sessions':'0'}])['unit_session_rate'] is None


def export_variants():
    from html import escape
    html = '<html><meta charset="UTF-8"><table>' + ''.join(
        '<tr>'+''.join('<td>'+escape(str(value))+'</td>' for value in row)+'</tr>' for row in [HEADERS, ROW])+'</table></html>'
    xml = '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="业务报告"><Table>'+''.join(
        '<Row>'+''.join('<Cell><Data ss:Type="String">'+escape(str(value))+'</Data></Cell>' for value in row)+'</Row>' for row in [HEADERS, ROW])+'</Table></Worksheet></Workbook>'
    tsv = '\r\n'.join('\t'.join(map(str, row)) for row in [HEADERS, ROW])
    return [html.encode(), xml.encode(), tsv.encode('utf-16'), tsv.encode('gb18030')]


@pytest.mark.parametrize('raw', export_variants(), ids=['html', 'excel-xml', 'utf16-tsv', 'gbk-tsv'])
def test_text_xls_import_and_original(accounts, raw):
    client, _, _, _ = accounts
    link(client)
    response = client.post(BASE+'/imports/preview', files={'file': ('后台导出.xls', raw)})
    assert response.status_code == 200, response.text
    preview = response.json()
    sheet = preview['sheets'][0]
    assert sheet['kind'] == 'business' and sheet['rows'] == 1
    settings = {'sheet': sheet['sheet'], 'kind': sheet['kind'], 'account': 'AM01', 'marketplace': 'US',
                'currency': 'USD', 'start': '2026-11-01', 'end': '2026-11-07',
                'mapping': sheet['mapping'], 'selected_sales': ['甲']}
    result = client.post(BASE+'/imports/'+preview['id']+'/confirm', json=settings)
    assert result.status_code == 200, result.text
    assert analyze(client)['totals']['sessions'] == 10
    assert client.get(BASE+'/imports/'+preview['id']+'/file').content == raw


def test_text_exports_preserve_blank_cells_and_dates():
    raw = b'<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="Ads"><Table><Row><Cell><Data>Date</Data></Cell><Cell ss:Index="3"><Data>SKU</Data></Cell></Row><Row><Cell><Data ss:Type="DateTime">2026-11-03T00:00:00.000</Data></Cell><Cell ss:Index="3"><Data>00123</Data></Cell></Row></Table></Worksheet></Workbook>'
    sheet = read_sales_workbook(raw)[0]
    assert sheet['headers'] == ['Date', '', 'SKU']
    assert sheet['rows'][0]['values'] == ['2026-11-03 00:00:00', '', '00123']
    sheet = read_sales_workbook(b'<table><tr><th>A</th><th>B</th><th>C</th></tr><tr><td>1</td><td></td><td>003</td></tr></table>')[0]
    assert sheet['rows'][0]['values'] == ['1', '', '003']


@pytest.mark.parametrize('raw', [
    b'<table><tr><td rowspan="2">bad</td></tr></table>',
    b'<table><tr><td colspan="201">bad</td></tr></table>',
    b'<table><tr><td>x</td></tr>',
    b'<!DOCTYPE Workbook [<!ENTITY a "x">]><Workbook/>',
])
def test_invalid_text_exports_return_readable_error(raw):
    with pytest.raises(HTTPException) as error:
        read_sales_workbook(raw)
    assert error.value.status_code == 422

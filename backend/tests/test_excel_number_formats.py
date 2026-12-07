import io
import zipfile
from xml.etree import ElementTree as ET

import pytest

from app.material_registry import excel_date_format, read_xlsx
from test_material_registry import workbook
from test_sales_analysis import BASE, HEADERS, ROW, link, analyze
from test_auth import accounts


@pytest.mark.parametrize('code', [
    r'\$#,##0.00_);[Red]\(\$#,##0.00\)',
    '[$USD-409]#,##0.00', '[Red][<0]0.00;[Blue]0.00',
    '0.00E+00', 'General', '0.00 "days"', r'0.00\d',
])
def test_money_and_literals_are_not_dates(code):
    assert not excel_date_format(164, code)


@pytest.mark.parametrize('code', ['yyyy-mm-dd', 'm/d/yy', '[$-804]yyyy年m月d日', '[h]:mm:ss', 'hh:mm:ss', 'mm:ss', 'yyyy"年"mm"月"dd"日"'])
def test_date_and_time_formats_remain_dates(code):
    assert excel_date_format(164, code)


def formatted_workbook():
    raw = workbook(HEADERS, [ROW])
    result = io.BytesIO()
    ns = {'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(result, 'w') as archive:
        for entry in source.infolist():
            content = source.read(entry)
            if entry.filename == 'xl/worksheets/sheet1.xml':
                sheet = ET.fromstring(content)
                for cell in sheet.findall('s:sheetData/s:row/s:c', ns):
                    if cell.get('r') == 'G2':
                        cell.clear()
                        cell.attrib.update({'r':'G2', 's':'1'})
                        ET.SubElement(cell, '{'+ns['s']+'}v').text = '2154.56'
                content = ET.tostring(sheet)
            archive.writestr(entry, content)
        archive.writestr('xl/styles.xml', '''<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="1"><numFmt numFmtId="164" formatCode="\\$#,##0.00_);[Red]\\(\\$#,##0.00\\)"/></numFmts><cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="164"/></cellXfs></styleSheet>''')
    return result.getvalue()


def test_red_currency_preserves_raw_amount():
    assert read_xlsx(formatted_workbook())[0]['rows'][0]['values'][6] == '2154.56'


def test_red_currency_import_end_to_end(accounts):
    client, _, _, _ = accounts
    link(client)
    response = client.post(BASE+'/imports/preview', files={'file':('red-currency.xlsx', formatted_workbook())})
    assert response.status_code == 200, response.text
    preview = response.json()
    sheet = preview['sheets'][0]
    settings = {'sheet':sheet['sheet'], 'kind':'business', 'account':'AM01', 'marketplace':'US', 'currency':'USD',
                'start':'2026-11-01', 'end':'2026-11-07', 'mapping':sheet['mapping'], 'selected_sales':['甲']}
    check = client.post(BASE+'/imports/'+preview['id']+'/check', json=settings)
    assert check.status_code == 200 and check.json()['invalid'] == 0
    assert client.post(BASE+'/imports/'+preview['id']+'/confirm', json=settings).status_code == 200
    assert analyze(client)['totals']['sales'] == 2154.56

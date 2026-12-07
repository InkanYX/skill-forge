"""Read tabular exports saved with an XLS suffix without running Excel or scripts."""
import csv
import io
import re
from html.parser import HTMLParser
from xml.etree import ElementTree as ET


def decode_export(raw):
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16')
    if raw[:100].count(b'\0') > 10:
        return raw.decode('utf-16-le' if raw[1:2] == b'\0' else 'utf-16-be')
    declared = re.search(br'charset\s*=\s*["\']?([\w-]+)', raw[:4096], re.I)
    encodings = [declared[1].decode('ascii')] if declared else []
    for encoding in [*encodings, 'utf-8-sig', 'gb18030', 'cp1252']:
        try:
            return raw.decode(encoding)
        except (UnicodeError, LookupError):
            continue
    raise ValueError('无法识别报表文字编码。')


def add_sheet(sheets, name, source):
    rows = []
    for index, values in source:
        if len(values) > 200:
            raise ValueError('最多支持 200 列。')
        if any(value.strip() for value in values):
            rows.append({'row': index, 'values': values})
        if len(rows) > 20001:
            raise ValueError('单页最多支持 20,000 行数据。')
    if rows:
        sheets.append({'name': name, 'headers': rows[0]['values'], 'rows': rows[1:]})


class ExportTableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sheets = []
        self.depth = 0
        self.rows = None
        self.row = None
        self.cell = None
        self.colspan = 1
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        if tag == 'table':
            self.depth += 1
            if self.depth > 1:
                raise ValueError('报表含嵌套表格，请另存为 XLSX 后上传。')
            self.rows = []
        if not self.depth:
            return
        if tag == 'tr':
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            attrs = dict(attrs)
            if int(attrs.get('rowspan', '1')) != 1:
                raise ValueError('报表含跨行合并单元格，请另存为 XLSX 后上传。')
            self.colspan = int(attrs.get('colspan', '1'))
            if not 1 <= self.colspan <= 200:
                raise ValueError('最多支持 200 列。')
            self.cell = []
        elif tag == 'br' and self.cell is not None:
            self.cell.append('\n')

    def handle_data(self, data):
        if self.cell is not None and not self.skip:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)
        if not self.depth:
            return
        if tag in ('td', 'th') and self.cell is not None:
            self.row.extend([''.join(self.cell).strip(), *([''] * (self.colspan - 1))])
            self.cell = None
            if len(self.row) > 200:
                raise ValueError('最多支持 200 列。')
        elif tag == 'tr' and self.row is not None:
            self.rows.append((len(self.rows) + 1, self.row))
            self.row = None
            if len(self.rows) > 20001:
                raise ValueError('单页最多支持 20,000 行数据。')
        elif tag == 'table':
            add_sheet(self.sheets, f'表格{len(self.sheets)+1}', self.rows)
            self.depth -= 1
            self.rows = None


def read_text_export(raw):
    text = decode_export(raw).lstrip('\ufeff \t\r\n')
    sheets = []
    if re.search(r'<(?:\w+:)?Workbook\b', text[:4096], re.I):
        if re.search(r'<!DOCTYPE|<!ENTITY', text, re.I):
            raise ValueError('XML 报表不支持文档类型及实体声明。')
        ns = {'s': 'urn:schemas-microsoft-com:office:spreadsheet'}
        root = ET.fromstring(text)
        for sheet in root.findall('s:Worksheet', ns):
            rows = []
            row_index = 0
            for row in sheet.findall('s:Table/s:Row', ns):
                row_index = int(row.get('{'+ns['s']+'}Index', row_index + 1))
                values = []
                for cell in row.findall('s:Cell', ns):
                    if any(int(cell.get('{'+ns['s']+'}'+key, '0')) for key in ('MergeAcross', 'MergeDown')):
                        raise ValueError('XML 报表含合并单元格，请另存为 XLSX 后上传。')
                    index = int(cell.get('{'+ns['s']+'}Index', len(values) + 1))
                    if not len(values) < index <= 200:
                        raise ValueError('XML 报表列索引无效或超过 200 列。')
                    values.extend([''] * (index - 1 - len(values)))
                    data = cell.find('s:Data', ns)
                    value = ''.join(data.itertext()) if data is not None else ''
                    if data is not None and data.get('{'+ns['s']+'}Type') == 'DateTime':
                        value = value.replace('T', ' ').removesuffix('.000')
                    values.append(value)
                rows.append((row_index, values))
                if len(rows) > 20001:
                    raise ValueError('单页最多支持 20,000 行数据。')
            add_sheet(sheets, sheet.get('{'+ns['s']+'}Name', f'工作表{len(sheets)+1}'), rows)
    elif re.search(r'<table\b', text, re.I):
        parser = ExportTableParser()
        parser.feed(text)
        parser.close()
        if parser.depth:
            raise ValueError('HTML 报表表格未闭合，请重新导出。')
        sheets = parser.sheets
    elif text and '\t' in text.splitlines()[0]:
        rows = csv.reader(io.StringIO(text), delimiter='\t')
        add_sheet(sheets, '数据', enumerate(rows, 1))
    if not sheets:
        raise ValueError('未识别到有效表格。支持 Excel、HTML 表格、Excel XML 和制表符分隔的 XLS 导出。')
    return sheets

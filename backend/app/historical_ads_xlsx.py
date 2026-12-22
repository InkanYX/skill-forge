"""Stream worksheet XML; spill the shared-string dictionary to disk, not RAM."""
import functools
import posixpath
import re
import sqlite3
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

NS='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
REL='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'


def small_xml(package,name):
    if package.getinfo(name).file_size>2*1024**2:raise ValueError('工作簿元数据过大，请改用 CSV。')
    return ET.fromstring(package.read(name))


def worksheets(package):
    book=small_xml(package,'xl/workbook.xml')
    rels=small_xml(package,'xl/_rels/workbook.xml.rels')
    targets={r.attrib['Id']:r.attrib['Target'] for r in rels if r.attrib.get('TargetMode')!='External'}
    result={}
    for sheet in book.findall(NS+'sheets/'+NS+'sheet'):
        target=targets.get(sheet.attrib.get(REL+'id'),'')
        target=posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'xl/'+target)
        if target.startswith('xl/') and target in package.namelist():result[sheet.attrib['name']]=target
    props=book.find(NS+'workbookPr')
    return result,props is not None and props.attrib.get('date1904') in ('1','true')


def stream_xlsx(package,path,sheet,stop=None):
    from openpyxl.styles.numbers import BUILTIN_FORMATS,is_date_format
    from openpyxl.utils.datetime import from_excel,CALENDAR_MAC_1904,CALENDAR_WINDOWS_1900
    choices,mac=worksheets(package)
    if not choices:raise ValueError('工作簿中没有可读取的工作表。')
    if sheet and sheet not in choices:raise ValueError('工作表不存在。')
    if not sheet and len(choices)>1:raise ValueError('工作簿有多个工作表，请选择：'+'、'.join(choices)[:300])
    date_styles=set()
    if 'xl/styles.xml' in package.namelist():
        styles=small_xml(package,'xl/styles.xml')
        formats={int(f.attrib['numFmtId']):f.attrib['formatCode'] for f in styles.findall(NS+'numFmts/'+NS+'numFmt')}
        for i,style in enumerate(styles.findall(NS+'cellXfs/'+NS+'xf')):
            num=int(style.attrib.get('numFmtId','0'))
            if is_date_format(formats.get(num,BUILTIN_FORMATS.get(num,''))):date_styles.add(i)
    # Unique strings in a 1.5 GB XLSX can be larger than available memory.
    with tempfile.TemporaryDirectory(prefix='ha-strings-',dir=Path(path).parent) as temporary:
        db=sqlite3.connect(str(Path(temporary)/'strings.sqlite'))
        try:
            db.execute('PRAGMA journal_mode=OFF');db.execute('PRAGMA cache_size=-2048')
            db.execute('CREATE TABLE strings (id INTEGER PRIMARY KEY, value TEXT NOT NULL)')
            if 'xl/sharedStrings.xml' in package.namelist():
                with package.open('xl/sharedStrings.xml') as source:
                    parser=ET.iterparse(source,events=('start','end'));_,root=next(parser);pending=[];index=0
                    for event,element in parser:
                        if event=='end' and element.tag==NS+'si':
                            if stop is not None and index%1000==0 and stop.is_set():raise InterruptedError()
                            text=''.join(t.text or '' for t in element.iter(NS+'t'))
                            if len(text)>16000:raise ValueError('单个单元格超过 16,000 字符。')
                            pending.append((index,text));index+=1
                            if len(pending)>=1000:db.executemany('INSERT INTO strings VALUES (?,?)',pending);pending.clear()
                            element.clear();root.clear()
                    if pending:db.executemany('INSERT INTO strings VALUES (?,?)',pending)
                db.commit()
            @functools.lru_cache(maxsize=2048)
            def shared(index):
                record=db.execute('SELECT value FROM strings WHERE id=?',(int(index),)).fetchone()
                if record is None:raise ValueError('Excel 共享字符串引用无效。')
                return record[0]
            with package.open(choices[sheet or next(iter(choices))]) as source:
                parser=ET.iterparse(source,events=('start','end'));_,root=next(parser)
                sheet_data=None
                for event,element in parser:
                    if event=='start' and element.tag==NS+'sheetData':sheet_data=element
                    if event!='end' or element.tag!=NS+'row':continue
                    if stop is not None and stop.is_set():raise InterruptedError()
                    row=[]
                    for cell in element.findall(NS+'c'):
                        formula=cell.find(NS+'f')
                        literal=None
                        if formula is not None:
                            # Amazon exports identifiers as ="123…". Decode constants,
                            # never evaluate formulas or trust stale cached values.
                            match=re.fullmatch(r'"((?:[^"]|"")*)"',formula.text or '')
                            if not match:raise ValueError('不读取公式结果，请将报表另存为数值或 CSV。')
                            literal=match[1].replace('""','"')
                        column=0
                        for char in cell.attrib.get('r',''):
                            if char.isdigit():break
                            if not 'A'<=char<='Z':raise ValueError('单元格坐标不正确。')
                            column=column*26+ord(char)-64
                        if not column:column=len(row)+1
                        if column>100:raise ValueError('最多支持 100 列，请删除多余格式列或改用 CSV。')
                        while len(row)<column:row.append('')
                        value=cell.find(NS+'v');text=value.text if value is not None else ''
                        kind=cell.attrib.get('t','')
                        if literal is not None:text=literal
                        elif kind=='s':text=shared(text)
                        elif kind=='inlineStr':text=''.join(t.text or '' for t in cell.iter(NS+'t'))
                        elif kind=='e':raise ValueError('Excel 中有错误单元格，请先修正。')
                        elif text and int(cell.attrib.get('s','0')) in date_styles:
                            text=from_excel(float(text),CALENDAR_MAC_1904 if mac else CALENDAR_WINDOWS_1900)
                        row[column-1]=text
                    yield row
                    element.clear()
                    if sheet_data is not None:sheet_data.clear()
        finally:db.close()

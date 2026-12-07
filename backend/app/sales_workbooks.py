"""Read legacy Excel reports into the same bounded schema as XLSX reports."""
import math
from struct import error as StructError

import xlrd
from xlrd.compdoc import CompDocError
from fastapi import HTTPException

from app.material_registry import read_xlsx
from app.sales_text_workbooks import read_text_export
from xml.etree.ElementTree import ParseError
import csv


def read_sales_workbook(raw):
    # Detect content rather than treating a renamed XLSX file as legacy BIFF.
    if raw.startswith(b'PK'):
        return read_xlsx(raw)
    if not raw.startswith((b'\xd0\xcf\x11\xe0', b'\x09\x00', b'\x09\x02', b'\x09\x04', b'\x09\x08')):
        try:
            return read_text_export(raw)
        except (ValueError, UnicodeError, ParseError, csv.Error) as exc:
            raise HTTPException(422, '无法读取 XLS 导出：'+str(exc)) from exc
    book = None
    try:
        book = xlrd.open_workbook(file_contents=raw, on_demand=True)
        sheets = []
        for index in range(book.nsheets):
            sheet = book.sheet_by_index(index)
            if sheet.ncols > 200 or sheet.nrows > 20001:
                raise ValueError('单页最多支持 200 列、20,000 行数据。')
            rows = []
            for row_index in range(sheet.nrows):
                values = []
                for cell in sheet.row(row_index):
                    value = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(value, book.datemode).isoformat(sep=' ')
                    elif cell.ctype == xlrd.XL_CELL_NUMBER:
                        if not math.isfinite(value):
                            raise ValueError('非有限数值。')
                        value = str(int(value)) if value.is_integer() else str(value)
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        value = xlrd.error_text_from_code.get(value, '#ERROR!')
                    elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        value = ''
                    else:
                        value = str(value)
                    values.append(value)
                if any(values):
                    rows.append({'row': row_index + 1, 'values': values})
            if rows:
                sheets.append({'name': sheet.name, 'headers': rows[0]['values'], 'rows': rows[1:]})
            book.unload_sheet(index)
        return sheets
    except (xlrd.XLRDError, CompDocError, StructError, ValueError, IndexError, KeyError, TypeError, OverflowError) as exc:
        raise HTTPException(422, '无法读取 XLS 报表；请检查文件是否为有效且未加密的 Excel 工作簿，最多 200 列、20,000 行。') from exc
    finally:
        if book is not None:
            book.release_resources()

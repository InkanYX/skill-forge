"""Reviewed corrections to existing master records; never infer a target from SPU alone."""
import io
import json
import zipfile
from collections import Counter,defaultdict
from uuid import UUID
from xml.etree import ElementTree as ET

from fastapi import HTTPException,Request
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.material_registry import (SCHEMAS,ConfirmInput,MaterialRecord,MaterialImport,
    validated,view,apply_values,audit,digest,dumps,norm,prepare_sheet,identity_key)


class CorrectionInput(ConfirmInput):
    token:str=Field(min_length=64,max_length=64)
    selected_rows:list[str]=Field(min_length=1,max_length=2000)


def correction_workbook(headers,rows):
    """Text-only cells preserve identifiers and never turn user text into formulas."""
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    sheet=ET.Element('worksheet',xmlns=ns);table=ET.SubElement(sheet,'sheetData')
    for number,values in enumerate([headers,*rows],1):
        row=ET.SubElement(table,'row',r=str(number))
        for col,value in enumerate(values,1):
            letters='';n=col
            while n:n,r=divmod(n-1,26);letters=chr(65+r)+letters
            cell=ET.SubElement(row,'c',r=letters+str(number),t='inlineStr')
            ET.SubElement(ET.SubElement(cell,'is'),'t',{'{http://www.w3.org/XML/1998/namespace}space':'preserve'}).text=str(value)
    result=io.BytesIO()
    with zipfile.ZipFile(result,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml','<workbook xmlns="'+ns+'" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="关系更正" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml',ET.tostring(sheet,encoding='utf-8',xml_declaration=True))
    return result.getvalue()


def attach_correction_routes(router,engine,actor):
    from app.material_sales_corrections import attach_sales_correction_routes
    attach_sales_correction_routes(router,engine,actor)

    def batch_for(session,identifier):
        batch=session.scalar(select(MaterialImport).where(MaterialImport.id==str(identifier)).with_for_update())
        if not batch:raise HTTPException(404,'导入批次不存在。')
        if batch.status=='committed':raise HTTPException(409,'此批次已用于普通导入，请重新上传更正表。')
        return batch

    def plan(session,batch,body):
        source={s['name']:s for s in json.loads(batch.payload)}
        records=list(session.scalars(select(MaterialRecord).with_for_update()))
        by_id={r.id:r for r in records};data_by_id={r.id:json.loads(r.content) for r in records};by_kind=defaultdict(list)
        by_fingerprint={r.fingerprint:r for r in records};by_identity={r.identity_key:r for r in records}
        for r in records:
            if not r.deleted:by_kind[r.kind].append(r)
        result=[];used_sheets=set()
        for selection in body.sheets:
            if not selection.kind:continue
            if selection.name in used_sheets:raise HTTPException(422,'同一工作表不能重复更正。')
            used_sheets.add(selection.name)
            if selection.kind not in SCHEMAS or selection.name not in source:raise HTTPException(422,'工作表配置无效。')
            sheet=source[selection.name];allowed={k for k,_ in SCHEMAS[selection.kind][1]}
            if set(selection.mapping)-allowed or any(i < -1 or i>=len(sheet['headers']) for i in selection.mapping.values()):raise HTTPException(422,'列映射无效。')
            ids=next((i for i,h in enumerate(sheet['headers']) if norm(h) in ('记录id','recordid')),None)
            versions=next((i for i,h in enumerate(sheet['headers']) if norm(h) in ('记录版本','revision')),None)
            raw_rows={r['row']:r['values'] for r in sheet['rows']}
            for item in prepare_sheet(sheet,selection.kind,selection.mapping,body.department):
                entry={'key':selection.name+':'+str(item['source']['row']),'sheet':selection.name,'row':item['source']['row'],'kind':selection.kind,'status':'invalid','message':'','changes':[]}
                result.append(entry)
                if len(result)>2000:raise HTTPException(422,'单次最多更正 2,000 行，请按 SPU 筛选后分批操作。')
                try:
                    values=raw_rows[item['source']['row']]
                    identifier=values[ids].strip() if ids is not None and ids<len(values) else ''
                    data={k:v for k,v in item['data'].items() if v}
                    if identifier:
                        target=by_id.get(identifier)
                        if not target or target.deleted or target.kind!=selection.kind:raise ValueError('记录 ID 不存在、类型不符或已在回收站。')
                    else:
                        candidates=by_kind[selection.kind]
                        if selection.kind=='links':
                            if not data.get('account') or not data.get('marketplace') or not (data.get('seller_sku') or data.get('asin')):raise ValueError('请提供记录ID，或账号、站点及 ASIN / online_sku；不能仅凭 SPU 更正。')
                            candidates=[r for r in candidates if data_by_id[r.id].get('account')==data['account'] and data_by_id[r.id].get('marketplace','').upper()==data['marketplace'].upper()]
                            sku=[r for r in candidates if data.get('seller_sku') and data_by_id[r.id].get('seller_sku')==data['seller_sku']]
                            asin=[r for r in candidates if data.get('asin') and data_by_id[r.id].get('asin','').upper()==data['asin'].upper()]
                            if sku and asin and not {r.id for r in sku}&{r.id for r in asin}:raise ValueError('ASIN 与 online_sku 指向不同记录，请导出带记录ID的更正表。')
                            candidates=sku or asin
                            for k in ('department','sku'):
                                narrowed=[r for r in candidates if data.get(k) and data_by_id[r.id].get(k)==data[k]]
                                if narrowed:candidates=narrowed
                        elif selection.kind=='products':
                            candidates=[r for r in candidates if data.get('spu') and data_by_id[r.id].get('spu','').upper()==data['spu'].upper() and data_by_id[r.id].get('size','')==data.get('size','')]
                        else:raise ValueError('此关系类型请使用带记录ID的导出更正表。')
                        if len(candidates)!=1:raise ValueError('未找到唯一记录，请先搜索并导出带记录ID的更正表；不会新增或批量猜测覆盖。')
                        target=candidates[0]
                    if versions is not None and versions<len(values) and values[versions].strip() and values[versions].strip()!=str(target.revision):raise ValueError('导出后的记录已变更，请重新导出。')
                    before=data_by_id[target.id];merged={**before,**{k:('' if v=='[清空]' else v) for k,v in data.items()}}
                    after=validated(selection.kind,merged)
                    conflicts=[r for r in (by_fingerprint.get(digest([selection.kind,after])),by_identity.get(identity_key(selection.kind,after))) if r and r.id!=target.id]
                    if conflicts:raise ValueError('更正结果与另一条关系重复，请先核对或整理重复记录。')
                    entry.update({'record_id':target.id,'revision':target.revision,'before':before,'after':after,'source':item['source'],
                                  'changes':[{'field':k,'before':before.get(k,''),'after':v} for k,v in after.items() if v!=before.get(k,'')],
                                  'status':'ready' if after!=before else 'unchanged'})
                except (ValueError,HTTPException) as error:entry['message']=str(error.detail if isinstance(error,HTTPException) else error)
        counts=Counter(e.get('record_id') for e in result if e['status']=='ready')
        for e in result:
            if e['status']=='ready' and counts[e['record_id']]>1:e.update(status='invalid',message='同一记录在本表出现多次更正，请合并成一行。')
        return result

    @router.get('/corrections/export')
    def export(request:Request,kind:str='links',spu:str='',q:str='',department:str=''):
        actor(request,True)
        if kind not in SCHEMAS:raise HTTPException(422,'未知关系类型。')
        with Session(engine) as session:
            query=select(MaterialRecord).where(MaterialRecord.kind==kind,MaterialRecord.deleted==False)
            if department:query=query.where(MaterialRecord.department==department)
            if q:query=query.where(MaterialRecord.search_text.contains(q.strip().lower(),autoescape=True))
            rows=[]
            for r in session.scalars(query.order_by(MaterialRecord.created_at,MaterialRecord.id)):
                data=json.loads(r.content)
                if spu and data.get('spu','').upper()!=spu.strip().upper():continue
                rows.append([r.id,str(r.revision),*[data.get(k,'') for k,_ in SCHEMAS[kind][1]]])
                if len(rows)>2000:raise HTTPException(422,'请先按 SPU 或关键字缩小到 2,000 行以内再导出。')
            content=correction_workbook(['记录ID','记录版本',*[v for _,v in SCHEMAS[kind][1]]],rows)
            return Response(content,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename="'+kind+'-corrections.xlsx"'})

    @router.post('/imports/{identifier}/corrections/check')
    def check(identifier:UUID,body:ConfirmInput,request:Request):
        actor(request,True)
        with Session(engine) as session:
            batch=batch_for(session,identifier)
            if batch.status=='corrected':raise HTTPException(409,'此更正批次已完成，请重新上传。')
            items=plan(session,batch,body)
            return {'items':items,'counts':dict(Counter(e['status'] for e in items)),'token':digest([batch.id,body.model_dump(),items])}

    @router.post('/imports/{identifier}/corrections/confirm')
    def confirm(identifier:UUID,body:CorrectionInput,request:Request):
        name=actor(request,True)
        with Session(engine) as session:
            from app.sales_registry_sync import lock_attribution
            lock_attribution(session)
            batch=batch_for(session,identifier)
            if batch.status=='corrected':
                report=json.loads(batch.report)
                if report.get('token')!=body.token or report.get('selected_rows')!=sorted(set(body.selected_rows)):raise HTTPException(409,'此批次已完成另一份更正。')
                return report
            settings=ConfirmInput(sheets=body.sheets,department=body.department);items=plan(session,batch,settings)
            if digest([batch.id,settings.model_dump(),items])!=body.token:raise HTTPException(409,'对应关系或映射已变化，请重新预览；本次未保存任何更正。')
            selected=set(body.selected_rows);ready={e['key']:e for e in items if e['status']=='ready'}
            if selected-set(ready):raise HTTPException(422,'所选行不可更正，请重新预览。')
            targets={r.id:r for r in session.scalars(select(MaterialRecord).where(MaterialRecord.id.in_([ready[k]['record_id'] for k in selected])))}
            for key in sorted(selected):
                e=ready[key];row=targets[e['record_id']];before=view(row)
                apply_values(row,e['after']);row.revision+=1
                source=json.loads(row.source);source.setdefault('corrections',[]).append(e['source']|{'filename':batch.filename,'import_id':batch.id})
                row.source=dumps(source);audit(session,row,name,'correct',before)
            report={'updated':len(selected),'skipped':len(items)-len(selected),'invalid':sum(e['status']=='invalid' for e in items),'token':body.token,'mode':'correction','selected_rows':sorted(selected)}
            batch.status='corrected';batch.report=dumps(report)
            try:
                from app.sales_registry_sync import sync_material_changes
                sync_material_changes(session,name,[ready[k]['kind'] for k in selected])
                session.commit()
            except IntegrityError:raise HTTPException(409,'更正产生重复关系或有并发更改，本批次未保存，请重新预览。')
            return report

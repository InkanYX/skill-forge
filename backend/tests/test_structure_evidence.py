import hashlib
import io
import json
from uuid import uuid4

import pypdfium2 as pdfium
from sqlalchemy.orm import Session

from app.agent_runtime import _vision
from app.creation_materials import material_path
from app.creation_projects import process_creation_one
from app.database import CreationMaterial
from app.standard_image_worker import process_standard_one
from app.visual_quality import product_review_references
from test_creation_projects import project_setup, confirmed_project, edit, confirm
from test_standard_images import standard
from test_image_jobs import png
from test_project_delivery import executor


def test_all_structure_references_survive_style_filter():
    refs=[b'whole',b'style',b'joint',b'manual-page']
    assert product_review_references(refs,[{'role':r} for r in ('product','style','structure','structure')])==[refs[0],refs[2],refs[3]]
    assert product_review_references([b'one',b'two'],[])==[b'one',b'two']
    assert product_review_references(b'style',[{'role':'风格参考'}])==[]


def test_vision_sends_every_reference_and_candidate_as_separate_small_image(monkeypatch):
    seen=[]
    def chat(url,key,model,messages,**kwargs):
        seen.append(messages)
        return {'content':'checked'}
    monkeypatch.setattr('app.agent_runtime._chat',chat)
    assert _vision('https://example.test','test-only','vision',png(),'Compare all references',reference=[png(),png()])=='checked'
    content=seen[0][1]['content']
    assert len([item for item in content if item['type']=='image_url'])==3
    assert '参考图 1' in content[1]['text'] and '参考图 2' in content[3]['text']
    assert content[-2]['text']=='待分析图片'
    assert all(item['image_url']['url'].startswith('data:image/jpeg;') for item in content if item['type']=='image_url')


def test_pdf_evidence_page_reaches_generation_and_full_review_without_changing_prompt(project_setup):
    client,store,engine,directory,_=project_setup
    project=confirmed_project(project_setup)
    mid=str(uuid4())
    with pdfium.PdfDocument.new() as pdf:
        pdf.new_page(200,100)
        stream=io.BytesIO();pdf.save(stream)
    raw=stream.getvalue()
    with Session(engine) as session,session.begin():
        session.add(CreationMaterial(id=mid,project_id=project['id'],name='assembly.pdf',kind='说明书',media_type='application/pdf',digest=hashlib.sha256(raw).hexdigest(),size=len(raw),pages=1,created_at='2026-12-12T00:00:00Z'))
    path=material_path(directory,project['id'],mid);path.write_bytes(raw)
    brief=project['documents']['brief']['content']
    brief['shots'][0]['evidence_pages']=[{'material_id':mid,'page':1,'usage':'Check the real frame connection'}]
    invalid=json.loads(json.dumps(brief));invalid['shots'][0]['evidence_pages'][0]['page']=2
    response=client.put(f"/api/creation-projects/{project['id']}/documents/brief",json={'revision':project['revision'],'content':invalid})
    assert response.status_code==422 and '页码' in response.text
    invalid['shots'][0]['evidence_pages'][0].update(material_id=project['materials'][0]['id'],page=1)
    response=client.put(f"/api/creation-projects/{project['id']}/documents/brief",json={'revision':project['revision'],'content':invalid})
    assert response.status_code==422
    prompts=project['documents']['prompts']['content']
    project=confirm(client,edit(client,project,'brief',brief),'brief')
    project=confirm(client,edit(client,project,'prompts',prompts),'prompts')
    response=client.post(f"/api/creation-projects/{project['id']}/generate",json={'revision':project['revision'],'request_id':str(uuid4()),'shot_ids':['scene']})
    assert response.status_code==202,response.text
    assert process_creation_one(store)
    generated=[];reviewed=[]
    def capture(folder,profile,key,prompt,references):
        generated.append(references)
        assert profile['reference_manifest'][-1]['page']==1
        assert profile['reference_manifest'][-1]['role']=='structure'
        assert prompt==prompts['prompts'][0]['prompt']
        assert len(references)==3
        from PIL import Image
        with Image.open(io.BytesIO(references[-1])) as page_image:
            assert page_image.width>0 and page_image.height>0
        return executor(folder,profile,key,prompt,references)
    def reviewer(*args,**kwargs):
        reviewed.append(args[-1])
        return {'status':'rework','summary':'Incorrect connection','checks':[{'item':'structure','status':'rework','detail':'Wrong connection'}],'compared_reference':True}
    assert process_standard_one(store,capture,reviewer=reviewer)
    assert reviewed==generated
    saved=client.get(f"/api/creation-projects/{project['id']}").json()['images'][0]
    assert saved['status']=='succeeded' and saved['image_url']
    assert saved['execution_result']['agent_review']['status']=='rework'
    assert saved['execution_result']['agent_review']['compared_reference_count']==3

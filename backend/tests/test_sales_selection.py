from sqlalchemy.orm import Session
from app.sales_analysis import registry,match_fact
from test_auth import accounts
from test_sales_analysis import BASE,ROW,link,preview,analyze


def test_selected_sales_only_and_invalid_excluded_rows(accounts):
    client,_,_,_=accounts;link(client)
    link(client,asin='B000000002',seller_sku='Other',sales='乙')
    p,s=preview(client,[ROW,['P2','B000000002','Other',1,1,1,'invalid',1],['P3','UNKNOWN','UNKNOWN',1,1,1,'invalid',1]])
    assert client.post(BASE+'/imports/'+p['id']+'/confirm',json={**s,'selected_sales':[]}).status_code==422
    assert client.post(BASE+'/imports/'+p['id']+'/confirm',json={**s,'selected_sales':['不存在']}).status_code==422
    s['selected_sales']=['甲']
    check=client.post(BASE+'/imports/'+p['id']+'/check',json=s).json()
    assert check['rows']==1 and check['invalid']==0
    assert check['selection']['excluded_rows']==2 and check['selection']['unassigned_rows']==1
    assert client.post(BASE+'/imports/'+p['id']+'/confirm',json=s).status_code==200
    assert analyze(client)['rows']==1
    assert client.get(BASE+'/facts').json()['total']==1


def test_selected_scopes_do_not_replace_each_other(accounts):
    client,_,_,_=accounts;link(client);link(client,asin='B000000002',seller_sku='Other',sales='乙')
    rows=[ROW,['P2','B000000002','Other',1,1,1,'50',1]]
    for names in [['甲'],['乙'],['甲']]:
        p,s=preview(client,rows)
        response=client.post(BASE+'/imports/'+p['id']+'/confirm',json={**s,'selected_sales':names})
        assert response.status_code==200,response.text
    assert analyze(client)['rows']==2 and analyze(client)['totals']['sales']==150.1


def test_package_components_are_one_product_without_metric_multiplication(accounts):
    client,_,engine,_=accounts
    for suffix in ['P1','P2']:link(client,sku='SPC000001_B_'+suffix)
    with Session(engine) as session:
        attr=match_fact({'asin':'B000000001','seller_sku':'Online-M'},{'account':'AM01','marketplace':'US'},registry(session))
        assert attr['status']=='matched' and attr['dimensions']['sku']=='SPC000001_B'
        assert attr['package_skus']==['SPC000001_B_P1','SPC000001_B_P2']
    p,s=preview(client)
    assert client.post(BASE+'/imports/'+p['id']+'/confirm',json=s).status_code==200
    assert analyze(client)['totals']['sales']==100.1 and analyze(client)['rows']==1
    link(client,sku='SPC000001_GR_P1')
    with Session(engine) as session:
        attr=match_fact({'asin':'B000000001'},{'account':'AM01','marketplace':'US'},registry(session))
        assert attr['status']=='ambiguous' and 'sku' in attr['ambiguous']

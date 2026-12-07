import json

from sqlalchemy.orm import Session

from app.sales_analysis import registry, match_fact, MATCHING_VERSION
from app.sales_registry_sync import refresh_attribution
from test_auth import accounts
from test_sales_analysis import BASE, link, commit, analyze
from test_sales_registry_sync import snapshot

MATERIAL='/api/material-registry'


def bundle(client, component, name='CBC180736_B'):
    response=client.post(MATERIAL+'/records/bundles',json={'data':{
        'bundle_sku':name,'component_sku':component,'package':component if component.endswith(('P2','EU2')) else ''}})
    assert response.status_code==201,response.text
    return response.json()


def attribution(engine):
    with Session(engine) as session:
        return match_fact({'seller_sku':'Online-M','asin':'B000000001'},
                          {'account':'AM01','marketplace':'US'},registry(session))


def test_explicit_bundle_overrides_suffix_and_preserves_business_ads(accounts):
    client,_,engine,_=accounts
    for part in ['P1','P2']:link(client,spu='SPC000096',sku='SPC000096_B_'+part)
    commit(client);commit(client,ads=True)
    before=snapshot(engine)
    first=bundle(client,'SPC000096_B_P1')
    assert attribution(engine)['status']=='ambiguous'  # Partially supplied table must not guess.
    second=bundle(client,'SPC000096_B_P2')
    result=attribution(engine)
    assert result['status']=='matched' and result['dimensions']['sku']=='CBC180736_B'
    assert result['dimensions']['spu']=='SPC000096'
    assert result['package_skus']==['SPC000096_B_P1','SPC000096_B_P2']
    assert {r['id'] for r in result['bundle_relations']}=={first['id'],second['id']}
    assert result['matching_version']==MATCHING_VERSION
    assert snapshot(engine)==before
    assert analyze(client,group_by='sku')['totals']['sales']==100.1
    assert analyze(client,kind='ads')['totals']['spend']==5.1
    facts=client.get(BASE+'/facts').json()['items']
    assert len(facts)==2 and all(f['attribution']['dimensions']['sku']=='CBC180736_B' for f in facts)
    with Session(engine) as session,session.begin():
        assert refresh_attribution(session,'test')['updated_facts']==0
    # Correcting a bundle must refresh historical attribution without touching source measures.
    for row in [first,second]:
        response=client.put(MATERIAL+'/records/'+row['id'],json={'revision':1,'data':row['data']|{'bundle_sku':'CBC-CORRECTED'}})
        assert response.status_code==200,response.text
    assert all(f['attribution']['dimensions']['sku']=='CBC-CORRECTED' for f in client.get(BASE+'/facts').json()['items'])
    assert snapshot(engine)==before


def test_single_component_and_direct_bundle_both_resolve_without_spu(accounts):
    client,_,engine,_=accounts
    bundle(client,'SPC000042_BR_EU1','CBC181704_BR')
    bundle(client,'SPC000042_BR_EU2','CBC181704_BR')
    for key in ['SPC000042_BR_EU1','CBC181704_BR']:
        row=link(client,spu='',sku=key)
        result=attribution(engine)
        assert result['status']=='matched' and result['dimensions']['sku']=='CBC181704_BR'
        assert result['dimensions']['spu']=='SPC000042'
        assert len(result['package_skus'])==2
        assert client.post(MATERIAL+'/bulk',json={'ids':[row['id']],'action':'delete'}).status_code==200


def test_shared_component_and_conflicting_spu_are_not_silently_collapsed(accounts):
    client,_,engine,_=accounts
    link(client,spu='SPC000096',sku='SPC000096_B_P1')
    bundle(client,'SPC000096_B_P1')
    bundle(client,'SPC000096_B_P1','OTHER-BUNDLE')
    result=attribution(engine)
    assert result['status']=='ambiguous' and len(result['ambiguous']['bundle_sku'])==2
    with Session(engine) as session:
        index=registry(session)
        # A deliberately contradictory relationship must remain a conflict.
        row=index['links'][0]
        index['data'][row.id]['spu']='SPC-WRONG'
        row.content=json.dumps(index['data'][row.id])
        index['component_bundles']['SPC000096_B_P1']={'CBC180736_B'}
        result=match_fact({'seller_sku':'Online-M'},{'account':'AM01','marketplace':'US'},index)
        assert result['status']=='ambiguous' and 'bundle_sku' in result['ambiguous']
        assert result['dimensions']['sku']=='SPC000096_B_P1'


def test_product_dimensions_can_follow_explicit_component_mapping(accounts):
    client,_,engine,_=accounts
    bundle(client,'SPC000042_BR_EU1','CBC181704_BR')
    client.post(MATERIAL+'/records/products',json={'data':{'spu':'SPC000042','size':'3x3'}}).raise_for_status()
    link(client,spu='',sku='SPC000042_BR_EU1')
    result=attribution(engine)
    assert result['status']=='matched' and result['dimensions']['size']=='3x3'

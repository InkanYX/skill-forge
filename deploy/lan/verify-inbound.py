"""TLS verification and reversible, authenticated deployment smoke test."""
import json
import os
import ssl
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, HTTPSHandler, Request, build_opener
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from app.database import database_url, make_engine
from app.inbound_events import InboundEvent


def main():
    runtime = Path(os.environ['SKILL_FORGE_RUNTIME'])
    context = ssl.create_default_context(cafile=str(runtime / 'integration' / 'saiwei-root.crt'))
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
    url = f"https://{os.environ['SKILL_FORGE_LAN_ADDRESS']}:{os.environ['SKILL_FORGE_INBOUND_PORT']}/api/integrations/saiwei/events"
    event_id = 'deployment-check-' + str(uuid4())
    body = json.dumps({'event_id': event_id, 'event_type': 'integration.test', 'data': {'test': True}}).encode()
    token = Path(os.environ['SKILL_FORGE_INBOUND_TOKEN_FILE']).read_text(encoding='ascii').strip()
    engine = make_engine(database_url())
    try:
        try:
            opener.open(Request(url, data=body, headers={'Content-Type': 'application/json'}), timeout=15)
            raise RuntimeError('Anonymous request was accepted')
        except HTTPError as exc:
            if exc.code != 401:
                raise RuntimeError(f'Expected anonymous 401, got {exc.code}') from None
        def send(data):
            try:
                with opener.open(Request(url, data=data, headers={'Content-Type': 'application/json',
                        'Authorization': 'Bearer ' + token}), timeout=15) as response:
                    return response.status, json.load(response)
            except HTTPError as exc:
                return exc.code, {}
        status, result = send(body)
        if status != 201 or result.get('status') != 'received':
            raise RuntimeError(f'Authenticated delivery failed: HTTP {status}')
        repeated, duplicate = send(body)
        if repeated != 200 or not duplicate.get('duplicate') or duplicate.get('receipt_id') != result['receipt_id']:
            raise RuntimeError('Idempotency verification failed')
        changed = json.loads(body)
        changed['data'] = {'test': 'changed'}
        if send(json.dumps(changed).encode())[0] != 409:
            raise RuntimeError('Conflicting event was accepted')
        with Session(engine) as session:
            row = session.scalar(select(InboundEvent).where(InboundEvent.event_id == event_id))
            if row is None or json.loads(row.payload)['data'] != {'test': True}:
                raise RuntimeError('Inbox persistence verification failed')
        print(json.dumps({'tls_verified': True, 'anonymous': 401, 'accepted': 201,
                          'duplicate': 200, 'conflict': 409, 'persisted': True}))
    finally:
        # Remove only this script's unique synthetic event, never business data.
        with Session(engine) as session, session.begin():
            session.execute(delete(InboundEvent).where(InboundEvent.event_id == event_id))
        engine.dispose()


if __name__ == '__main__':
    main()

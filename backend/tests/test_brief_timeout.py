import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.agent_runtime import AgentError
from app.creation_projects import run_planning
from app.database import CreationExecution
from test_creation_projects import project_setup, confirmed_project
from test_standard_images import standard


@pytest.mark.parametrize('creative', [False, True])
def test_brief_uses_fifteen_minute_provider_timeout(project_setup, monkeypatch, creative):
    client, store, engine, _, _ = project_setup
    project = confirmed_project(project_setup)
    execution_id = str(uuid4())
    response = client.post(f"/api/creation-projects/{project['id']}/stages/brief", json={
        'revision': project['revision'], 'request_id': execution_id})
    assert response.status_code == 202, response.text
    with Session(engine) as session:
        payload = json.loads(session.get(CreationExecution, execution_id).input)
    payload['creative_planning'] = {'mode': 'balanced', 'explore': False} if creative else {}
    calls = []
    def chat(*args, **kwargs):
        calls.append(kwargs['timeout'])
        raise AgentError('timeout-test-sentinel')
    def plan(*args, **kwargs):
        return args[6]([], [])
    monkeypatch.setattr('app.agent_runtime._chat', chat)
    monkeypatch.setattr('app.skill_agent.plan_with_skills', plan)
    with pytest.raises(AgentError, match='timeout-test-sentinel'):
        run_planning(store, execution_id, project['id'], payload, 'brief')
    assert calls == [900]

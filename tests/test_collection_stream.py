"""The gateway gets a compact manifest, and the saved response preserves every citation."""
from fastapi.testclient import TestClient
from scia_api import knowledge, evidence, topic_catalog
from scia_api.app import create_app
from scia_api.model_gateway_v2 import ModelGatewayV2, GatewayEvent


def test_numbered_stream(tmp_path, monkeypatch):
    captured = []
    def fake(route, messages, tools):
        captured.extend(m['content'] for m in messages if isinstance(m['content'],str))
        yield GatewayEvent(kind='delta',text='Located')
        yield GatewayEvent(kind='done',prompt_tokens=20,completion_tokens=3,model='mock')
    for store in (knowledge.archive_store,knowledge.tenant_archive_store):
        monkeypatch.setattr(store,'DB_PATH',tmp_path/'archive.db')
        store.initialize()
    monkeypatch.setenv('OPENROUTER_API_KEY','sk-or-test-key-1234567890')
    app=create_app(mode='local',data_dir=tmp_path/'app',gateway=ModelGatewayV2(transport_fn=fake))
    rt=app.state.runtime
    rt.repo.import_conversations('local',[dict(title='MIKH',messages=[
        dict(role='assistant',content=f'# SeedFlow\n### SF-{i:02} — Example\n**Position:** {i} of 43\n'+'description '*100)
        for i in range(1,44)])],filename='test.json',platform='claude')
    evidence.build(rt,'local',topic_catalog.current_revision(rt,'local'))
    with TestClient(app) as client:
        res=client.post('/api/v2/work/stream',json=dict(prompt='Locate all 43 SeedFlow methodologies',
            provider='openrouter',model='auto',billed='platform'))
        assert res.status_code==200
        assert any('43/43 positions' in m for m in captured)
        assert all(f'SF-{i:02}' in res.text for i in range(1,44))
        import json
        done=next(json.loads(line[5:]) for line in res.text.splitlines()
                  if line.startswith('data:') and '"sources"' in line and '"session_id"' in line)
        assert len(done['sources'][0]['messages'])==43
        saved=client.get('/api/v2/work/sessions/'+done['session_id']).json()
        assert 'SF-43' in str(saved)

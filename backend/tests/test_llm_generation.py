from types import SimpleNamespace
from langchain_core.messages import AIMessage
from app.llm_generation import generate_answer
from app.rag import RAGEngine
from app.schemas import RAGQueryRequest


class Model:
    def __init__(self, content):
        self.content = content
    def invoke(self, messages):
        assert 'evidence' in messages[-1].content
        return AIMessage(content=self.content)


class DB:
    def get_user_access(self, actor):
        return {'data_domains': ['public']}
    def log_rag_query(self, *args):
        self.logged = args


def citation():
    return SimpleNamespace(id=1, model_dump=lambda: {'id': 1, 'summary': 'Evidence'})


def test_generation_filters_unknown_citations():
    result = generate_answer('question', [citation()], Model('{"statements":[{"text":"bad","citation_ids":[99]}],"gaps":[]}'))
    assert result['answer_type'] == 'insufficient'
    assert 'bad' not in result['answer']


def test_generation_retains_valid_citations_and_gaps():
    result = generate_answer('question', [citation()], Model('{"statements":[{"text":"Supported","citation_ids":[1]}],"gaps":["No B evidence"]}'))
    assert result['answer_type'] == 'grounded'
    assert '[1]' in result['answer']
    assert 'No B evidence' in result['answer']


def test_no_evidence_does_not_call_model(monkeypatch):
    def forbidden(*args):
        raise AssertionError('must not call model')
    monkeypatch.setattr('app.llm_generation.generate_answer', forbidden)
    engine = RAGEngine(DB())
    monkeypatch.setattr(engine, 'retrieve', lambda *args: ([], 0, []))
    result = engine.answer(RAGQueryRequest(project_id='p', question='unknown', mode='llm'), 'user')
    assert result.answer_type == 'insufficient'
    assert result.trace.generation_mode == 'llm_refused'


def test_disabled_model_is_explicit():
    import pytest
    from unittest.mock import patch
    with patch.dict('os.environ', {'RESEARCH_ENABLED': 'false'}):
        with pytest.raises(ValueError, match='LLM_DISABLED'):
            generate_answer('question', [citation()])


def test_api_llm_and_fallback(tmp_path, monkeypatch):
    from test_api import make_client
    payload = {'project_id': 'prj_ai_agent', 'question': '产品能力', 'mode': 'llm'}
    monkeypatch.setattr('app.llm_generation.generate_answer', lambda question, citations: {
        'answer': f'已验证 [{citations[0].id}]', 'answer_type': 'grounded', 'usage': {'total_tokens': 10}, 'model': 'fake'})
    with make_client(tmp_path) as client:
        response = client.post('/api/v1/rag/query', json=payload)
        assert response.status_code == 200
        assert response.json()['trace']['generation_mode'] == 'llm_grounded'
        assert response.json()['trace']['model_name'] == 'fake'
        def fail(*args):
            raise RuntimeError('secret must not leak')
        monkeypatch.setattr('app.llm_generation.generate_answer', fail)
        response = client.post('/api/v1/rag/query', json=payload)
        assert response.json()['trace']['generation_mode'] == 'extractive_fallback'
        assert 'secret must not leak' not in response.text
        assert response.json()['citations']

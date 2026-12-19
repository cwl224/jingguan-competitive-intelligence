from types import SimpleNamespace
from langchain_core.messages import AIMessage
from app.research_workflow import ResearchWorkflow
from app.schemas import CompetitiveAnalysisRequest


class DB:
    def get_user_access(self, actor):
        return {'data_domains': ['public']}
    def list_competitive_analyses(self, project):
        return []


class RAG:
    def __init__(self):
        self.calls = []
    def retrieve(self, project, query, filters, domains):
        self.calls.append((project, filters, domains))
        return [SimpleNamespace(item={'id': 'e1', 'summary': 'price changed'})], 1, []


class Model:
    def __init__(self, responses):
        self.responses = iter(responses)
    def bind_tools(self, tools):
        return self
    def invoke(self, messages):
        return next(self.responses)


def request():
    return CompetitiveAnalysisRequest(project_id='p', competitors=['A', 'B'], range_key='7d')


def call(competitor='A'):
    return AIMessage(content='', tool_calls=[{'name': 'search_knowledge', 'args': {'query': 'price', 'competitor': competitor}, 'id': 't1', 'type': 'tool_call'}])


def test_tool_loop_and_scope():
    rag = RAG()
    model = Model([call(), AIMessage(content='{"claims":[{"text":"change","evidence_ids":["e1"]}],"gaps":[]}')])
    result = ResearchWorkflow(DB(), rag, model).run(request(), 'user')
    assert result['status'] == 'completed'
    assert result['claims'][0]['evidence_ids'] == ['e1']
    assert rag.calls[0][0] == 'p'
    assert rag.calls[0][1].competitors == ['A']
    assert rag.calls[0][1].start_date
    assert rag.calls[0][2] == ['public']


def test_out_of_scope_tool_and_forged_citation():
    rag = RAG()
    model = Model([call('SECRET'), AIMessage(content='{"claims":[{"text":"fake","evidence_ids":["secret"]}],"gaps":[]}')])
    result = ResearchWorkflow(DB(), rag, model).run(request(), 'user')
    assert not rag.calls
    assert result['claims'] == []
    assert result['status'] == 'partial'


def test_loop_limit_enters_report_without_tools():
    class ReportModel(Model):
        def bind_tools(self, tools):
            outer = self
            class Bound:
                def invoke(self, messages):
                    return call()
            return Bound()
        def invoke(self, messages):
            assert '不得再调用工具' in messages[0].content
            return AIMessage(content='{"claims":[{"text":"partial","evidence_ids":["e1"]}],"gaps":["B evidence missing"]}')
    result = ResearchWorkflow(DB(), RAG(), ReportModel([]), max_rounds=1).run(request(), 'user')
    assert result['status'] == 'partial'
    assert result['claims']
    assert result['trace'][-1]['stage'] == 'report'


def test_detail_tool_cannot_read_arbitrary_id():
    class DetailModel(Model):
        def invoke(self, messages):
            if len(messages) > 2:
                assert 'evidence_not_available' in messages[-1].content
            return super().invoke(messages)
    first = AIMessage(content='', tool_calls=[{'name':'get_evidence_detail','args':{'item_id':'secret'},'id':'t','type':'tool_call'}])
    result = ResearchWorkflow(DB(), RAG(), DetailModel([first, AIMessage(content='{"claims":[],"gaps":["missing"]}')])).run(request(), 'user')
    assert result['status'] == 'partial'


def test_report_format_retry_retains_evidence():
    model = Model([call(), AIMessage(content='bad'), AIMessage(content='{"claims":[{"text":"ok","evidence_ids":["e1"]}],"gaps":[]}')])
    result = ResearchWorkflow(DB(), RAG(), model, max_rounds=1).run(request(), 'user')
    assert result['status'] == 'completed'
    assert any(step.get('status') == 'invalid_format' for step in result['trace'])


def test_report_failure_preserves_evidence():
    model = Model([call(), AIMessage(content='bad'), AIMessage(content='still bad')])
    result = ResearchWorkflow(DB(), RAG(), model, max_rounds=1).run(request(), 'user')
    assert result['status'] == 'partial'
    assert result['evidence'][0]['id'] == 'e1'
    assert result['claims'] == []

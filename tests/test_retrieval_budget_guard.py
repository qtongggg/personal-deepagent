import json
from unittest.mock import patch

from src.skills.retriever_skill import reset_retrieval_budget, retriever_tool


def test_retrieval_budget_guard_blocks_after_cap():
    fake_chunks = [
        {"chunk_id": "c1", "document_name": "PaperA", "header_path": "/", "chunk_content": "Fact."}
    ]
    reset_retrieval_budget()
    with patch("src.skills.retriever_skill.retrieve_knowledge_chunks", return_value=fake_chunks) as mock_ret, \
         patch.dict("os.environ", {"MAX_RETRIEVAL_CALLS": "2", "ENABLE_EVIDENCE_GATE": "0"}):
        r1 = retriever_tool.invoke({"query": "q1"})
        r2 = retriever_tool.invoke({"query": "q2"})
        r3 = retriever_tool.invoke({"query": "q3"})

    assert isinstance(json.loads(r1), list)
    assert isinstance(json.loads(r2), list)
    assert "Retrieval budget reached (2/2 calls this turn)" in r3
    assert mock_ret.call_count == 2


def test_retrieval_budget_guard_resets_between_turns():
    fake_chunks = [
        {"chunk_id": "c1", "document_name": "PaperA", "header_path": "/", "chunk_content": "Fact."}
    ]
    with patch("src.skills.retriever_skill.retrieve_knowledge_chunks", return_value=fake_chunks), \
         patch.dict("os.environ", {"MAX_RETRIEVAL_CALLS": "1", "ENABLE_EVIDENCE_GATE": "0"}):
        reset_retrieval_budget()
        assert isinstance(json.loads(retriever_tool.invoke({"query": "q1"})), list)
        assert "Retrieval budget reached" in retriever_tool.invoke({"query": "q2"})

        reset_retrieval_budget()
        assert isinstance(json.loads(retriever_tool.invoke({"query": "q3"})), list)


def test_todo_write_parses_json_string_and_enforces_cap():
    import src.agent as agent_mod

    with patch.dict("os.environ", {"MAX_TODO_WRITES": "1"}):
        agent_mod.reset_todos()
        r1 = agent_mod.todo_write.invoke({"todos": '["Verify catalog", "Retrieve ReAct", "Synthesize"]'})
        assert "Updated todo list with 3 items." in r1
        read_back = agent_mod.todo_read.invoke({})
        assert "- Verify catalog" in read_back
        assert "- Retrieve ReAct" in read_back

        r2 = agent_mod.todo_write.invoke({"todos": ["Verify catalog — done"]})
        assert "Todo plan already recorded this turn (1/1)" in r2

        agent_mod.reset_todos()
        r3 = agent_mod.todo_write.invoke({"todos": ["Fresh turn task"]})
        assert "Updated todo list with 1 items." in r3

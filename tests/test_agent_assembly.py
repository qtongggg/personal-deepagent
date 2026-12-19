from src.utils.schemas import AgentResponse
from tests.mock_model import MockChatModel


def test_deep_research_agent_creation():
    from src.agent import create_deep_research_agent

    fake_model = MockChatModel(responses=["Test response"])
    agent = create_deep_research_agent(model=fake_model)
    assert agent is not None

    nodes = agent.get_graph().nodes
    assert "tools" in nodes


def test_run_agent_turn_execution():
    from src.agent import run_agent_turn

    fake_response = (
        "Here is the comparison:\n\n"
        "| Document | Title | Focus |\n"
        "|---|---|---|\n"
        "| IRP 5 | Sukuk | Challenges | Maqasid |\n"
        "\nReference: [IRP 5](https://ifikr.my/resources/irp-5-challenges-maqasid-sukuk/)"
    )
    fake_model = MockChatModel(responses=[fake_response])

    response = run_agent_turn(
        query="Compare IRP 5 and IRP 11",
        user_id="user_test",
        model=fake_model,
    )

    assert isinstance(response, AgentResponse)
    assert "IRP 5" in response.result
    # Table pipes should be sanitized into a 3-column table format
    assert "| IRP 5 | Sukuk — Challenges | Maqasid |" in response.result


def test_agent_tools_and_prompt_sync():
    from src.agent import get_agent_tools
    from src.prompt import load_system_prompt, SYSTEM_PROMPT

    tools = get_agent_tools(mode="hybrid")
    tool_names = [getattr(t, "name", str(t)) for t in tools]
    assert "code_dissector" in tool_names

    prompt = load_system_prompt()
    assert "code_dissector" in prompt
    assert "Protocol 5" in prompt or "PROTOCOL 5" in prompt
    assert "code_dissector" in SYSTEM_PROMPT


def test_create_deep_research_agent_caches_live_models(monkeypatch):
    """Verify compiled DeepAgent is cached for non-mock BaseChatModel and bypassed for MockChatModel."""
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    import src.agent as agent_mod

    class DummyLiveModel(BaseChatModel):
        model_name: str = "dummy-live-v1"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])

        def bind_tools(self, tools, **kwargs):
            return self

        @property
        def _llm_type(self) -> str:
            return "dummy-live"

    agent_mod.clear_agent_cache()
    build_calls = []
    orig_create = agent_mod.deepagents.create_deep_agent

    def spy_create(*args, **kwargs):
        build_calls.append(kwargs.get("model"))
        return orig_create(*args, **kwargs)

    monkeypatch.setattr(agent_mod.deepagents, "create_deep_agent", spy_create)

    a1 = agent_mod.create_deep_research_agent(model=DummyLiveModel())
    a2 = agent_mod.create_deep_research_agent(model=DummyLiveModel())
    assert a1 is a2
    assert len(build_calls) == 1

    # MockChatModel must never share cache across instances
    m1 = agent_mod.create_deep_research_agent(model=MockChatModel(responses=["1"]))
    m2 = agent_mod.create_deep_research_agent(model=MockChatModel(responses=["2"]))
    assert m1 is not m2
    assert len(build_calls) == 3

    agent_mod.clear_agent_cache()

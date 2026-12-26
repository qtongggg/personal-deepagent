from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ReferenceItem(BaseModel):
    document_name: str = Field(..., description="Document identifier, e.g. 'IRP 5'")
    title: Optional[str] = Field(None, description="Document title")
    author: Optional[str] = Field(None, description="Author names")
    year: Optional[int] = Field(None, description="Publication year")
    publisher: Optional[str] = Field(None, description="Publisher name")
    document_type: Optional[str] = Field(None, description="Document classification")
    source_url: Optional[str] = Field(None, description="Verbatim source URL on ifikr.my")
    section: Optional[str] = Field(None, description="Section header path")
    chunk_id: Optional[str] = Field(None, description="Unique chunk identifier")


class StageEvent(BaseModel):
    fn: str
    detail: str = ""
    elapsed_ms: Optional[float] = None
    status: str = "ok"
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None


class StageTiming(BaseModel):
    stage: str
    elapsed_ms: float
    detail: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    events: List[StageEvent] = Field(default_factory=list)


class QueryTrackingSummary(BaseModel):
    run_id: str
    total_latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    healing_prompt_tokens: int = 0
    healing_completion_tokens: int = 0
    stage_timings: List[StageTiming] = Field(default_factory=list)


class AgentResponse(BaseModel):
    result: str = Field(..., description="Sanitized scholarly markdown response")
    references: List[ReferenceItem] = Field(default_factory=list, description="Structured citation references")
    json_output: Dict[str, Any] = Field(default_factory=dict, description="Machine-readable structured payload")
    self_healing_applied: bool = Field(default=False, description="Whether self-healing reflection was triggered")
    faithfulness_score: Optional[float] = Field(default=None, description="Real-time decision faithfulness score")
    verified_by_decision_engine: bool = Field(default=False, description="Whether real-time decision verification passed")
    answer_relevance_score: Optional[float] = Field(default=None, description="Real-time answer relevance score")
    healing_strategy: Optional[str] = Field(default=None, description="Healing strategy applied if any")
    trace_id: Optional[str] = Field(default=None, description="Structured TaskTraceLog run identifier")
    tracking: Optional[QueryTrackingSummary] = Field(default=None, description="Start-to-end latency and token usage summary")


class ToolCallTrace(BaseModel):
    tool: str
    args: Dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = 0.0
    status: str = "ok"
    error: Optional[str] = None
    output_preview: Optional[str] = None


class TaskTraceLog(BaseModel):
    run_id: str
    timestamp: str
    source: str = "agent_turn"
    query: str
    skills_loaded: List[str] = Field(default_factory=list)
    tool_calls: List[ToolCallTrace] = Field(default_factory=list)
    retrieved_chunk_ids: List[str] = Field(default_factory=list)
    decision_engine: Optional[str] = None
    decision_elapsed_ms: Optional[float] = None
    faithfulness_score: Optional[float] = None
    flagged_claims: List[Dict[str, Any]] = Field(default_factory=list)
    evidence_gate_signals: List[Dict[str, Any]] = Field(default_factory=list)
    answer_relevance_score: Optional[float] = None
    self_healing_applied: bool = False
    healing_strategy: Optional[str] = None
    citation_verified: bool = True
    loop_detected: bool = False
    total_latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    stage_timings: List[StageTiming] = Field(default_factory=list)
    status: str = "pass"
    failure_category: Optional[str] = None
    final_answer: Optional[str] = None
    observed_chunks: List[Dict[str, Any]] = Field(default_factory=list)
    qa_audited: bool = False


class QueryHint(BaseModel):
    hint_id: str
    pattern: str
    rewritten_query: str
    ticket_id: Optional[str] = None
    created_at: Optional[str] = None


class ChunkEnrichment(BaseModel):
    chunk_id: str
    context_prefix: Optional[str] = None
    expand_neighbors: bool = False
    downrank_for_patterns: List[str] = Field(default_factory=list)
    document_name: Optional[str] = None


class ErrorTicket(BaseModel):
    ticket_id: str
    run_id: str
    status: str = "OPEN"
    category: str
    query: str
    observed_chunk_ids: List[str] = Field(default_factory=list)
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)
    qa_findings: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
    pr_url: Optional[str] = None
    commit_sha: Optional[str] = None
    attempts: int = 0


class QaRubricRule(BaseModel):
    rule_id: str
    ticket_id: Optional[str] = None
    applies_to: str = "all"
    check_type: str = "regex_absent"
    pattern: str = ""
    note: str = ""

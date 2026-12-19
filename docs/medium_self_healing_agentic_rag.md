<!--
MEDIUM PUBLISHING NOTES
- Title: I Got Tired of My RAG Agent Making Stuff Up, So I Added a 40ms Self-Healing Loop
- Subtitle: How I wired a local ModernBERT decision model into a LangGraph agent to catch bad claims before the user sees them, without paying LLM-as-a-judge latency.
- Tags (max 5): RAG, LLM, LangGraph, Python, Artificial Intelligence
- Image to drop in below subtitle: docs/images/self_healing_rag_architecture.png
-->

# I Got Tired of My RAG Agent Making Stuff Up, So I Added a 40ms Self-Healing Loop

*How I wired a local ModernBERT decision model into a LangGraph agent to catch bad claims before the user sees them, without paying LLM-as-a-judge latency.*

![Self-Healing Agentic RAG Architecture](images/self_healing_rag_architecture.png)

If you have built a RAG system for anything more serious than a weekend demo, you have probably seen this happen.

Your retrieval actually works. It pulls the right paragraphs from two different papers, hands them to the LLM, and then the LLM still mixes up the numbers between Paper A and Paper B in the final table. Or it slips in a fact it remembers from pretraining that was never in your documents at all.

Usually, the standard advice is to run Ragas or an LLM-as-a-judge offline in CI. That helps when you are tuning prompts, sure, but it does nothing for the user who already got the wrong answer five minutes ago.

The obvious fix is to run the faithfulness check live before returning the response. I looked into doing that with a second LLM call, and immediately ran into the wall everyone hits: asking another frontier model to grade every single reply adds 3 to 5 seconds of dead wait time and basically doubles your token bill. Nobody wants to wait 12 seconds for a research chat reply.

So while building my personal research agent ([Personal DeepAgent](https://github.com/qtongggg/personal-deepagent)), I tried a different setup: keep the big generative LLM for planning and writing, and offload all the fast yes/no checking to a small, non-generative encoder model running locally.

Here is how it ended up working, and a few messy things I had to fix along the way.

---

## Stop Using Generative LLMs for Yes/No Questions

A generative LLM predicts one token at a time. That is great when you want it to write a comparison table or plan a multi-step query. It is a terrible fit when you just want to know: *"Does this retrieved chunk actually support sentence #3?"*

Instead of prompting a second LLM to output a JSON paragraph explaining its reasoning, I wired in a small encoder-based decision model: **Laya** (built on ModernBERT-large) running locally in-process, with **Jev** (TypeSafe AI's cloud API) as a fallback if local weights are not loaded.

Instead of generating prose, these models answer fixed classification primitives in a single forward pass:
- `noul` gives a boolean confidence score from `0.0` to `1.0`
- `choice` picks from a fixed list of labels
- `score` returns a scalar rating

On my machine, a local pass takes around 30 to 40ms and costs nothing in output tokens. That latency drop is the whole reason live verification becomes realistic in the first place.

One thing I learned quickly when setting up local weights on Windows: you do *not* want model loading to block startup or break the whole app if someone runs offline. So I wrapped both engines behind one fail-open dispatcher (`src/utils/decision_engine.py`) with lazy singleton loading:

```python
# src/utils/decision_engine.py
def execute_decision(
    state: str,
    questions: Dict[str, Any],
    prefer_engine: Optional[str] = None,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    engine = (prefer_engine or os.environ.get("DECISION_ENGINE", "auto")).lower()

    if engine == "jev" or (api_key and engine != "laya"):
        jev_res = predict_jev(state, questions, api_key=api_key)
        if jev_res and jev_res.get("answers"):
            return jev_res

    if engine in ("laya", "auto") and os.environ.get("DISABLE_LOCAL_LAYA") != "1":
        laya_res = predict_laya(state, questions)
        if laya_res and laya_res.get("answers"):
            return laya_res

    if engine != "jev":
        jev_res = predict_jev(state, questions, api_key=api_key)
        if jev_res and jev_res.get("answers"):
            return jev_res

    return {"engine": "none", "elapsed_ms": 0.0, "answers": {}}
```

Once that wrapper existed, I realized I did not need three different evaluation libraries. The same `execute_decision()` call now handles three separate checkpoints in the repo: checking whether PDF chunks got cut mid-sentence during ingestion, reranking retrieved chunks into `strong` / `partial` / `wrong` (dropping `wrong` noise before it hits the prompt), and checking the final draft answer right before delivery.

---

## How the Live Self-Healing Loop Actually Runs

Inside `run_agent_turn()` (`src/agent.py`), after LangGraph finishes its tool calls and produces a draft reply, I do not send it straight back to the caller.

First, I grab all the chunks that came back from `knowledge_retriever` during that turn. Then `evaluate_faithfulness_jev()` splits the draft into individual factual statements and batches them into one parallel decision call:

```python
# src/utils/rag_evaluator.py
questions = {}
for idx, claim in enumerate(claims_sample):
    questions[f"claim_{idx}"] = {
        "type": "noul",
        "instructions": f"Does the text substantiate the statement: '{claim}'?"
    }
    questions[f"claim_{idx}_cat"] = {
        "type": "choice",
        "options": [
            "fully_substantiated",
            "subtle_extrapolation",
            "direct_contradiction",
            "unsupported_hallucination",
        ],
        "instructions": f"Classify the factual relationship between '{claim}' and the context."
    }

dec_res = execute_decision(state=combined_context, questions=questions)
```

Say the retrieved chunk states that Yao et al. (2022) evaluated ReAct on HotpotQA, and the draft says: *"ReAct was tested on HotpotQA and created by Google in 2018."*

The first claim comes back around `0.98` (`fully_substantiated`). The second drops to `0.08` (`direct_contradiction`). That pulls the faithfulness score to `0.50`, which fails the `0.80` gate.

When that happens, `run_agent_turn()` holds the draft back and sends a short reflection message back into the agent listing only the flagged lines:

```python
# src/agent.py
if faith_res.score >= 0.80 and not faith_res.unsupported_claims:
    verified_by_decision_engine = True
elif max_healing_retries > 0 and faith_res.unsupported_claims:
    unsupported_claims = [c.statement for c in faith_res.unsupported_claims]
    critique_prompt = (
        f"SELF-HEALING REFLECTION: Real-time System-1 evaluation detected "
        f"{len(unsupported_claims)} unsupported claim(s) in your previous draft:\n"
        + "\n".join(f"- {s}" for s in unsupported_claims[:5])
        + "\n\nPlease rewrite your final answer. Strictly ground all statements "
        "on the retrieved evidence, omitting or correcting any ungrounded assertions."
    )

    healing_turn = agent.invoke({
        "messages": [
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": raw_text},
            {"role": "user", "content": critique_prompt},
        ]
    })
```

A quick note on trade-offs: I intentionally capped `max_healing_retries` at `1`. Allowing unbounded retries sounds nice in theory until a stubborn prompt loops four times in a row. One targeted rewrite fixes almost every misattribution slip while keeping latency bounded. I also pass `verified_by_decision_engine`, `self_healing_applied`, and `faithfulness_score` out on the `AgentResponse` schema so the frontend can actually show whether a reply passed clean or got rewritten.

---

## Retrieval Fixes That Mattered Just as Much

Self-healing only catches the LLM misusing retrieved text. If retrieval pulls bad context to begin with, no fact-checker can save you. Three small changes made the biggest difference here.

**Stop sending counting questions to a vector DB.** Early on, asking *"How many papers on AI agents were published in 2023?"* would hit ChromaDB, pull `top_k=5`, and confidently answer "5" even when there were 12 in the dataset. Now pure counts and listings route straight to DuckDB SQL over `data/catalog.csv`, and the prompt explicitly tells the agent not to touch `knowledge_retriever` for those turns. Faster, exact, and it gives verbatim source URLs instead of guessed links.

**Parallelize inside each hop.** When comparing two papers, a naive multi-hop agent fetches Paper A's intro, waits 2.5s, fetches Paper B's intro, waits 2.5s, then fetches benchmarks one by one. Easy 12+ seconds gone. In my protocol (`AGENT.md`), Hop 1 fires catalog SQL and introductory retrieval for *both* papers in the same turn. Hop 2 takes whatever benchmark names Hop 1 uncovered and fires those deep dives in parallel too, dumping intermediate notes into a virtual scratchpad file (`write_file`) so raw chunks do not drown out the final synthesis turn.

**Hybrid search + noise pruning.** Every retrieval call fuses ChromaDB dense vectors with BM25 sparse keywords, then runs through the System-1 reranker to drop chunks labeled `wrong` before they enter the prompt.

---

## Keeping the Agent Modular (and Adding an AST Code Dissector)

Once you add five or six tools, stuffing every SQL schema, edge case, and usage rule into one giant system prompt starts hurting tool-calling reliability.

To keep the main prompt lean, each skill lives in its own folder with a `SKILL.md` file (`catalog_skill`, `retriever_skill`, `memory_skill`, `ingestion_skill`, `code_dissector_skill`). On startup, `SkillRegistry` walks `src/skills/**/SKILL.md`, parses the YAML frontmatter, and imports the callables via `importlib`. The agent can inspect a skill's full manual on demand via `read_skill_spec` instead of carrying everything in context from turn 1.

The last skill I added (`code_dissector`) came out of a personal annoyance: when you work with AI coding tools every day, it is way too easy to accept code you do not fully trace step by step. Asking an LLM to explain a 300-line Python file by dumping raw text often gets you hand-wavy summaries or missed helper calls.

So `code_dissector_skill.py` uses Python's built-in `ast` module (`ast.parse` and `ast.walk`) to pull the exact function start/end lines, input arguments, and every `ast.Call` inside the function before handing that structured slice to the LLM. It saves tokens and forces the walkthrough to stick to what the code actually calls.

---

## Honest Notes & Code

Is this setup bulletproof? No. Atomic statement decomposition still depends on splitting text cleanly, and if a retrieved chunk itself is vague, a small encoder can occasionally be strict on edge-case phrasing. Keeping the retry cap at `1` and making the decision engine fail-open were necessary to keep it predictable.

The whole thing is tested with 79 pytest unit and integration tests (including mocked tests for both clean passes and triggered self-healing rewrites), and all the code is up on GitHub if you want to poke around `src/agent.py` or `src/utils/decision_engine.py`:

[github.com/qtongggg/personal-deepagent](https://github.com/qtongggg/personal-deepagent)

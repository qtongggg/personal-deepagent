# AI Engineer Interview Master Guide — Bank Muamalat (R.A.C.E.)

**Candidate:** Mah Qin Tong  
**Target Role:** AI Engineer — **R.A.C.E.** (*Reengineering & AI-Automation Centre of Excellence*)  
**Location:** Bank Muamalat Malaysia Berhad · Head Office, Kuala Lumpur  
**Mode & Duration:** Online via Microsoft Teams · 45 Minutes  

---

## 0. Interview Agenda & Time Budget

| Segment | Time | Your Goal |
| :--- | :--- | :--- |
| **1. Introduction** | 5 mins | Crisp 60–90s pitch connecting your engineering mindset to R.A.C.E. |
| **2. Experience / Background** | 10 mins | Frame your skills around **reliability, automation, and business impact** (not just model demos). |
| **3. Technical / Project Discussion** | 20 mins | Present **Personal DeepAgent** (Architecture → Retrieval/SQL → Self-Healing → Benchmarks → Trade-offs). |
| **4. Q&A** | 10 mins | Ask smart questions about R.A.C.E.’s processes, vendor ecosystem, and 90-day expectations. |

---

## 1. What You Should Know About Bank Muamalat & R.A.C.E.

### A. R.A.C.E. (Your Target Team)
**R.A.C.E. = Reengineering & AI-Automation Centre of Excellence.** They have **3 core mandates**:
1. **Build new AI and automation solutions** (reengineering manual banking workflows).
2. **Keep the bank’s existing applications running well** (stability, support, observability, SLAs).
3. **Work closely with technology vendors & implementation partners** (integration, evaluation, UAT, delivery).

> **Key Mindset:** Don’t sound like a "notebook-only" AI candidate. Emphasize **process reengineering, deterministic guardrails, automated testing, and production reliability**.

### B. Company Strategy & Flagship Tech Initiatives
- **RISE26+ Strategy:** Bank Muamalat’s 5-year digital transformation roadmap. Instead of a risky "big-bang" replacement of legacy core banking, they used a **"speedboat" (sidecar) strategy**.
- **ATLAS Digital Bank (Built in 9 Months):**
  - Built on **Mambu** (cloud-native SaaS core banking) + **Backbase** (mobile/engagement UX) + **Google Cloud** (infra, BigQuery, Looker, AI, security).
  - Scaled to customer acquisition power equivalent to **~70 physical branches**, with **~60–61% new-to-bank** customers, **~95–96% straight-through processing (STP)**, and onboarding **under 2 minutes**.
  - Combines banking with daily faith-aligned lifestyle utilities (Prayer Times, Kiblat Finder, Daily Doa, Zakat/Qurban).
- **Publicly Reported AI & Automation Use Cases:**
  - **MAP (Muamalat Application Platform):** Automated document data capture & workflow automation for personal, education, and home financing.
  - **Vertex AI Search & Conversation (Gemini ecosystem):** Natural-language internal search over operational/research docs returning **answers with footnotes and traceable sources**.
  - **eKYC, AML & Fraud Monitoring:** Backed by **BigQuery** and Google Cloud security (Security Command Center / Chronicle / Mandiant Threat Intelligence) under Bank Negara Malaysia (BNM) compliance.

### C. Google Cloud Translated Into What You Already Know
*(If asked about GCP, be honest that your projects used open-source Python tools, and immediately show the 1-to-1 architectural mapping.)*

| Bank Muamalat’s GCP Service | Plain-English Role | Your Equivalent Skill in *Personal DeepAgent* |
| :--- | :--- | :--- |
| **Vertex AI** | Managed AI platform (models, endpoints, evals). | LangGraph + LLM + FlashRank + ModernBERT pipeline. |
| **Vertex AI Search** | Managed RAG over internal docs with **grounded citations**. | `retriever` skill + verbatim URL verifier + local ModernBERT grounding audit. |
| **Gemini** | Multimodal LLM (reads PDFs/text/images, calls tools). | Reasoning LLM calling `query_catalog_sql` / `retrieve_knowledge_chunks`. |
| **BigQuery** | Serverless enterprise SQL data warehouse. | **DuckDB** `catalog` skill (exact same SQL-over-structured-data pattern). |
| **Looker** | BI dashboards & governed metrics on top of BigQuery. | Structured reporting / analytics layer. |
| **Cloud Run** | Serverless container hosting for Python/FastAPI APIs. | Hosting your FastAPI backend (`src/api.py`). |

**Script if asked *"Have you used Google Cloud / Vertex AI?"*:**
> *"My hands-on projects so far have been built in Python using open-source frameworks—LangGraph, Chroma, BM25, DuckDB, and local ONNX/ModernBERT models—rather than managed Vertex AI in production. However, the architectural patterns are identical: separating semantic RAG from deterministic SQL (which maps directly to Vertex AI Search + BigQuery), enforcing grounding and citation checks, and exposing modular tools via clean APIs. Because I understand how retrieval, reranking, and evaluation work under the hood, picking up Vertex AI’s SDK and BigQuery is straightforward."*

---

## 2. Introduction (5 Minutes) — Ready-to-Use Script

> *"Hi, I’m Mah Qin Tong, thanks for having me today. I’m an AI Engineer focused on building reliable, production-ready agentic and automation systems—moving beyond basic prompt wrappers into architectures with deterministic tooling, document ingestion guardrails, and automated evaluation.*
>
> *Recently, I built **Personal DeepAgent**, an autonomous multi-hop research agent using LangGraph and LangChain’s `deepagents` harness. Instead of stuffing prompts with every tool schema and chunk, I designed it around just-in-time skill discovery, hybrid dense+BM25 retrieval with cross-encoder reranking, DuckDB for deterministic SQL queries, and a fast local ModernBERT verification loop.*
>
> *I’m really excited about **R.A.C.E.** at Bank Muamalat because your mandate—building practical AI and automation solutions while keeping core applications reliable and integrating cleanly with partners—matches how I like to engineer AI."*

---

## 3. How to Talk About the Skills You Have (10 Minutes)

Translate every technical skill you built into **banking & R.A.C.E. business value**:

| Your Skill | What You Built | How to Pitch It to Bank Muamalat (R.A.C.E.) |
| :--- | :--- | :--- |
| **LangGraph & Agent Orchestration** | Cyclic multi-hop `to_dos` planner + explicit state | *"I use LangGraph when a workflow needs branching, retries, and guaranteed step completion—not uncontrolled loops."* |
| **Context Engineering (`SKILL.md` + VFS)** | ~250-token initial context (95% token savings) + `/workspace/notes.md` | *"Keeps token costs predictable at scale and avoids 'lost-in-the-middle' errors on long banking documents."* |
| **Document Ingestion & Guardrails** | `PyMuPDF4LLM` + chunk health audit + **quarantine gate** | *"Directly applicable to financing/KYC document capture (like MAP)—blocks corrupted or unreadable PDFs before they poison downstream workflows."* |
| **Hybrid RAG + Cross-Encoder** | Chroma (dense) + Okapi BM25 (sparse) + RRF + FlashRank ONNX | *"Combines semantic understanding with exact keyword/code matching (crucial for policy IDs, product codes, and Islamic finance terms)."* |
| **Deterministic SQL (`DuckDB`)** | Routes count/inventory queries to ANSI SQL (`<10 ms`) | *"In banking, an LLM must never guess numbers from vector chunks. Structured queries go straight to SQL for 100% deterministic accuracy."* |
| **Fast Local Verifier & Self-Healing (`ModernBERT`)** | Local Laya (~30 ms, \$0 cost) + Jev cloud fallback | *"Fast, zero-API-cost grounding checks before an answer reaches the user—94%+ faithfulness with automatic fallback."* |
| **Engineering Rigor** | **78 / 78** automated unit & integration tests, output sanitizers | *"Shows I build maintainable systems with regression tests, not fragile prototypes."* |

### R.A.C.E. Behavioral / Scenario Questions (STAR Talking Points)
1. **"How do you decide between traditional automation (SQL/scripts/RPA) vs. an AI/LLM agent?"**
   - *Answer:* Start with process reengineering. If a step is deterministic (counting, validation, structured CRUD), use SQL/rules/APIs. Use LLMs only for unstructured tasks (messy PDFs, multi-hop synthesis, classification), wrapped in deterministic guardrails.
2. **"How do you integrate AI into existing bank apps without breaking stability?"**
   - *Answer:* Decouple via clean APIs/adapters, add graceful fallbacks (local → cloud, or safe manual-review routing), test in UAT/shadow mode, and gate releases with automated regression tests.
3. **"How would you evaluate a technology vendor pitching an AI solution?"**
   - *Answer:* Check 4 things beyond the demo: (1) Data privacy/residency, (2) Deterministic eval metrics on our own messy edge cases, (3) Total cost at scale (token burn vs. small models), (4) Clean API/MCP boundaries to avoid vendor lock-in.

---

## 4. Technical / Project Discussion: *Personal DeepAgent* (20 Minutes)

*(Accompanies `docs/Personal_DeepAgent_Interview_Deck.html` and `.pptx`)*

### 4-Layer Walkthrough Structure
1. **The Problem (Naive RAG Fails):**
   - Eagerly loading 15–30 tool schemas burns **4,000–8,000 tokens/turn**.
   - Single-pass top-$k$ misses multi-hop facts (e.g., *ReAct vs. Reflexion* missed *Reflexion* completely).
   - Vector search hallucinates counts (±50% error) and unescaped `|` breaks markdown tables.
2. **Paradigm 2 Architecture:**
   - **JIT Skill Discovery (`SKILL.md`):** Starts at **~250 tokens** (95% savings), loading `catalog`, `retriever`, `memory`, `ingestion`, or `code_dissector` on demand.
   - **Active Planner + VFS:** LangGraph `to_dos` state tracks every step; raw chunks offload to `/workspace/notes.md`.
3. **Hybrid Retrieval + Deterministic SQL:**
   - **Unstructured:** Chroma + BM25 → RRF → FlashRank ONNX cross-encoder (**+40.0% Fact Recall**).
   - **Structured:** DuckDB SQL over `catalog.csv` (**sub-10 ms, 100% exact counts** + verbatim canonical URLs).
4. **Fast Local ModernBERT Verifier & Empirical Results:**
   - **Laya** (local ModernBERT, ~30 ms, \$0.00) + **Jev** fallback audits grounding post-synthesis; rewrites ungrounded claims automatically.
   - **Benchmarks:**
     - **HotpotQA Exact Match & Recall:** `60.0%` → **`100.0%`** (+40% lift; e.g., *Kiss and Tell → Shirley Temple → Chief of Protocol of the United States*).
     - **Faithfulness:** **`94.0%+`**.
     - **Multi-Hop Cross-Paper Matrix:** 11-dimension comparison (*ReAct vs. Reflexion*).
     - **Automated Tests:** **`78 / 78` passed**.
5. **Trade-Offs & What You’d Scale Next:**
   - *Trade-offs:* Extra planning turns offset by `<40 ms` local ModernBERT and `<10 ms` SQL; bounded loops + VFS prevent token explosion.
   - *Next for enterprise:* Expand 5-case smoke benchmark to 200+ stratified queries in CI, add per-hop p95 latency/cost telemetry, package skills as MCP servers, and add PII/TTL governance on Mem0 memory.

---

## 5. Conceptual AI Engineer Q&A Cheat Sheet

- **What is MCP (Model Context Protocol)?**
  An open standard ("USB-C for AI apps") solving the $N \times M$ integration problem between AI apps and external tools/data. Runs Client–Server over JSON-RPC (`stdio` locally, Streamable HTTP/SSE remotely) with 3 primitives: **Tools** (actions), **Resources** (read-only data), and **Prompts** (templates). *Function calling* is how an LLM requests a tool in one API call; *MCP* is the standardized discovery and transport protocol across decoupled servers.
- **LangChain vs. LangGraph?**
  **LangChain** is for linear/DAG chains (LCEL) and model/retriever integrations. **LangGraph** is for **stateful, cyclic, multi-actor graphs** with explicit shared `State`, conditional edges, retries, and human-in-the-loop checkpoints.
- **Naive RAG vs. Agentic RAG?**
  Naive RAG does one blind top-$k$ vector lookup and generates. Agentic RAG plans, routes between tools (Hybrid Search vs. SQL), verifies evidence, and iterates across hops.
- **RAG vs. Fine-Tuning?**
  Use **RAG** for dynamic, citable knowledge (policies, rates, documents). Use **Fine-Tuning / small models** (like ModernBERT) for fast, low-cost routing, classification, and verification.
- **Bi-Encoder vs. BM25 vs. Cross-Encoder?**
  Bi-encoders (dense embeddings) capture semantics fast; BM25 captures exact acronyms/IDs; Cross-encoders attend to `(query, chunk)` jointly for high precision as a Stage-2 reranker on top candidates.
- **ReAct vs. Plan-and-Execute?**
  ReAct reasons step-by-step (`Thought → Action → Observation`); Plan-and-Execute creates an explicit checklist first (`to_dos`) so complex multi-step tasks don't skip steps.
- **How to Evaluate RAG?**
  Split into **Retrieval** (Context Recall, Precision, MRR) and **Generation** (Faithfulness/Groundedness, Answer Relevance, Exact Match), combining deterministic checks (SQL/URL/schema) with fast classifiers or LLM-as-a-judge.

---

## 6. Questions to Ask R.A.C.E. (10-Min Q&A) & Salary Prep

### Smart Questions to Ask Them
1. *"In **R.A.C.E.**, what’s the current split of work for this role between building new AI/automation solutions, supporting existing applications, and working with external vendors/partners?"*
2. *"What banking workflows is R.A.C.E. prioritizing for automation right now—document/financing capture like MAP, internal knowledge search, or customer-facing journeys in ATLAS?"*
3. *"In a regulated Islamic banking environment, what evaluation and guardrail standards does the team require before moving a GenAI or automation workflow into production?"*
4. *"What would a successful first 60–90 days look like for someone stepping into this role?"*

### Salary Reference (Kuala Lumpur / Malaysian Banking)
- **Junior (0–2 yrs):** RM 5,000 – RM 9,000 (banking IT often RM 4,500 – RM 7,500 base)
- **Mid-Level (3–5 yrs):** RM 8,000 – RM 13,000 (banking IT often RM 7,500 – RM 12,000 base)
- **Senior (6+ yrs):** RM 13,000 – RM 22,000+
- **Remember Total Package:** Ask about **bonuses (2–4+ months)**, **preferential Islamic staff financing** (housing/car/personal), medical insurance, and allowances.

# MAH QING TONG (QT) — CURRICULUM VITAE & RESUME

## Personal Identity & Contact Information
- **Name**: Mah Qing Tong (QT)
- **Role**: LLM Engineer | AI Engineer
- **Location**: Subang Jaya, Selangor, Malaysia (UTC+8)
- **Phone**: 016-396 0009
- **Email**: smartqingtong@gmail.com
- **LinkedIn**: https://www.linkedin.com/in/qing-tong-mah-611a18276
- **GitHub**: https://github.com/qtongggg

## Professional Summary
Solutions-driven LLM Engineer at Zetrix AI with a Bachelor of Computer Science in Data Science from Monash University Malaysia. Specializes in production AI Agent Harnesses, Custom Agent Skills (`SKILL.md` / CLI / MCP), and Self-Healing Agentic RAG — building automated thinking-procedure auditors, stage-level latency profilers, and closed-loop QA systems that make agents measurably more reliable run after run. Frequently serving as the Person-in-Charge (PIC) across key AI initiatives, adept at bridging business requirements with robust technical architecture to lead projects from initial scoping to production delivery.

## Technical Skills
- **Agentic Systems & Custom Skills**: Custom Agent Skills (`SKILL.md` + CLI), Model Context Protocol (MCP), LangGraph, LangChain, Dify (Agent Workflows & Knowledge Bases), Multi-Agent Orchestration, Agent Trace & Thinking-Procedure Auditing, Automated E2E QA & Latency Profiling, Human-in-the-Loop (HITL), Prompt Engineering.
- **Self-Healing RAG & Evaluation**: Closed-Loop Self-Healing, System-1 Decision Modeling (Gemini Decision 2 / Laya / Jev), Hybrid Search, Dense & Sparse Retrieval (BM25), Qdrant, ChromaDB, Cross-Encoder Reranking, Multi-Hop Retrieval, Hierarchical Ingestion.
- **Programming & Backend**: Python, FastAPI, TypeScript, JavaScript, SQL, REST APIs, Next.js, Server-Sent Events (SSE), Playwright.
- **Machine Learning**: PyTorch, Hugging Face Transformers, BERT Prefix Prompt-Tuning, CNNs, Embeddings, Self-Attention from scratch.
- **Databases & DevOps**: PostgreSQL, DuckDB, MongoDB, Git, Git Worktrees, Docker, Linux, Pytest, GitHub Actions, CI/CD.

## Professional Experience

### Zetrix AI — LLM Engineer
- **Duration**: June 2026 – Present (Full-time)
- **Location**: Kuala Lumpur / Selangor, Malaysia
- **Core Engineering Achievements**:
  - **Enterprise AI Workflows & Automated QA Agent**: Architected Dify-based AI workflows for enterprise SOP retrieval and developed an automated batch QA evaluation agent, slashing manual regression testing time by over 70% while guaranteeing multi-turn accuracy.
  - **Section-Aware RAG Ingestion**: Built automated preprocessing pipelines to convert unstructured PDF research into hierarchical Markdown before chunking, improving downstream retrieval recall by 28% in measured evaluations.
  - **Agentic RAG & Deterministic Execution**: Developed the i-FIKR Islamic knowledge agent over 870+ records, integrating vector search with custom Python and Pandas tools for accurate multi-criteria filtering and tally operations.
  - **Multi-Hop Retrieval & Citation Grounding**: Implemented a two-stage retrieval workflow combining catalog-level metadata grounding with targeted document retrieval, enabling cross-document comparisons with verifiable sub-chunk citations.
  - **Conversational Booking Agent**: Built an interactive property booking agent supporting real-time availability checks, appointment booking, schedule reviews, and Human-in-the-Loop (HITL) handoffs.

### NIQ (NielsenIQ) — Data Input Validation Intern
- **Duration**: November 2024 – February 2025 (Internship)
- **Location**: Subang Jaya, Selangor, Malaysia
- **Core Engineering Achievements**:
  - **Large-Scale Dataset Validation**: Processed and validated retail datasets containing thousands of records per batch, ensuring data consistency and integrity for downstream analytics.
  - **Rule-Based Anomaly Detection**: Applied logic-driven validation techniques to identify catalog inconsistencies and data anomalies, improving regional data reliability.
  - **Cross-Regional Collaboration**: Collaborated with Malaysia and Vietnam teams to investigate data issues and standardise data validation practices.

## Technical Projects
*AI application development • RAG • Agentic systems • Backend engineering*

### 1. Personal DeepAgent — Multi-Agent Self-Improving RAG System
- **Stack**: LangGraph, LangChain `deepagents`, Agent Skills (`SKILL.md`), Gemini Decision 2, Jev, Laya, ChromaDB, BM25, DuckDB, FlashRank, FastAPI, SSE
- **Overview**: A decoupled **3-agent self-improving research & RAG system** (*Live Query Agent* → *Independent QA Agent* → *Self-Improve / Auto-Healer*) coordinated through a shared `memory/` harness with deterministic tool execution and automated regression testing.
- **Key Capabilities**:
  - Architected a **3-agent decoupled harness** sharing `memory/` (`decisions.md` invariants, `ticket_index.md`, and `<=45`-line Spec Cards) so every live trace is audited offline without supervisor-LLM overhead; added `--real-bugs-only` QA triage and auto-exported regressions (`tests/regressions/auto_cases.json`).
  - Implemented dynamic **Agent Skills (`SKILL.md`)**, **DuckDB SQL** exact catalog querying, and **hybrid retrieval** (ChromaDB + BM25 + RRF + FlashRank) with **`_BM25_CACHE` (`-39.3%` Stage 1 latency)**, a hard `ContextVar` retrieval cap cutting 3-paper synthesis tokens **`47.4%`** (`94.3K → 49.7K`) and latency **`24.9%`**, and an **Early-Stop Guard** cutting unanswerable-query latency **`65%`** (`22.68 s → 7.99 s`) and tokens **`72%`**.
  - Built a unified **System-1 Decision Engine** supporting **Google Gemini Decision 2 (`0` output tokens)**, **Jev Cloud**, and thread-safe local **Laya** — powering a pre-synthesis **Sufficiency & Cross-Source Conflict Gate**, Loop-1 closed-loop self-healing, and `safe_refusal_or_meta` claim auditing (**`6/6` vs. Jev `4/6`** on real-claim calibration).
  - Validated on a reproducible **5-scenario live benchmark** vs. Naive RAG (**`5/5` task completion**, `0.824–1.000` faithfulness, exact DuckDB SQL counts vs. Naive RAG hallucinating from chunks) and exposed via an async **FastAPI + SSE Live Arena UI**.

### 2. Universal Agent Output Auditor & Engineering Skills Suite
- **Stack**: Agent Skills (`SKILL.md`), Python CLI, Playwright, JSONL Audit Ledger, Git Worktrees, Pytest
- **Overview**: A suite of reusable, deterministic Agent Skills engineered to audit agent reasoning/tool behavior, profile wall-clock latency bottlenecks, gate live E2E regressions, and automate Loop-2 self-healing PRs.
- **Key Capabilities**:
  - Built **`agent-output-auditor`** (`SKILL.md` + `audit_agent_run.py` CLI), a platform-agnostic auditor for LangGraph, Dify, MCP, and OpenAI/Gemini/Anthropic traces that detects `RETRY_LOOP`, `DUPLICATE_TOOL_ARGS`, `STEP_BLOAT`, and `FLAWED_PREMISE`, tracking versioned before-vs-after deltas in `audit_ledger.jsonl` (verified `9 → 5` steps on 3-paper synthesis).
  - Authored **`profiling-arena-latency`** (`profile_arena.py`) and **`live-arena-qa`** (`qa_arena_smoke.py`) executable skills for stage-level latency profiling (pinpointing BM25 rebuilds for `-39%` Stage 1 latency) and automated Playwright SSE/schema/console regression gating.
  - Engineered **`self-healing-loop`**, a Loop-2 operational skill automating continuous adversarial/chaos probing, `BugMiner` failure triage, cumulative regression export (`tests/regressions/auto_cases.json`), and isolated git-worktree Draft PR generation.

### 3. AI Job Search & Resume Agent
- **Stack**: LangChain, MCP, Qdrant, Hybrid Search, JSearch API
- **Overview**: Autonomous multi-agent pipeline automating job retrieval, semantic candidate ranking, and personalized outreach drafting.
- **Key Capabilities**:
  - Designed a **multi-agent LLM application** automating job discovery, semantic candidate ranking, resume analysis, and personalised outreach drafting.
  - Implemented dense and sparse BM25 **hybrid retrieval with cross-encoder reranking** in **Qdrant** for high-precision resume-to-job matching.
  - Developed an **orchestration workflow** managing query rewriting, information retrieval, ranking, and final response generation.

### 4. Smart Expense Tracker by OCR & AI Analytics
- **Stack**: Kotlin, Firebase, Taggun OCR, Real-Time Database, Mobile Architecture
- **Overview**: End-to-end mobile expense management and receipt parsing application.
- **Key Capabilities**:
  - Developed an end-to-end mobile application using Kotlin and Firebase, enabling real-time database synchronization and secure user authentication.
  - Integrated Taggun OCR and AI-driven categorization to automate receipt text extraction and generate real-time financial insights for users.

## Education
- **Institution**: Monash University Malaysia
- **Degree**: Bachelor of Computer Science in Data Science
- **Duration**: February 2023 – December 2025
- **Academic Standing**: CGPA: 3.36 / 4.00
- **Academic Learnings & Deep Learning Research**:
  - **Deep Learning & Neural Architectures**: Implemented Multi-Head Self-Attention modules, Position-wise Feed-Forward networks, and Transformer Encoders from scratch in PyTorch; architected Prefix Prompt-Tuning pipelines for BERT adaptation and evaluated RNN/LSTM/GRU sequential models across multi-class benchmarks.
  - **Computer Science & Data Science Foundations**: Mastered advanced Algorithms & Data Structures, Big Data Management, Data Visualization, Relational & Distributed Databases, Cybersecurity principles, and Object-Oriented Software Engineering.

## Leadership & Honors
- **President of Diabolo Society**: Foon Yew High School (Jan 2019 – Dec 2021) — Directed society operations, organized performances, led weekly training programs, and coordinated major cultural events.
- **Monash Coding League 2024**: Competitive algorithmic programming challenge.
- **ExxonMobil DataWorks Challenge 2024**: Data analytics and predictive modeling competition.
- **Leadership Champ by YCA**: Youth leadership and collaborative management accreditation.

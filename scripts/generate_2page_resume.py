import os
import fitz  # PyMuPDF
from playwright.sync_api import sync_playwright

def generate_2page_resume():
    # Absolute paths
    docs_dir = r"c:\Users\User\Documents\antigravity\personal-deepagent\docs"
    html_file = os.path.join(docs_dir, "Mah_Qing_Tong_Resume_2Page.html")
    pdf_file = os.path.join(docs_dir, "Mah_Qing_Tong_Resume_2Page.pdf")
    
    p1_img = r"C:\Users\User\.gemini\antigravity\brain\b087c6a0-4b1f-4c82-b517-476d1b84e494\resume_2page_preview_p1.png"
    p2_img = r"C:\Users\User\.gemini\antigravity\brain\b087c6a0-4b1f-4c82-b517-476d1b84e494\resume_2page_preview_p2.png"

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>Mah Qing Tong — Resume</title>
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');

    @page {{
      size: A4;
      margin: 9mm 13mm 9mm 13mm;
    }}

    * {{
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }}

    body {{
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      color: #0f172a;
      background: #ffffff;
      font-size: 8.8pt;
      line-height: 1.45;
      -webkit-font-smoothing: antialiased;
    }}

    .resume-page {{
      width: 100%;
      box-sizing: border-box;
    }}

    .page-break-before {{
      page-break-before: always;
      padding-top: 4px;
    }}

    .avoid-break {{
      page-break-inside: avoid;
    }}

    /* Header */
    .header {{
      border-bottom: 2px solid #881337;
      padding-bottom: 8px;
      margin-bottom: 10px;
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
    }}

    .header-left {{
      flex-shrink: 0;
    }}

    .name-title h1 {{
      font-size: 21.5pt;
      font-weight: 700;
      color: #0f172a;
      letter-spacing: -0.02em;
      line-height: 1.1;
    }}

    .name-title .title {{
      font-size: 10.2pt;
      font-weight: 600;
      color: #881337;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      margin-top: 3px;
    }}

    .contact-info {{
      text-align: right;
      font-size: 8.5pt;
      color: #475569;
      line-height: 1.48;
      margin-left: 16px;
    }}

    .contact-info > div {{
      white-space: nowrap;
    }}

    .contact-info a {{
      color: #881337;
      text-decoration: none;
      font-weight: 500;
    }}

    .contact-info a:hover {{
      text-decoration: underline;
    }}

    .contact-info .dot {{
      color: #94a3b8;
      margin: 0 4px;
    }}

    /* Section Headers */
    .section {{
      margin-bottom: 12.5px;
    }}

    .section-header {{
      display: flex;
      align-items: center;
      gap: 6px;
      margin-bottom: 7px;
      padding-bottom: 2.5px;
      border-bottom: 1px solid #e2e8f0;
    }}

    .section-header .bar {{
      width: 4px;
      height: 12px;
      background-color: #881337;
      border-radius: 2px;
    }}

    .section-header span {{
      font-size: 9.5pt;
      font-weight: 700;
      color: #881337;
      text-transform: uppercase;
      letter-spacing: 0.06em;
    }}

    .section-subtitle {{
      font-size: 8.2pt;
      color: #64748b;
      margin-top: -3px;
      margin-bottom: 5px;
      font-style: italic;
    }}

    /* Paragraphs and Items */
    .summary-text {{
      color: #334155;
      text-align: justify;
      font-size: 8.95pt;
      line-height: 1.48;
    }}

    .item {{
      margin-bottom: 9.5px;
    }}

    .item:last-child {{
      margin-bottom: 0;
    }}

    .item-header {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 8px;
      margin-bottom: 2px;
    }}

    .item-title {{
      font-size: 9.4pt;
      font-weight: 700;
      color: #0f172a;
    }}

    .item-subtitle {{
      font-size: 8.95pt;
      font-weight: 600;
      color: #334155;
    }}

    .item-date {{
      font-size: 8.3pt;
      font-weight: 600;
      color: #64748b;
      white-space: nowrap;
      margin-left: auto;
      text-align: right;
    }}

    /* Tags: strictly right-aligned, atomic tags with dot never hanging */
    .item-tags {{
      font-size: 8.05pt;
      font-family: 'JetBrains Mono', monospace;
      color: #881337;
      font-weight: 500;
      text-align: right;
      margin-left: auto;
      line-height: 1.35;
    }}

    .tag-item {{
      display: inline-block;
      white-space: nowrap;
    }}

    .tag-sep {{
      color: #881337;
      margin: 0 3px;
    }}

    /* Bullets */
    .bullets {{
      list-style-type: none;
      padding-left: 0;
      margin-top: 3.5px;
    }}

    .bullets li {{
      position: relative;
      padding-left: 12px;
      margin-bottom: 4.5px;
      color: #334155;
      font-size: 8.55pt;
      line-height: 1.44;
      text-align: justify;
    }}

    .bullets code {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 8.0pt;
      color: #0f172a;
    }}

    .bullets li:last-child {{
      margin-bottom: 0;
    }}

    .bullets li::before {{
      content: "•";
      position: absolute;
      left: 1px;
      color: #881337;
      font-size: 10.5pt;
      line-height: 1.1;
    }}

    .bullets strong {{
      color: #0f172a;
      font-weight: 600;
    }}

    /* Skills Grid */
    .skills-grid {{
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}

    .skill-row {{
      display: flex;
      font-size: 8.6pt;
      line-height: 1.44;
    }}

    .skill-label {{
      width: 185px;
      font-weight: 600;
      color: #0f172a;
      flex-shrink: 0;
    }}

    .skill-list {{
      color: #334155;
      flex-grow: 1;
    }}
  </style>
</head>
<body>

  <!-- ============================================================ -->
  <!-- PAGE 1: HEADER, SUMMARY, SKILLS, EXPERIENCE                  -->
  <!-- ============================================================ -->
  <div class="resume-page" id="page-1">

    <!-- HEADER -->
    <header class="header">
      <div class="header-left">
        <div class="name-title">
          <h1>MAH QING TONG</h1>
          <div class="title">LLM ENGINEER | AI ENGINEER</div>
        </div>
      </div>
      <div class="contact-info">
        <div>
          <span>Subang Jaya, Selangor, Malaysia</span>
          <span class="dot">•</span>
          <span>016-396 0009</span>
          <span class="dot">•</span>
          <a href="mailto:smartqingtong@gmail.com">smartqingtong@gmail.com</a>
        </div>
        <div>
          <a href="https://www.linkedin.com/in/qing-tong-mah-611a18276">linkedin.com/in/qing-tong-mah-611a18276</a>
          <span class="dot">•</span>
          <a href="https://github.com/qtongggg">github.com/qtongggg</a>
        </div>
      </div>
    </header>

    <!-- PROFESSIONAL SUMMARY (WITH PIC & END-TO-END PROJECT RESPONSIBILITY) -->
    <section class="section">
      <div class="section-header">
        <div class="bar"></div>
        <span>Professional Summary</span>
      </div>
      <p class="summary-text">
        <strong>LLM Engineer at Zetrix AI</strong> (BCompSc Data Science, <strong>Monash University Malaysia</strong>) owning the <strong>end-to-end AI engineering lifecycle</strong> from scoping and architecture to production delivery. Specializes in <strong>AI Agent Harnesses, Custom Agent Skills (<code>SKILL.md</code>, <code>GEMINI.md</code>, CLI, MCP)</strong>, and <strong>Self-Healing Agentic RAG</strong>, building platform-agnostic thinking-procedure auditors, stage-level latency profilers, automated Playwright QA gates, and JIRA-to-Dify DevOps harnesses that make AI agents measurably more reliable run after run. Frequently serves as Person-in-Charge (PIC), bridging business requirements with deterministic full-stack execution.
      </p>
    </section>

    <!-- TECHNICAL SKILLS -->
    <section class="section">
      <div class="section-header">
        <div class="bar"></div>
        <span>Technical Skills</span>
      </div>
      <div class="skills-grid">
        <div class="skill-row">
          <span class="skill-label">Agentic Systems & Skills:</span>
          <span class="skill-list">Custom Agent Skills (SKILL.md + CLI), Google Antigravity (GEMINI.md, AGENTS.md), Model Context Protocol (MCP), LangGraph, LangChain, Dify (Agent Workflows & Knowledge Bases), Multi-Agent Orchestration, Agentic DevOps (JIRA, Dify, Playwright), HITL</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Agent Eval & Auditing:</span>
          <span class="skill-list">Agent Trace & Thinking-Procedure Auditing (agent-output-auditor), JSONL Delta Ledgers, Stage-Level Latency Profiling, Automated E2E QA Gating, Continuous Eval & Failure Triage, Isolated Git-Worktree Draft PRs</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Self-Healing RAG & Retrieval:</span>
          <span class="skill-list">Closed-Loop Reflection, Non-Generative Verification Models (Gemini Decision 2 / Laya ModernBERT / Jev), Hybrid Search (BM25 + Dense + RRF), Qdrant, ChromaDB, FlashRank Reranking, Multi-Hop Retrieval, Hierarchical Ingestion</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Programming & Backend:</span>
          <span class="skill-list">Python, FastAPI, TypeScript, JavaScript, SQL, REST APIs, Next.js, SSE, Playwright</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">ML, Databases & DevOps:</span>
          <span class="skill-list">PyTorch, Hugging Face Transformers, BERT Prefix Prompt-Tuning, DuckDB, PostgreSQL, MongoDB, Git, Docker, Linux, Pytest, GitHub Actions, CI/CD</span>
        </div>
      </div>
    </section>

    <!-- PROFESSIONAL EXPERIENCE -->
    <section class="section">
      <div class="section-header">
        <div class="bar"></div>
        <span>Professional Experience</span>
      </div>

      <!-- Zetrix AI -->
      <div class="item">
        <div class="item-header">
          <div>
            <span class="item-title">Zetrix AI</span>
            <span class="item-subtitle"> | LLM Engineer</span>
          </div>
          <span class="item-date">JUN 2026 – PRESENT</span>
        </div>
        <ul class="bullets">
          <li><strong>End-to-End Antigravity DevOps & QA Skills (<code>SKILL.md</code>):</strong> Engineered a reusable, ready-to-use Google Antigravity <code>SKILL.md</code> harness (<code>jira-dify-debugger</code>, <code>dify-qa-evaluator</code>, <code>jira-ticket-logger</code>) automating the full JIRA-to-Dify lifecycle, from ticket intake and trace diagnosis to prompt, skill, and post-processing patching, <code>DEV</code> staging deployment, $0 local Laya/rubric QA gating, Playwright evidence capture, and human-approved <code>MAIN</code> promotion, slashing manual regression testing time by over 70%.</li>
          <li><strong>Section-Aware RAG Ingestion:</strong> Built automated preprocessing pipelines to convert unstructured PDF research into hierarchical Markdown before chunking, improving downstream retrieval recall by 28% in measured evaluations.</li>
          <li><strong>Agentic RAG & Deterministic Execution:</strong> Developed the i-FIKR Islamic knowledge agent over 870+ records, integrating vector search with custom Python and Pandas tools for accurate multi-criteria filtering and tally operations.</li>
          <li><strong>Multi-Hop Retrieval & Citation Grounding:</strong> Implemented a two-stage retrieval workflow combining catalog-level metadata grounding with targeted document retrieval, enabling cross-document comparisons with verifiable sub-chunk citations.</li>
          <li><strong>Conversational Booking Agent:</strong> Built an interactive property booking agent supporting real-time availability checks, appointment booking, schedule reviews, and Human-in-the-Loop (HITL) handoffs.</li>
        </ul>
      </div>

      <!-- NIQ (NielsenIQ) -->
      <div class="item" style="margin-top: 6px;">
        <div class="item-header">
          <div>
            <span class="item-title">NIQ (NielsenIQ)</span>
            <span class="item-subtitle"> | Data Input Validation Intern</span>
          </div>
          <span class="item-date">NOV 2024 – FEB 2025</span>
        </div>
        <ul class="bullets">
          <li><strong>Large-Scale Dataset Validation:</strong> Processed and validated retail datasets containing thousands of records per batch, ensuring data consistency and integrity for downstream analytics.</li>
          <li><strong>Rule-Based Anomaly Detection:</strong> Applied logic-driven validation techniques to identify catalog inconsistencies and data anomalies, improving regional data reliability.</li>
          <li><strong>Cross-Regional Collaboration:</strong> Collaborated with Malaysia and Vietnam teams to investigate data issues and standardise data validation practices.</li>
        </ul>
      </div>
    </section>

  </div>

  <!-- ============================================================ -->
  <!-- PAGE 2: TECHNICAL PROJECTS, EDUCATION, LEADERSHIP & HONORS   -->
  <!-- ============================================================ -->
  <div class="resume-page page-break-before" id="page-2">

    <!-- PERSONAL PROJECTS -->
    <section class="section">
      <div class="section-header">
        <div class="bar"></div>
        <span>Personal Projects</span>
      </div>
      <div class="section-subtitle">Agent Harness & Custom Skills Engineering • Self-Healing RAG • Automated Evaluation & DevOps</div>

      <!-- Project 1: Personal DeepAgent -->
      <div class="item avoid-break">
        <div class="item-header">
          <span class="item-title">Personal DeepAgent: Self-Improving RAG</span>
          <div class="item-tags">
            <span class="tag-item">LangGraph</span>
            <span class="tag-item"><span class="tag-sep">•</span>Gemini Decision 2</span>
            <span class="tag-item"><span class="tag-sep">•</span>Jev/Laya</span>
            <span class="tag-item"><span class="tag-sep">•</span>DuckDB</span>
            <span class="tag-item"><span class="tag-sep">•</span>FastAPI</span>
          </div>
        </div>
        <ul class="bullets">
          <li><strong>3-Agent Decoupled Harness & Runtime Skills:</strong> Architected a decoupled <em>Live Query Agent → Independent QA Agent → Auto-Healer</em> harness sharing <code>memory/</code> invariants (<code>decisions.md</code>, <code>ticket_index.md</code>, &le;45-line Spec Cards) and dynamically loaded runtime <code>SKILL.md</code> tools (<code>catalog</code>, <code>retriever</code>, <code>ingestion</code>, <code>code_dissector</code>, <code>memory</code>), plus active planning and an AST Code Dissector.</li>
          <li><strong>Fast Verification Engine & Closed-Loop Self-Healing:</strong> Built a unified non-generative verification layer supporting <strong>Google Gemini Decision 2 ($0 output tokens)</strong>, <strong>Jev Cloud</strong>, and local <strong>Laya ModernBERT</strong> to run pre-synthesis evidence/conflict gating, in-flight reflection rewrites, and refusal/meta claim auditing (<strong>6/6 vs. Jev 4/6</strong> on real-claim calibration).</li>
          <li><strong>Hybrid Retrieval, DuckDB SQL & Budget Guards:</strong> Combined ChromaDB + BM25 + RRF + FlashRank with exact <strong>DuckDB SQL</strong> catalog querying; engineered <code>_BM25_CACHE</code> (<strong>-39.3%</strong> Stage 1 latency), a hard <code>ContextVar</code> retrieval cap cutting 3-paper synthesis tokens <strong>47.4%</strong> (<code>94.3K → 49.7K</code>) and latency <strong>24.9%</strong>, and an Early-Stop Guard cutting unanswerable-query latency <strong>65%</strong> and tokens <strong>72%</strong>.</li>
          <li><strong>Live Arena & Verification:</strong> Validated on a reproducible <strong>5-scenario live benchmark</strong> vs. Naive RAG (<strong>5/5 task completion</strong>, <code>0.824–1.000</code> faithfulness, exact SQL counts vs. Naive RAG chunk hallucinations); shipped with an async <strong>FastAPI + SSE Live Arena UI</strong> and <strong>190+ pytest tests</strong>.</li>
        </ul>
      </div>

      <!-- Project 2: Universal Agent Output Auditor & Engineering Skills Suite -->
      <div class="item avoid-break" style="margin-top: 8px;">
        <div class="item-header">
          <span class="item-title">Universal Agent Output Auditor & Engineering Skills Suite</span>
          <div class="item-tags">
            <span class="tag-item">SKILL.md</span>
            <span class="tag-item"><span class="tag-sep">•</span>Python CLI</span>
            <span class="tag-item"><span class="tag-sep">•</span>Playwright</span>
            <span class="tag-item"><span class="tag-sep">•</span>Git Worktrees</span>
          </div>
        </div>
        <ul class="bullets">
          <li><strong>Thinking-Procedure & Tool-Trace Auditor (<code>agent-output-auditor</code>):</strong> Built a platform-agnostic Agent Skill &amp; CLI (<code>audit_agent_run.py</code>) auditing LangGraph, Dify, MCP, CrewAI, and OpenAI/Gemini/Anthropic traces; flags <code>RETRY_LOOP</code>, <code>DUPLICATE_TOOL_ARGS</code>, <code>STEP_BLOAT</code>, and <code>FLAWED_PREMISE</code>, tracking versioned deltas in <code>audit_ledger.jsonl</code> (verified 3-paper synthesis drop from <strong style="white-space: nowrap;">9 → 5 steps</strong>).</li>
          <li><strong>Stage-Level Latency Profiler (<code>profiling-arena-latency</code>):</strong> Authored <code>profile_arena.py</code> to instrument wall-clock latency across agent setup, tool turns, hybrid retrieval, claim splitting, verification batches, and healing rewrites with hard regression targets (<code>&lt;0.05s</code> warm cache &amp; claim split), pinpointing BM25 rebuilds for a <strong>-39%</strong> latency gain.</li>
          <li><strong>Automated E2E Arena QA (<code>live-arena-qa</code>):</strong> Built <code>qa_arena_smoke.py</code> combining static JSON/JS syntax gates, targeted pytest suites, live verifier schema checks (zero <code>HTTP 422</code>), and headless Playwright verification of <code>POST /api/arena/stream</code>, 5-stage SSE steppers, claim audit drawers, and zero console/HTTP errors.</li>
          <li><strong>Automated Evaluation & Self-Healing PR Pipeline (<code>self-healing-loop</code>):</strong> Engineered an operational skill running continuous golden, adversarial, synthetic, and chaos probes, automated failure triage and bad-chunk quarantine, cumulative regression export (<code>auto_cases.json</code>), and scope-gated (<code>&le;50</code> lines) isolated git-worktree Draft PR generation.</li>
        </ul>
      </div>

      <!-- Project 3: AI Job Search & Resume Agent -->
      <div class="item avoid-break" style="margin-top: 8px;">
        <div class="item-header">
          <span class="item-title">AI Job Search & Resume Agent</span>
          <div class="item-tags">
            <span class="tag-item">LangChain</span>
            <span class="tag-item"><span class="tag-sep">•</span>MCP</span>
            <span class="tag-item"><span class="tag-sep">•</span>Qdrant</span>
            <span class="tag-item"><span class="tag-sep">•</span>Hybrid Search</span>
            <span class="tag-item"><span class="tag-sep">•</span>JSearch API</span>
          </div>
        </div>
        <ul class="bullets">
          <li>Designed a <strong>multi-agent LLM pipeline</strong> automating job discovery, query rewriting, semantic candidate ranking, resume gap analysis, and personalised outreach drafting using dense + sparse BM25 <strong>hybrid retrieval with cross-encoder reranking</strong> in <strong>Qdrant</strong>.</li>
        </ul>
      </div>
    </section>

    <!-- EDUCATION -->
    <section class="section avoid-break" style="margin-top: 8px;">
      <div class="section-header">
        <div class="bar"></div>
        <span>Education</span>
      </div>
      <div class="item">
        <div class="item-header">
          <div>
            <span class="item-title">Monash University Malaysia</span>
            <span class="item-subtitle"> | Bachelor of Computer Science in Data Science</span>
          </div>
          <span class="item-date">FEB 2023 – DEC 2025</span>
        </div>
        <div style="font-size: 8.9pt; color: #881337; font-weight: 600; margin-top: 1px; margin-bottom: 2px;">
          CGPA: 3.36 / 4.00
        </div>
        <ul class="bullets">
          <li><strong>Deep Learning & Neural Architectures:</strong> Implemented Multi-Head Self-Attention modules, Position-wise Feed-Forward networks, and Transformer Encoders from scratch in PyTorch; architected Prefix Prompt-Tuning pipelines for BERT adaptation and evaluated RNN/LSTM/GRU sequential models across multi-class benchmarks.</li>
          <li><strong>Computer Science & Data Science Foundations:</strong> Mastered advanced Algorithms & Data Structures, Big Data Management, Data Visualization, Relational & Distributed Databases, Cybersecurity principles, and Object-Oriented Software Engineering.</li>
        </ul>
      </div>
    </section>

    <!-- LEADERSHIP & HONORS -->
    <section class="section avoid-break" style="margin-top: 8px;">
      <div class="section-header">
        <div class="bar"></div>
        <span>Leadership & Honors</span>
      </div>
      <ul class="bullets">
        <li><strong>President of Diabolo Society:</strong> Foon Yew High School (Jan 2019 – Dec 2021): Directed society operations, organized performances, led weekly training programs, and coordinated major cultural events.</li>
        <li><strong>Monash Coding League 2024:</strong> Competitive algorithmic programming challenge.</li>
        <li><strong>ExxonMobil DataWorks Challenge 2024:</strong> Data analytics and predictive modeling competition.</li>
        <li><strong>Leadership Champ by YCA:</strong> Youth leadership accreditation.</li>
      </ul>
    </section>

  </div>

</body>
</html>"""

    with open(html_file, "w", encoding="utf-8") as f:
        f.write(html_content)

    # Safe handling if PDF is currently opened in an IDE or browser viewer
    old_pdf = pdf_file + ".old"
    if os.path.exists(old_pdf):
        try:
            os.remove(old_pdf)
        except Exception:
            pass
    if os.path.exists(pdf_file):
        try:
            with open(pdf_file, "ab"):
                pass
        except PermissionError:
            os.rename(pdf_file, old_pdf)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f"file:///{html_file.replace(chr(92), '/')}")
        page.wait_for_timeout(1000)

        # Generate exact 2-page A4 PDF
        page.pdf(
            path=pdf_file,
            format="A4",
            margin={"top": "9mm", "bottom": "9mm", "left": "13mm", "right": "13mm"},
            print_background=True
        )

        browser.close()

    # PyMuPDF verification
    doc = fitz.open(pdf_file)
    page_count = len(doc)
    print("---------------------------------------------")
    print(f"VERIFICATION: Actual PDF Page Count = {page_count}")
    for idx, pg in enumerate(doc):
        text = pg.get_text()
        print(f"  Page {idx + 1} character count: {len(text)} | rect: {pg.rect}")
    print("---------------------------------------------")

    # Render exact PDF page previews
    if page_count >= 1:
        doc[0].get_pixmap(dpi=150).save(p1_img)
    if page_count >= 2:
        doc[1].get_pixmap(dpi=150).save(p2_img)
    
    assert page_count == 2, f"Expected exactly 2 pages, but got {page_count} pages!"
    print("SUCCESS: PDF is verified to be EXACTLY 2 pages!")

    # Also sync copy to main resume PDF, frontend, artifact, and nifty-tesla
    main_doc_pdf = os.path.join(docs_dir, "Mah_Qing_Tong_Resume.pdf")
    frontend_pdf = r"c:\Users\User\Documents\antigravity\personal-deepagent\frontend\Mah_Qing_Tong_Resume.pdf"
    artifact_pdf = r"C:\Users\User\.gemini\antigravity\brain\b087c6a0-4b1f-4c82-b517-476d1b84e494\Mah_Qing_Tong_Resume_2Page.pdf"
    nifty_pdf = r"C:\Users\User\Documents\antigravity\nifty-tesla\Mah_Qing_Tong_Resume.pdf"
    
    for target in [main_doc_pdf, frontend_pdf, artifact_pdf, nifty_pdf]:
        try:
            if os.path.exists(target):
                try:
                    with open(target, "ab"):
                        pass
                except PermissionError:
                    os.rename(target, target + ".old")
            import shutil
            shutil.copy2(pdf_file, target)
            print(f"Copied to: {target}")
        except Exception as e:
            print(f"Warning: could not copy to {target}: {e}")

if __name__ == "__main__":
    generate_2page_resume()

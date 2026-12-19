import os
import shutil
import fitz  # PyMuPDF
from playwright.sync_api import sync_playwright


def generate_santan_resume():
    docs_dir = r"c:\Users\User\Documents\antigravity\personal-deepagent\docs"
    html_file = os.path.join(docs_dir, "Mah_Qing_Tong_Resume_Santan.html")
    pdf_file = os.path.join(docs_dir, "Mah_Qing_Tong_Resume_Santan.pdf")

    artifact_dir = r"C:\Users\User\.gemini\antigravity\brain\a2800887-114d-4d5b-a80b-c5277d439dbf"
    p1_img = os.path.join(artifact_dir, "pdf_santan_p1.png")
    p2_img = os.path.join(artifact_dir, "pdf_santan_p2.png")
    artifact_pdf = os.path.join(artifact_dir, "Mah_Qing_Tong_Resume_Santan.pdf")

    html_content = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>Mah Qing Tong - AI & Data Automation Analyst Resume</title>
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');

    @page {
      size: A4;
      margin: 8.5mm 12mm 8.5mm 12mm;
    }

    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }

    body {
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      color: #0f172a;
      background: #ffffff;
      font-size: 12pt;
      line-height: 1.38;
      -webkit-font-smoothing: antialiased;
    }

    .resume-page {
      width: 100%;
      box-sizing: border-box;
    }

    .page-break-before {
      page-break-before: always;
      padding-top: 4px;
    }

    .avoid-break {
      page-break-inside: avoid;
    }

    /* Header */
    .header {
      border-bottom: 2px solid #881337;
      padding-bottom: 10px;
      margin-bottom: 14px;
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
    }

    .header-left {
      flex-shrink: 0;
    }

    .name-title h1 {
      font-size: 23.5pt;
      font-weight: 700;
      color: #0f172a;
      letter-spacing: -0.02em;
      line-height: 1.1;
    }

    .name-title .title {
      font-size: 10.6pt;
      font-weight: 600;
      color: #881337;
      text-transform: uppercase;
      letter-spacing: 0.045em;
      margin-top: 4px;
    }

    .contact-info {
      text-align: right;
      font-size: 9.05pt;
      color: #475569;
      line-height: 1.52;
      margin-left: 16px;
    }

    .contact-info > div {
      white-space: nowrap;
    }

    .contact-info a {
      color: #881337;
      text-decoration: none;
      font-weight: 500;
    }

    .contact-info a:hover {
      text-decoration: underline;
    }

    .contact-info .dot {
      color: #94a3b8;
      margin: 0 4px;
    }

    /* Section Headers */
    .section {
      margin-bottom: 12px;
    }

    .section-header {
      display: flex;
      align-items: center;
      gap: 6px;
      margin-bottom: 5.5px;
      padding-bottom: 2.5px;
      border-bottom: 1px solid #e2e8f0;
    }

    .section-header .bar {
      width: 3.5px;
      height: 13px;
      background-color: #881337;
      border-radius: 2px;
    }

    .section-header span {
      font-size: 10.5pt;
      font-weight: 700;
      color: #881337;
      text-transform: uppercase;
      letter-spacing: 0.05em;
    }

    .section-subtitle {
      font-size: 8.9pt;
      color: #64748b;
      margin-top: -2px;
      margin-bottom: 6px;
      font-style: italic;
    }

    /* Text & Summary */
    .summary-text {
      color: #334155;
      text-align: justify;
      font-size: 11.5pt;
      line-height: 1.38;
    }

    /* Items */
    .item {
      margin-bottom: 9px;
    }

    .item:last-child {
      margin-bottom: 0;
    }

    .item-header {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      margin-bottom: 3.5px;
    }

    .item-title {
      font-size: 10.3pt;
      font-weight: 700;
      color: #0f172a;
    }

    .item-subtitle {
      font-size: 9.75pt;
      font-weight: 600;
      color: #334155;
    }

    .item-date {
      font-size: 8.9pt;
      font-weight: 600;
      color: #64748b;
      white-space: nowrap;
      margin-left: auto;
      text-align: right;
    }

    .item-tags {
      font-size: 8.4pt;
      font-family: 'JetBrains Mono', monospace;
      color: #881337;
      font-weight: 500;
      text-align: right;
      margin-left: auto;
      line-height: 1.4;
    }

    .tag-item {
      display: inline-block;
      white-space: nowrap;
    }

    .tag-sep {
      color: #881337;
      margin: 0 3px;
    }

    /* Bullets */
    .bullets {
      list-style-type: none;
      padding-left: 0;
      margin-top: 2px;
    }

    .bullets li {
      position: relative;
      padding-left: 13px;
      margin-bottom: 4.5px;
      color: #334155;
      font-size: 11.5pt;
      line-height: 1.38;
      text-align: justify;
    }

    .bullets li:last-child {
      margin-bottom: 0;
    }

    .bullets li::before {
      content: "•";
      position: absolute;
      left: 1px;
      color: #881337;
      font-size: 10.5pt;
      line-height: 1.1;
    }

    .bullets strong {
      color: #0f172a;
      font-weight: 600;
    }

    /* Skills Grid */
    .skills-grid {
      display: flex;
      flex-direction: column;
      gap: 7px;
    }

    .skill-row {
      display: flex;
      font-size: 11.2pt;
      line-height: 1.38;
    }

    .skill-label {
      width: 215px;
      font-weight: 600;
      color: #0f172a;
      flex-shrink: 0;
    }

    .skill-list {
      color: #334155;
      flex-grow: 1;
    }

    /* Balance Page 2 vertical fill cleanly without affecting Page 1 */
    #page-2 .section {
      margin-bottom: 14px;
    }

    #page-2 .item {
      margin-bottom: 10px;
    }

    #page-2 .bullets li {
      margin-bottom: 7px;
      line-height: 1.52;
    }
  </style>
</head>
<body>

  <!-- ============================================================ -->
  <!-- PAGE 1: HEADER, SUMMARY, SKILLS, EXPERIENCE                  -->
  <!-- ============================================================ -->
  <div class="resume-page" id="page-1">

    <header class="header">
      <div class="header-left">
        <div class="name-title">
          <h1>MAH QING TONG</h1>
          <div class="title">AI & DATA AUTOMATION ANALYST | LLM ENGINEER</div>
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

    <!-- PROFESSIONAL SUMMARY -->
    <section class="section">
      <div class="section-header">
        <div class="bar"></div>
        <span>Professional Summary</span>
      </div>
      <p class="summary-text">
        <strong>Builder-minded AI & Data Automation Analyst and LLM Engineer</strong> (BCompSc Data Science, <strong>Monash University Malaysia</strong>) with hands-on experience architecting automated workflows and AI solutions using <strong>Google Antigravity (<code>GEMINI.md</code>, <code>SKILL.md</code>) and Gemini-powered agent pipelines</strong> alongside <strong>Python, SQL, and automated BI reporting</strong>. Proven track record eliminating manual reporting and QA overhead by over 70%, validating large-scale <strong>retail datasets at NIQ (NielsenIQ)</strong>, and serving as Person-in-Charge (PIC) partnering with commercial, operational, and tech teams from scoping to production delivery.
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
          <span class="skill-label">AI & Automation Frameworks:</span>
          <span class="skill-list">Google Antigravity (GEMINI.md, AGENTS.md, Ready-to-Use SKILL.md), Gemini Workflows, Dify (Agent Workflows & Knowledge Bases), LangGraph, LangChain, Model Context Protocol (MCP), Playwright Automation</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Data Analytics, SQL & BI:</span>
          <span class="skill-list">SQL, Python (Pandas, NumPy), DuckDB, PostgreSQL, Automated Excel & Scorecard Reporting, Data Visualization, Data Validation & Anomaly Detection, ETL Preprocessing</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Agentic RAG & Verification:</span>
          <span class="skill-list">Self-Healing RAG, Deterministic Tool Execution, Hybrid Search (BM25 + Vector), Qdrant, ChromaDB, Non-Generative Verification Models (Laya ModernBERT / Jev), Decision Rerankers</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Programming & Backend:</span>
          <span class="skill-list">Python, SQL, FastAPI, REST APIs, TypeScript, JavaScript, Next.js, Server-Sent Events (SSE)</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Machine Learning & DevOps:</span>
          <span class="skill-list">PyTorch, Hugging Face Transformers, BERT Prefix Prompt-Tuning, Docker, Linux, Git, Pytest, GitHub Actions, CI/CD</span>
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
          <li><strong>Antigravity & Ready-to-Use <code>SKILL.md</code> Automation Harness:</strong> Engineered a reusable Antigravity agent harness (<code>jira-dify-debugger</code>, <code>dify-qa-evaluator</code>, <code>jira-ticket-logger</code>) automating the end-to-end operational lifecycle from ticket intake and trace diagnostics to automated Excel scorecard reporting, Playwright verification, and gated deployment, cutting manual QA and reporting time by over 70%.</li>
          <li><strong>Deterministic Data & Analytics Workflows:</strong> Built the i-FIKR knowledge and analytics agent over 870+ structured records, integrating AI retrieval with custom Python and Pandas pipelines for accurate multi-criteria filtering, aggregation, and tally operations.</li>
          <li><strong>Automated Data Preprocessing Pipelines:</strong> Designed automated ETL pipelines converting unstructured PDF documents into hierarchical Markdown and validated catalog schemas, improving downstream retrieval recall by 28% in measured evaluations.</li>
          <li><strong>Self-Service Operational Workflows & HITL:</strong> Implemented a two-stage catalog-grounded retrieval workflow and an interactive property booking agent supporting real-time availability checks, appointment scheduling, and Human-in-the-Loop (HITL) handoffs.</li>
          <li><strong>Cross-Functional Delivery (PIC):</strong> Partnered directly with commercial, operational, and engineering stakeholders to translate business bottlenecks into scalable AI workflows from initial scoping to production rollout.</li>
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
          <li><strong>Large-Scale Retail Dataset Validation:</strong> Processed and validated high-volume retail datasets containing thousands of SKU and transaction records per batch, ensuring data integrity for commercial analytics and BI reporting.</li>
          <li><strong>Rule-Based Anomaly Detection:</strong> Applied logic-driven validation checks to detect catalog inconsistencies, pricing discrepancies, and data anomalies across retail pipelines.</li>
          <li><strong>Cross-Regional Collaboration:</strong> Partnered with Malaysia and Vietnam operational teams to investigate data discrepancies and standardize validation practices.</li>
        </ul>
      </div>
    </section>

  </div>

  <!-- ============================================================ -->
  <!-- PAGE 2: TECHNICAL PROJECTS, EDUCATION, LEADERSHIP & HONORS   -->
  <!-- ============================================================ -->
  <div class="resume-page page-break-before" id="page-2">

    <!-- TECHNICAL PROJECTS -->
    <section class="section">
      <div class="section-header">
        <div class="bar"></div>
        <span>Technical Projects</span>
      </div>
      <div class="section-subtitle">AI automation • Antigravity & Gemini workflows • Data pipelines • Full-stack engineering</div>

      <!-- Project 1: Personal DeepAgent -->
      <div class="item avoid-break">
        <div class="item-header">
          <span class="item-title">Personal DeepAgent: Self-Healing AI & Automation System</span>
          <div class="item-tags">
            <span class="tag-item">Antigravity Skills</span>
            <span class="tag-item"><span class="tag-sep">•</span>LangGraph</span>
            <span class="tag-item"><span class="tag-sep">•</span>DuckDB</span>
            <span class="tag-item"><span class="tag-sep">•</span>ModernBERT</span>
            <span class="tag-item"><span class="tag-sep">•</span>FastAPI</span>
            <span class="tag-item"><span class="tag-sep">•</span>SSE</span>
          </div>
        </div>
        <ul class="bullets">
          <li>Architected a <strong>Self-Healing Agentic RAG System</strong> in LangGraph with a real-time closed-loop verification engine that intercepts draft outputs in-flight, checks atomic claims against source evidence in under 40ms, and triggers automated rewrites to eliminate hallucinations.</li>
          <li>Integrated a hybrid <strong>Non-Generative Verification Engine</strong> (open-weight <strong>Laya ModernBERT</strong> local inference & <strong>Jev Cloud API</strong> fallback) for boolean confidence and multi-class classifications at <strong>$0 output token fees</strong>.</li>
          <li>Engineered a <strong>Modular Skill-Driven Agent Harness</strong> using <code>SKILL.md</code> discovery, structured task planning (<code>todo_write</code>), scratchpad offloading, and an interactive <strong>AST Code Dissector</strong> for execution walkthroughs.</li>
          <li>Implemented two-stage <strong>hybrid retrieval</strong> (ChromaDB + BM25) with a 3-way decision reranker, automated 2-layer evaluation &amp; benchmark comparison reporting, and an asynchronous <strong>FastAPI + SSE</strong> web interface, backed by a 79-test suite.</li>
        </ul>
      </div>

      <!-- Project 2: AI Job Search & Resume Agent -->
      <div class="item avoid-break" style="margin-top: 6px;">
        <div class="item-header">
          <span class="item-title">AI Job Search & Workflow Automation Agent</span>
          <div class="item-tags">
            <span class="tag-item">LangChain</span>
            <span class="tag-item"><span class="tag-sep">•</span>MCP</span>
            <span class="tag-item"><span class="tag-sep">•</span>Qdrant</span>
            <span class="tag-item"><span class="tag-sep">•</span>Hybrid Search</span>
            <span class="tag-item"><span class="tag-sep">•</span>REST APIs</span>
          </div>
        </div>
        <ul class="bullets">
          <li>Designed a <strong>multi-agent automation workflow</strong> eliminating manual job screening through automated discovery, semantic candidate ranking, resume gap analysis, and personalised outreach drafting.</li>
          <li>Implemented dense and sparse BM25 <strong>hybrid retrieval with cross-encoder reranking</strong> in <strong>Qdrant</strong> for high-precision multi-criteria matching.</li>
          <li>Built an end-to-end <strong>orchestration pipeline</strong> managing query rewriting, API ingestion, scoring, and structured output generation.</li>
        </ul>
      </div>

      <!-- Project 3: Smart Expense Tracker by OCR & AI Analytics -->
      <div class="item avoid-break" style="margin-top: 6px;">
        <div class="item-header">
          <span class="item-title">Smart Expense Tracker by OCR & AI Analytics</span>
          <div class="item-tags">
            <span class="tag-item">Kotlin</span>
            <span class="tag-item"><span class="tag-sep">•</span>Firebase</span>
            <span class="tag-item"><span class="tag-sep">•</span>Taggun OCR</span>
            <span class="tag-item"><span class="tag-sep">•</span>Real-Time Database</span>
            <span class="tag-item"><span class="tag-sep">•</span>Analytics</span>
          </div>
        </div>
        <ul class="bullets">
          <li>Developed an end-to-end mobile application using Kotlin and Firebase, enabling real-time database synchronization and secure user authentication.</li>
          <li>Integrated Taggun OCR and AI-driven categorization to automate receipt text extraction and generate real-time spending analytics and insights.</li>
          <li>Eliminated manual expense logging by structuring extracted merchant, date, and line-item totals into automated category breakdowns.</li>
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
          <li><strong>Data Science, SQL & Visualization:</strong> Completed coursework in Big Data Management, Data Visualization, Relational & Distributed Databases (SQL), Algorithms & Data Structures, and Object-Oriented Software Engineering.</li>
          <li><strong>Deep Learning & Neural Architectures:</strong> Implemented Multi-Head Self-Attention modules, Position-wise Feed-Forward networks, and Transformer Encoders from scratch in PyTorch; architected Prefix Prompt-Tuning pipelines for BERT adaptation.</li>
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
        <li><strong>ExxonMobil DataWorks Challenge 2024:</strong> Data analytics and predictive modeling competition.</li>
        <li><strong>Monash Coding League 2024:</strong> Competitive algorithmic programming challenge.</li>
        <li><strong>President of Diabolo Society:</strong> Foon Yew High School (Jan 2019 – Dec 2021): Directed society operations, organized performances, led weekly training programs, and coordinated major cultural events.</li>
        <li><strong>Leadership Champ by YCA:</strong> Youth leadership accreditation.</li>
      </ul>
    </section>

    <!-- ADDITIONAL INFORMATION -->
    <section class="section avoid-break" style="margin-top: 10px;">
      <div class="section-header">
        <div class="bar"></div>
        <span>Additional Information</span>
      </div>
      <div class="skills-grid">
        <div class="skill-row">
          <span class="skill-label">Languages:</span>
          <span class="skill-list">English (Fluent), Mandarin (Native), Bahasa Melayu (Conversational)</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Domain &amp; Strengths:</span>
          <span class="skill-list">Retail &amp; Commercial Analytics, Automated BI &amp; Excel Reporting, Antigravity &amp; Gemini Workflow Engineering, End-to-End Ownership (PIC)</span>
        </div>
      </div>
    </section>

  </div>

</body>
</html>"""

    with open(html_file, "w", encoding="utf-8") as f:
        f.write(html_content)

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

        page.pdf(
            path=pdf_file,
            format="A4",
            margin={"top": "8.5mm", "bottom": "8.5mm", "left": "12mm", "right": "12mm"},
            print_background=True,
        )
        browser.close()

    doc = fitz.open(pdf_file)
    page_count = len(doc)
    print("---------------------------------------------")
    print(f"VERIFICATION: Actual PDF Page Count = {page_count}")
    for idx, pg in enumerate(doc):
        text = pg.get_text()
        print(f"  Page {idx + 1} character count: {len(text)} | rect: {pg.rect}")
        out_img = p1_img if idx == 0 else p2_img
        if idx < 2:
            pg.get_pixmap(dpi=150).save(out_img)
    print("---------------------------------------------")
    assert page_count == 2, f"Expected exactly 2 pages, but got {page_count} pages!"
    print("SUCCESS: Santan-tailored PDF is verified to be EXACTLY 2 pages!")

    try:
        shutil.copy2(pdf_file, artifact_pdf)
        print(f"Copied to: {artifact_pdf}")
    except Exception as e:
        print(f"Warning: could not copy to {artifact_pdf}: {e}")


if __name__ == "__main__":
    generate_santan_resume()

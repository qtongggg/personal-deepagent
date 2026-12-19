import os
import fitz  # PyMuPDF
from playwright.sync_api import sync_playwright

def generate_2page_resume():
    # Absolute paths
    docs_dir = r"c:\Users\User\Documents\antigravity\personal-deepagent\docs"
    html_file = os.path.join(docs_dir, "Mah_Qing_Tong_Resume_2Page.html")
    pdf_file = os.path.join(docs_dir, "Mah_Qing_Tong_Resume_2Page.pdf")
    
    p1_img = r"C:\Users\User\.gemini\antigravity\brain\a2800887-114d-4d5b-a80b-c5277d439dbf\resume_2page_preview_p1.png"
    p2_img = r"C:\Users\User\.gemini\antigravity\brain\a2800887-114d-4d5b-a80b-c5277d439dbf\resume_2page_preview_p2.png"

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>Mah Qing Tong — Resume</title>
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');

    @page {{
      size: A4;
      margin: 10.5mm 14mm 10.5mm 14mm;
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
      font-size: 9.15pt;
      line-height: 1.42;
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
      margin-bottom: 9px;
    }}

    .section-header {{
      display: flex;
      align-items: center;
      gap: 6px;
      margin-bottom: 5px;
      padding-bottom: 2px;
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
      font-size: 9.05pt;
      line-height: 1.42;
    }}

    .item {{
      margin-bottom: 7px;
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
      margin-top: 2px;
    }}

    .bullets li {{
      position: relative;
      padding-left: 12px;
      margin-bottom: 4.5px;
      color: #334155;
      font-size: 8.95pt;
      line-height: 1.44;
      text-align: justify;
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
      gap: 6.5px;
    }}

    .skill-row {{
      display: flex;
      font-size: 8.85pt;
      line-height: 1.45;
    }}

    .skill-label {{
      width: 195px;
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
        <strong>Solutions-driven LLM Engineer at Zetrix AI</strong> (BCompSc Data Science, <strong>Monash University Malaysia</strong>) owning the <strong>end-to-end AI engineering lifecycle</strong> from initial scoping and architecture to production delivery. Specializes in <strong>Self-Healing Agentic RAG</strong> (real-time claim verification, hybrid dense/sparse retrieval, decision reranking) and <strong>Google Antigravity / ready-to-use Agent Skills (<code>GEMINI.md</code>, <code>SKILL.md</code>, MCP)</strong> that automate the full delivery pipeline across JIRA ticket intake, trace debugging, automated QA gating, and production deployment, frequently serving as Person-in-Charge (PIC) bridging business requirements with reliable full-stack execution.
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
          <span class="skill-label">LLM & Agentic Systems:</span>
          <span class="skill-list">Google Antigravity (GEMINI.md, AGENTS.md, Ready-to-Use SKILL.md), LangGraph, LangChain, Dify (Agent Workflows & Knowledge Bases), Model Context Protocol (MCP), Agentic DevOps (JIRA, Dify, Playwright), Multi-Agent Orchestration, Human-in-the-Loop (HITL)</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">RAG & Information Retrieval:</span>
          <span class="skill-list">Self-Healing RAG, Real-Time Reflection Loops, Non-Generative Verification Models (Laya ModernBERT / Jev), Hybrid Search, Dense & Sparse Retrieval (BM25), Qdrant, ChromaDB, Decision Rerankers, Multi-Hop Retrieval, Hierarchical Ingestion</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Programming & Backend:</span>
          <span class="skill-list">Python, FastAPI, TypeScript, JavaScript, SQL, REST APIs, Next.js, Server-Sent Events (SSE)</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Machine Learning:</span>
          <span class="skill-list">PyTorch, Hugging Face Transformers, BERT Prefix Prompt-Tuning, CNNs, Embeddings, Self-Attention from scratch</span>
        </div>
        <div class="skill-row">
          <span class="skill-label">Databases & DevOps:</span>
          <span class="skill-list">PostgreSQL, DuckDB, MongoDB, Git, Docker, Linux, Pytest, GitHub Actions, CI/CD</span>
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

    <!-- TECHNICAL PROJECTS -->
    <section class="section">
      <div class="section-header">
        <div class="bar"></div>
        <span>Technical Projects</span>
      </div>
      <div class="section-subtitle">AI application development • RAG • Agentic systems • Backend engineering</div>

      <!-- Project 1: Personal DeepAgent -->
      <div class="item avoid-break">
        <div class="item-header">
          <span class="item-title">Personal DeepAgent: Self-Healing AI Agent System</span>
          <div class="item-tags">
            <span class="tag-item">LangGraph</span>
            <span class="tag-item"><span class="tag-sep">•</span>Self-Healing RAG</span>
            <span class="tag-item"><span class="tag-sep">•</span>ModernBERT Verifier</span>
            <span class="tag-item"><span class="tag-sep">•</span>Decision Reranker</span>
            <span class="tag-item"><span class="tag-sep">•</span>AST Dissector</span>
            <span class="tag-item"><span class="tag-sep">•</span>FastAPI</span>
            <span class="tag-item"><span class="tag-sep">•</span>SSE</span>
          </div>
        </div>
        <ul class="bullets">
          <li>Architected a <strong>Self-Healing Agentic RAG System</strong> in LangGraph featuring a <strong>real-time closed-loop reflection engine</strong>; intercepts draft answers in-flight, verifies atomic claims against retrieved evidence using sub-40ms encoder-based verification models, and triggers dynamic reflection rewrites to eliminate hallucinations.</li>
          <li>Integrated a hybrid <strong>Non-Generative Verification Engine</strong> (open-weight <strong>Laya ModernBERT</strong> local inference & <strong>Jev Cloud API</strong> fallback) executing non-generative boolean confidence and multi-class classifications, achieving sub-40ms verification with <strong>$0 output token fees</strong>.</li>
          <li>Engineered an <strong>Antigravity-style Modular Skill-Driven Agent Harness</strong> with just-in-time <code>SKILL.md</code> discovery, active planning (<code>todo_write</code>), virtual scratchpad offloading, and an interactive <strong>AST Code Dissector</strong> for runtime state tracing and execution walkthroughs.</li>
          <li>Implemented two-stage <strong>hybrid retrieval</strong> (ChromaDB + BM25) with a calibrated 3-way decision reranker, automated 2-layer evaluation (Layer 1 chunk integrity + Layer 2 faithfulness), and an asynchronous <strong>FastAPI + SSE</strong> web UI, backed by a 79-test suite.</li>
        </ul>
      </div>

      <!-- Project 2: AI Job Search & Resume Agent -->
      <div class="item avoid-break" style="margin-top: 6px;">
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
          <li>Designed a <strong>multi-agent LLM application</strong> automating job discovery, semantic candidate ranking, resume analysis, and personalised email drafting.</li>
          <li>Implemented dense and sparse BM25 <strong>hybrid retrieval with cross-encoder reranking</strong> in <strong>Qdrant</strong> for high-precision resume-to-job matching.</li>
          <li>Developed an <strong>orchestration workflow</strong> managing query rewriting, information retrieval, ranking, and final response generation.</li>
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
            <span class="tag-item"><span class="tag-sep">•</span>Mobile Architecture</span>
          </div>
        </div>
        <ul class="bullets">
          <li>Developed an end-to-end mobile application using Kotlin and Firebase, enabling real-time database synchronization and secure user authentication.</li>
          <li>Integrated Taggun OCR and AI-driven categorization to automate receipt text extraction and generate real-time financial insights for users.</li>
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
            margin={"top": "10.5mm", "bottom": "10.5mm", "left": "14mm", "right": "14mm"},
            print_background=True
        )

        # Capture element screenshots of Page 1 & Page 2
        page.locator("#page-1").screenshot(path=p1_img)
        page.locator("#page-2").screenshot(path=p2_img)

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
    
    assert page_count == 2, f"Expected exactly 2 pages, but got {page_count} pages!"
    print("SUCCESS: PDF is verified to be EXACTLY 2 pages!")

    # Also sync copy to artifact and nifty-tesla
    artifact_pdf = r"C:\Users\User\.gemini\antigravity\brain\a2800887-114d-4d5b-a80b-c5277d439dbf\Mah_Qing_Tong_Resume_2Page.pdf"
    nifty_pdf = r"C:\Users\User\Documents\antigravity\nifty-tesla\Mah_Qing_Tong_Resume.pdf"
    
    for target in [artifact_pdf, nifty_pdf]:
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

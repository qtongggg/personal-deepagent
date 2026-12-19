FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000 \
    CHROMA_PERSIST_DIR=/app/.chroma \
    AGENT_TRACE_LOG_PATH=/app/logs/agent_runs.jsonl

WORKDIR /app

# Install minimal system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python package dependencies
COPY pyproject.toml README.md ./
COPY src ./src
COPY scripts ./scripts
COPY AGENT.md ./AGENT.md
RUN pip install --upgrade pip && pip install .

# Copy required runtime catalog & preset assets
RUN mkdir -p /app/data /app/.chroma /app/logs
COPY data/catalog.csv /app/data/catalog.csv
COPY data/benchmark_results.json /app/data/benchmark_results.json

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=3)"

CMD ["sh", "-c", "uvicorn src.api:app --host 0.0.0.0 --port ${PORT:-8000}"]

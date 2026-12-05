# Agent Swarm Marketplace: API (code/src/swarm/app.py) on 0.0.0.0:$APP_PORT.
#   docker build -t swarm .
#   docker run --rm -p 8080:8080 --env-file .env swarm          # .env.example values work too (no LLM)
#   docker run --rm --network=none swarm python -m pytest -q    # tests, offline
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/code/src \
    APP_PORT=8080

# tini reaps the agent subprocesses and forwards signals (PLAN §11.3)
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app

WORKDIR /app
COPY code/requirements.txt code/requirements.txt
RUN pip install --no-cache-dir -r code/requirements.txt

# Code, data, eval (tests only), recorded LLM answers (var/llm_cache). .dockerignore keeps .env and .git out.
COPY --chown=app:app . .
COPY frontend/dist ./frontend/dist
RUN mkdir -p var && chown app:app var

USER app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('APP_PORT', '8080'), timeout=2)"

ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "swarm.app"]

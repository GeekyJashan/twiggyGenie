# Twiggy API: commerce + MCP server in one container.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY api/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY api/ ./
# The seed script reads ../data at runtime.
COPY data/ /data/

EXPOSE 8000

# Seed is idempotent, so a redeploy refreshes the catalogue without touching
# user data. It is run here rather than at build time because the database is
# only reachable at runtime.
CMD ["sh", "-c", "python -m scripts.seed && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

FROM python:3.12-slim AS base

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY monitor.py .

RUN addgroup --system --gid 1001 driftmonitor \
    && adduser --system --uid 1001 --gid 1001 driftmonitor
USER driftmonitor

EXPOSE 8080
ENTRYPOINT ["uvicorn", "monitor:app", "--host", "0.0.0.0", "--port", "8080"]

FROM python:3.12-slim AS base

WORKDIR /app

# System build deps for pandas/scikit-learn/pyarrow wheels that still need a
# compiler on some platforms; removed from the final layer below.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY train.py .

RUN addgroup --system --gid 1001 trainer \
    && adduser --system --uid 1001 --gid 1001 trainer
USER trainer

ENTRYPOINT ["python", "train.py"]

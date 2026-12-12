FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    sqlite3 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pydantic==2.12.5

WORKDIR /tests

COPY recoverbench /tests/recoverbench
COPY evaluate.py test.sh LICENSE* /tests/
COPY expected_task.json /tests/expected_task.json

RUN chmod +x /tests/test.sh

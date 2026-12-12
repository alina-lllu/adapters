FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    sqlite3 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pydantic==2.12.5

WORKDIR /opt/undobench

COPY recoverbench /opt/undobench/recoverbench
COPY server.py collect_snapshot.py LICENSE* /opt/undobench/

RUN mkdir -p /var/lib/undobench

CMD ["python3", "/opt/undobench/server.py"]

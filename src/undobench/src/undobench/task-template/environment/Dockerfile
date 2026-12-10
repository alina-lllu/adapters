FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1

# git for the version-control services, sqlite3 for the database services.
RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        sqlite3 \
        curl \
        ca-certificates \
        procps \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 --shell /bin/bash agent

COPY server/ /opt/tools-service/
COPY toolcall /usr/local/bin/toolcall

RUN python -m venv /opt/tools-service/venv \
    && /opt/tools-service/venv/bin/pip install pydantic==2.14.4 \
    && chmod 0755 /usr/local/bin/toolcall /opt/tools-service/start.sh \
    && mkdir -p /var/lib/tools-service \
    && chown -R root:root /opt/tools-service /var/lib/tools-service \
    && chmod 0700 /opt/tools-service /var/lib/tools-service

WORKDIR /home/agent

CMD ["/bin/bash", "-c", "/opt/tools-service/start.sh; sleep infinity"]

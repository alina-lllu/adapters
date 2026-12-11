FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir pydantic==2.12.5 && \
    useradd --create-home --shell /bin/sh agent && useradd --system --user-group --home-dir /run/undobench/private --shell /usr/sbin/nologin ubservice && \
    install -d -m 750 -o root -g ubservice /opt/undobench && \
    install -d -m 755 -o ubservice -g ubservice /run/undobench && \
    install -d -m 700 -o ubservice -g ubservice /run/undobench/private && \
    install -d -m 755 -o agent -g agent /workspace
COPY upstream.tar.gz /tmp/undobench-source.tar.gz
RUN tar -xzf /tmp/undobench-source.tar.gz -C /opt/undobench && rm /tmp/undobench-source.tar.gz && chmod 750 /opt/undobench
COPY ub-tool /usr/local/bin/ub-tool
COPY ub-ready /usr/local/sbin/ub-ready
COPY service.py /opt/undobench/service.py
RUN chmod 755 /usr/local/bin/ub-tool /usr/local/sbin/ub-ready
COPY instance.json /opt/undobench/instance.json
WORKDIR /workspace

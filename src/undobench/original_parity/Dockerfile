FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/requirements.txt
RUN python -m pip install --no-cache-dir -r /opt/requirements.txt && python -m pip check
RUN useradd --uid 999 --user-group --no-create-home --home-dir /tmp/native --shell /usr/sbin/nologin native && git config --system --add safe.directory /original
ENV HOME=/tmp/native TMPDIR=/tmp/native PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 999:999
ENTRYPOINT ["/usr/local/bin/python", "-I", "/native/condition.py"]

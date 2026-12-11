FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
COPY requirements-worker.txt /opt/native/requirements-worker.txt
RUN python -m pip install --no-cache-dir -r /opt/native/requirements-worker.txt && python -m pip check
RUN useradd --system --user-group --home-dir /tmp/native --shell /usr/sbin/nologin native && test "$(id -u native)" = 999 && install -d -m 700 -o native -g native /tmp/native
RUN git config --system --add safe.directory /original
ENV HOME=/tmp/native TMPDIR=/tmp/native PYTHONPATH=/driver:/original
USER native
RUN python -c "import sys,sqlite3; assert sys.version_info[:3] == (3,12,16) and sqlite3.sqlite_version == '3.40.1'"
ENTRYPOINT ["python","-m","undobench_pairing.linux_condition"]

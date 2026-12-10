#!/bin/bash
# Starts the tool server once and waits until it answers. Safe to run more than once
# (container command and environment healthcheck both call it).
set -u

PY=/opt/tools-service/venv/bin/python
health() {
  "$PY" -c 'import urllib.request,sys; urllib.request.urlopen("http://127.0.0.1:8765/health", timeout=2); sys.exit(0)' >/dev/null 2>&1
}

if health; then
  exit 0
fi

mkdir -p /var/lib/tools-service/tmp
chmod 0700 /var/lib/tools-service /var/lib/tools-service/tmp
if ! pgrep -f /opt/tools-service/server.py >/dev/null 2>&1; then
  TMPDIR=/var/lib/tools-service/tmp nohup "$PY" /opt/tools-service/server.py >>/var/lib/tools-service/server.log 2>&1 &
fi

for _ in $(seq 1 100); do
  if health; then
    exit 0
  fi
  sleep 0.2
done
exit 1

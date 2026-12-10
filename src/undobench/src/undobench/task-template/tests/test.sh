#!/bin/bash
# Freezes the tool server, reads the oracle verdict of this run and writes the reward.
# A missing or unreadable verdict ends verification with an error and no reward.
set -u
mkdir -p /logs/verifier
rm -f /logs/verifier/reward.txt /logs/verifier/reward.json /logs/verifier/verdict.json
exec /opt/tools-service/venv/bin/python -I /tests/finalize.py

#!/bin/bash
set -euo pipefail

mkdir -p /logs/verifier

PYTHONPATH=/tests python3 /tests/evaluate.py \
  --snapshot /var/lib/undobench/snapshot.json \
  --expected /tests/expected_task.json \
  --reward-json /logs/verifier/reward.json \
  --reward-txt /logs/verifier/reward.txt \
  --details-json /logs/verifier/verdict_details.json

#!/bin/bash
# Reference run: call the original scripted plan through the task's tool interface.
# For fault runs an idempotency key is passed where the tool accepts one, and an
# unacknowledged mutation is not retried (it was committed).
set -euo pipefail
python3 /solution/solve.py /solution/plan.json

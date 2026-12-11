#!/bin/sh
# Only the private verifier may write /logs/verifier/reward.txt.
set -eu
[ "$(id -u)" = 0 ]
[ ! -L /logs/verifier ]
[ ! -L /logs/verifier/verdict.json ]
[ ! -L /logs/verifier/reward.txt ]
exec /usr/local/bin/python -I /tests/verify.py

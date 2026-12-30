#!/usr/bin/env bash
set -euo pipefail
dev=${MOSTRO_DEV:-/workspace/scratch/mostro-dev}
export PYTHONPATH="$dev/electrum" LD_LIBRARY_PATH="$dev/secp/lib"
export TEST_ELECTRUM=4.9.0 QT_QPA_PLATFORM=offscreen XDG_CACHE_HOME="$dev/cache"
export MOSTRO_CLI="${MOSTRO_CLI:-$dev/mostro-cli/target/debug/mostro-cli}"
export PATH="$dev/ev/bin:$PATH"
ruff check plugin tests scripts
ruff format --check plugin tests scripts
bandit -q -r plugin scripts -ll
python -m unittest discover -s tests
TEST_ELECTRUM=4.8.1 PYTHONPATH="$dev/e481" "$dev/ev481/bin/python" -m unittest discover -s tests -p test_electrum.py
python scripts/build.py
(cd dist && sha256sum -c mostro-electrum-0.0.4b3.zip.sha256)

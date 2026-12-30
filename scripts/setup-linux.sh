#!/usr/bin/env bash
# Run from checkout root. All development dependencies stay outside the tree.
set -euo pipefail
root=$PWD
dev=${MOSTRO_DEV:-/workspace/scratch/mostro-dev}
mkdir -p "$dev"
cd "$dev"
mkdir -p "$dev/test-home"
export RUSTUP_HOME="${RUSTUP_HOME:-$HOME/.rustup}"
export CARGO_HOME="$dev/cargo" PIP_CACHE_DIR="$dev/pip-cache"
checkout() {
  if [[ ! -d $1 ]]; then
    git clone --depth 1 --branch "$3" "https://github.com/$2.git" "$1"
  fi
  test "$(git -C "$1" rev-parse HEAD)" = "$4"
  if [[ $1 != mostro-cli ]]; then
    test -z "$(git -C "$1" status --porcelain --untracked-files=no)"
  fi
}
checkout electrum spesmilo/electrum 4.9.0 397b390ddacdd891c4f7a284ee15598bde53299e
checkout e481 spesmilo/electrum 4.8.1 1bfee7d1956ccb31778c76955683b789d1585d0c
checkout mostro-cli MostroP2P/mostro-cli v0.17.1 0665895f0a9806756252bd34a0572416f7c13e61
patch="$root/patches/mostro-cli-0.17.1-chat-stdin.patch"
(
  cd mostro-cli
  # Compare every source file with an independently patched temporary index.
  index_dir=$(mktemp -d)
  trap 'rm -f "$index_dir/index"; rmdir "$index_dir"' EXIT
  export GIT_INDEX_FILE="$index_dir/index"
  git read-tree HEAD
  if git diff --quiet && [[ ! -e src/cli/node_info.rs ]]; then
    git apply --check "$patch"
    git apply "$patch"
  fi
  git apply --cached "$patch"
  git diff --exit-code --quiet
  test -z "$(git ls-files --others --exclude-standard)"
)
if [[ ! -x ev/bin/python ]]; then python3 -m venv ev; fi
ELECTRUM_ECC_DONT_COMPILE=1 ev/bin/python -m pip install -q -r "$root/tests/requirements.txt"
ev/bin/python -m pip check
if [[ ! -x ev481/bin/python ]]; then python3 -m venv ev481; fi
# Override vulnerable upstream dnspython only in the test environment.
(
  req=$(mktemp)
  trap 'rm -f "$req"' EXIT
  grep -v '^dnspython[<>=]' e481/contrib/requirements/requirements.txt > "$req"
  ELECTRUM_ECC_DONT_COMPILE=1 ev481/bin/python -m pip install -q -r "$req" -r "$root/tests/requirements-481.txt"
)
ev481/bin/python -m pip check
if [[ ! -f electrum_ecc-0.0.8.tar.gz ]]; then
  ev/bin/python -m pip download -q --no-deps --no-binary electrum-ecc electrum-ecc==0.0.8
fi
echo '94869a77de28ee79b7f7e974af5c20b392b949905880a8b26504e28202644106  electrum_ecc-0.0.8.tar.gz' | sha256sum -c -
tar xf electrum_ecc-0.0.8.tar.gz
ev/bin/cmake -S electrum_ecc-0.0.8/libsecp256k1 -B secp -DSECP256K1_ENABLE_MODULE_RECOVERY=ON
ev/bin/cmake --build secp --target secp256k1 -j3
(cd mostro-cli && CARGO_PROFILE_DEV_DEBUG=0 cargo +stable build --locked -j4 && HOME="$dev/test-home" CARGO_PROFILE_DEV_DEBUG=0 cargo +stable test --locked -j4)

# Build the embedded Linux backend for packaging and tests.
(cd mostro-cli && cargo +stable build --release --locked -j4)

embedded="$root/plugin/mostro/bin/linux-x86_64"
mkdir -p "$embedded"
install -m 700 "$dev/mostro-cli/target/release/mostro-cli" "$embedded/mostro-cli"
strip --strip-unneeded "$embedded/mostro-cli"
(cd "$embedded" && sha256sum mostro-cli > mostro-cli.sha256)

mostro-cli/target/debug/mostro-cli --version

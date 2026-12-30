#!/usr/bin/env bash
# Optional Debian x86_64 build step after setup-linux.sh. No system install.
set -euo pipefail
root=$PWD
dev=${MOSTRO_DEV:-/workspace/scratch/mostro-dev}
export CARGO_HOME="$dev/cargo"
test "$(uname -m)" = x86_64
work=$(mktemp -d "$dev/link.XXXXXXXX")
cd "$work"
# SHA-256 from the signed Debian bookworm main amd64 index.
while read -r hash file; do
    curl -fsSLo "$file" "https://deb.debian.org/debian/pool/main/g/glibc/$file"
    echo "$hash  $file" | sha256sum -c -
    dpkg-deb -x "$file" root
done <<'PACKAGES'
ba4f88f73dbc3ae9055f3c20f4523bfdbaf1ad13ff95e258924f77d20b4fbedf libc6_2.36-9+deb12u14_amd64.deb
0218fc2befcd784c1b0c6292c0a137ce89fad054efaa579ad083bee0f2c01aae libc6-dev_2.36-9+deb12u14_amd64.deb
PACKAGES
# Use the matching loader inside the extracted tree at link time only.
sed "s|/lib64/|/lib/x86_64-linux-gnu/|g;s| /| $work/root/|g" \
    root/usr/lib/x86_64-linux-gnu/libc.so > libc.so
cd "$dev/mostro-cli"
cargo +stable rustc --release --locked --bin mostro-cli -- -L "native=$work"
install -m 700 target/release/mostro-cli "$work/mostro-cli"
cd "$work"
strip --strip-unneeded mostro-cli
maximum=$(readelf -V mostro-cli | grep -oE 'GLIBC_[0-9.]+' | sort -Vu | tail -1)
echo "Highest required symbol version $maximum"
test "$(printf '%s\n' "$maximum" GLIBC_2.34 | sort -V | tail -1)" = GLIBC_2.34
test "$(./mostro-cli --version)" = "mostro-cli 0.17.1"
sha256sum mostro-cli > mostro-cli.sha256
install -m 700 mostro-cli "$root/plugin/mostro/bin/linux-x86_64/"
install -m 600 mostro-cli.sha256 "$root/plugin/mostro/bin/linux-x86_64/"

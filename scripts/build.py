"""Build only reviewed plugin files, with stable timestamps and permissions."""

import hashlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "__init__.py",
    "backend.py",
    "guidance.py",
    "inputs.py",
    "cancellation_recovery.py",
    "guidance_i18n.py",
    "live.py",
    "client.py",
    "desk.py",
    "config.py",
    "lightning.py",
    "manifest.json",
    "message_selection.py",
    "model.py",
    "protocol.py",
    "payment_methods.json",
    "fiat_currencies.json",
    "bin/linux-x86_64/mostro-cli",
    "bin/linux-x86_64/mostro-cli.sha256",
    "qt.py",
    "recovery.py",
    "trades.py",
    "vault.py",
)


def build(out=ROOT / "dist"):
    modules = {p.name for p in (ROOT / "plugin" / "mostro").glob("*.py")}
    missing = modules - set(FILES)
    if missing:
        raise RuntimeError(f"Missing plugin modules: {sorted(missing)}")
    out.mkdir(exist_ok=True)
    path = out / "mostro-electrum-0.0.4b3.zip"
    with ZipFile(path, "w") as archive:
        for name in FILES:
            info = ZipInfo("mostro/" + name)
            info.create_system = 3
            info.compress_type = ZIP_DEFLATED
            info.external_attr = (
                0o100700 if name.endswith("/mostro-cli") else 0o100644
            ) << 16
            archive.writestr(info, (ROOT / "plugin" / info.filename).read_bytes())
        archive.writestr(ZipInfo("mostro/LICENSE"), (ROOT / "LICENSE").read_bytes())
    if path.stat().st_size > 10_000_000:
        raise RuntimeError("Plugin exceeds Electrum 4.9 size limit")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.with_suffix(".zip.sha256").write_text(f"{digest}  {path.name}\n")
    return path


if __name__ == "__main__":
    print(build())

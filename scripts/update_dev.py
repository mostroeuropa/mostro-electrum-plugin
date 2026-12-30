"""Offline update of the two Testnet4 development profiles."""

import fcntl
import hashlib
import io
import json
import os
import re
import tempfile
from pathlib import Path
from zipfile import ZipFile

from scripts.build import FILES, ROOT


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate(root, package):
    if package.stat().st_size > 10_000_000:
        raise ValueError("Package exceeds Electrum size limit")
    data = package.read_bytes()
    if package.with_suffix(".zip.sha256").read_text().split() != [
        digest(data),
        package.name,
    ]:
        raise ValueError("Invalid package checksum")
    with ZipFile(io.BytesIO(data)) as archive:
        expected = {"mostro/" + name for name in (*FILES, "LICENSE")}
        if sorted(archive.namelist()) != sorted(expected):
            raise ValueError("Unexpected or duplicate entry")
        if sum(item.file_size for item in archive.infolist()) > 64 * 1024 * 1024:
            raise ValueError("Unexpected expanded package size")
        binary = "mostro/bin/linux-x86_64/mostro-cli"
        for name in expected:
            if name.startswith(binary):
                continue
            source = (
                root / "LICENSE" if name == "mostro/LICENSE" else root / "plugin" / name
            )
            if archive.read(name) != source.read_bytes():
                raise ValueError("Package differs from checkout")
        if archive.read(binary + ".sha256").split() != [
            digest(archive.read(binary)).encode(),
            b"mostro-cli",
        ]:
            raise ValueError("Invalid embedded backend checksum")
    return data


def replace(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stage:
        tmp = Path(stage.name)
        try:
            stage.write(data)
            stage.flush()
            os.fsync(stage.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    if path.read_bytes() != data:
        raise OSError("Installation verification failed")


def update(root, home):
    manifest = json.loads((root / "plugin/mostro/manifest.json").read_bytes())
    version = manifest["version"]
    if manifest["name"] != "mostro" or version != "0.0.4b3":
        raise ValueError("Invalid manifest")
    name = f"mostro-electrum-{version}.zip"
    data = validate(root, root / "dist" / name)
    backups = home / "mostro-plugin-backups"
    backups.mkdir(mode=0o700, exist_ok=True)
    if backups.is_symlink():
        raise ValueError("Unsafe backup directory")
    backup = Path(tempfile.mkdtemp(dir=backups))
    print("Backup", backup)
    plans = []
    for profile in ("buyer", "seller"):
        folder = home / (".electrum-mostro-" + profile) / "testnet4/plugins"
        if not folder.is_dir() or folder.resolve() != folder:
            raise ValueError("Unsafe or missing plugin directory")
        dest = backup / profile
        dest.mkdir()
        old = {}
        for path in folder.glob("mostro-electrum-*.zip"):
            if path.is_symlink() or not path.is_file():
                raise ValueError("Unsafe installed package")
            old[path] = dest / path.name
            replace(old[path], path.read_bytes())
        plans.append((folder / name, old))
    touched = []
    try:
        for target, old in plans:
            touched.append((target, old))
            replace(target, data)
            for path in old:
                if path != target:
                    path.unlink()
        for target, _ in plans:
            if (
                list(target.parent.glob("mostro-electrum-*.zip")) != [target]
                or target.read_bytes() != data
            ):
                raise OSError("Unexpected installed package")
    except BaseException:
        failures = []
        for target, old in reversed(touched):
            try:
                if target not in old:
                    target.unlink(missing_ok=True)
                for path, saved in old.items():
                    replace(path, saved.read_bytes())
            except OSError:
                failures.append(target)
        if failures:
            raise OSError(f"Rollback incomplete. Restore from {backup}") from None
        raise
    print("Buyer and Seller verified", digest(data))
    print("Open Electrum and authorize the plugin normally.")


def is_electrum(argv):
    if not argv:
        return False

    def launcher(path):
        return bool(
            re.fullmatch(
                r"(?:run_)?electrum(?:-daemon|(?:-[0-9][\w.-]*)?\.appimage)?",
                Path(path).name.lower(),
            )
        )

    name = Path(argv[0]).name.lower()
    if launcher(argv[0]) or (name == "apprun" and "/.mount_electr" in argv[0].lower()):
        return True
    if not re.fullmatch(r"python(?:[23](?:\.\d+)?)?", name):
        return False
    args = argv[1:]
    while args:
        token, *args = args
        if token == "-m":
            return bool(args and args[0] in ("electrum", "electrum.__main__"))
        if token in ("-c", "-"):
            return False
        if token in ("-X", "-W"):
            args = args[1:]
        elif not token.startswith("-"):
            return launcher(token) or token.endswith("/electrum/__main__.py")
    return False


if __name__ == "__main__":
    with Path(__file__).open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for process in Path("/proc").glob("[0-9]*"):
            try:
                if process.stat().st_uid == os.getuid() and is_electrum(
                    os.fsdecode((process / "cmdline").read_bytes())
                    .rstrip("\0")
                    .split("\0")
                ):
                    raise SystemExit("Close Electrum first")
            except (FileNotFoundError, ProcessLookupError):
                continue
        update(ROOT, Path.home().resolve())

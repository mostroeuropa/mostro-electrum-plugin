import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import update_dev
from scripts.build import ROOT, build


class Install(unittest.TestCase):
    def test_detection(self):
        for command in (
            "electrum daemon",
            "/bin/electrum-daemon",
            "/tmp/Electrum-4.9.0-x86_64.AppImage",
            "python3.11 -I -m electrum",
            "python /opt/run_electrum",
            "/tmp/.mount_Electr123/AppRun",
        ):
            self.assertTrue(update_dev.is_electrum(command.split()), command)
        for command in (
            "NotepadNext /Desktop/electrum",
            "python editor.py electrum",
            "python -c electrum",
            "electrum-notes",
            "less electrum",
        ):
            self.assertFalse(update_dev.is_electrum(command.split()), command)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for folder in ("plugin", "LICENSE"):
            (self.home / folder).symlink_to(ROOT / folder)
        self.package = build(self.home / "dist")
        self.installed = []
        for profile in ("buyer", "seller"):
            folder = self.home / f".electrum-mostro-{profile}/testnet4/plugins"
            folder.mkdir(parents=True)
            target = folder / self.package.name
            target.write_bytes(profile.encode())
            self.installed.append(target)

    def test_same_version(self):
        update_dev.update(self.home, self.home)
        for path in self.installed:
            self.assertEqual(path.read_bytes(), self.package.read_bytes())
        self.assertEqual(
            sorted(
                p.read_bytes()
                for p in (self.home / "mostro-plugin-backups").rglob("*.zip")
            ),
            [b"buyer", b"seller"],
        )

    def test_rollback_after_second_replace(self):
        original = update_dev.replace

        def fail(path, data):
            original(path, data)
            if path == self.installed[1] and data.startswith(b"PK"):
                raise OSError("injected post-install failure")

        with patch.object(update_dev, "replace", fail), self.assertRaises(OSError):
            update_dev.update(self.home, self.home)
        self.assertEqual(
            [p.read_bytes() for p in self.installed], [b"buyer", b"seller"]
        )

    def test_tampering(self):
        self.package.write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            update_dev.update(self.home, self.home)
        self.assertEqual(
            [p.read_bytes() for p in self.installed], [b"buyer", b"seller"]
        )

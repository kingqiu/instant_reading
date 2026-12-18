"""Run configuration under a disposable macOS-style home directory."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]


class Configuration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        support = self.home / 'Library/Application Support'
        self.registry = support / 'obsidian/obsidian.json'
        self.registry.parent.mkdir(parents=True)
        self.settings = support / '轻阅/本机设置.json'
        self.vault = self.home / '示例 笔记库'
        (self.vault / '.obsidian').mkdir(parents=True)
        (self.vault / 'Work/会议纪要').mkdir(parents=True)
        self.entries = {'offline': {'path': str(self.home / 'offline')},
                        'demo': {'path': str(self.vault)}}
        self.save_registry()

    def save_registry(self):
        self.registry.write_text(json.dumps({'vaults': self.entries}), encoding='utf-8')

    def run_py(self, *args, stdin='', success=True):
        result = subprocess.run(
            [sys.executable, '-B', '-E', '-s', *args], cwd=REPO,
            env={**os.environ, 'HOME': str(self.home)},
            capture_output=True, text=True, input=stdin, timeout=8
        )
        self.assertEqual(result.returncode == 0, success, result.stderr[:240])
        return result

    def test_explicit_vault_selection_and_private_settings(self):
        self.run_py('configure.py', stdin='2\n')
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.settings.read_text()), {'vault_id': 'demo'})
        self.run_py('-c', 'import server, storage; assert server.production().name == "示例 笔记库"; '
                          'assert storage._MINUTES_DIR is None')
        self.assertEqual(list(self.vault.rglob('*.json')), [])

    def test_unconfigured_and_cancelled_selection(self):
        self.run_py('configure.py', stdin='\n')
        self.assertFalse(self.settings.exists())
        self.run_py('-c', 'import server; server.production()', success=False)

    def test_offline_or_invalid_selection_preserves_old_choice(self):
        self.run_py('configure.py', stdin='2\n')
        old = self.settings.read_bytes()
        for value in ('1', '0', '-1', '3', 'abc'):
            self.run_py('configure.py', stdin=value+'\n', success=False)
            self.assertEqual(self.settings.read_bytes(), old)

    def test_missing_registration_never_selects_a_different_vault(self):
        self.run_py('configure.py', stdin='2\n')
        self.entries['new'] = self.entries.pop('demo')
        self.save_registry()
        self.run_py('-c', 'import server; server.production()', success=False)

    def test_optional_minutes_scope(self):
        self.run_py('configure.py', '--minutes-dir', 'Work/会议纪要', stdin='2\n')
        self.run_py('-c', 'import storage; assert str(storage._MINUTES_DIR) == "Work/会议纪要"')
        old = self.settings.read_bytes()
        (self.vault / 'alias').symlink_to(self.vault / 'Work')
        for value in ('/tmp', '..', 'Work/..', '.obsidian', 'alias', 'unknown', 'Work//会议纪要'):
            self.run_py('configure.py', '--minutes-dir', value, stdin='2\n', success=False)
            self.assertEqual(self.settings.read_bytes(), old)

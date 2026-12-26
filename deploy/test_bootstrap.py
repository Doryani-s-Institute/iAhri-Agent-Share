"""Launch stock Windows PowerShell against an empty, offline distribution."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == 'nt', 'Windows bootstrap')
class BootstrapTest(unittest.TestCase):
    def test_empty_cache(self):
        shell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ('file', 'direct', 'custom'):
                with self.subTest(mode=mode):
                    directory = Path(tmp)/('公开版 ' + mode)
                    (directory/'deploy').mkdir(parents=True)
                    shutil.copyfile(ROOT/'install.ps1', directory/'install.ps1')
                    shutil.copyfile(ROOT/'deploy/pins.json', directory/'deploy/pins.json')
                    args = ['-File', './install.ps1', '-PrepareOnly', '-Offline']
                    cache = directory/'.local/cache'
                    if mode == 'direct':
                        args = ['-Command', '& ./install.ps1 -PrepareOnly -Offline']
                    if mode == 'custom':
                        cache = directory/'explicit cache'
                        args.extend(['-Cache', str(cache)])
                    result = subprocess.run([shell, '-NoProfile', '-NonInteractive', *args],
                                            cwd=directory, capture_output=True, timeout=30)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b'Python not present in cache', result.stderr)
                    self.assertTrue(cache.is_dir())
                    self.assertFalse(list(cache.iterdir()))


if __name__ == '__main__':
    unittest.main()

import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED

from prepare_template_apk import prepare, CONFIG


class TemplateTest(unittest.TestCase):
    def test_only_config_is_changed(self):
        with tempfile.TemporaryDirectory() as temp:
            full, template = Path(temp) / "full.apk", Path(temp) / "template.apk"
            with ZipFile(full, "w") as z:
                z.writestr(CONFIG, json.dumps({"backend_url": "https://example.test",
                    "key_passphrase": "synthetic-passphrase", "app_name": "viranet",
                    "server_group": "auto"}))
                z.writestr("classes.dex", b"code")
                z.writestr("lib/arm64-v8a/libexample.so", b"native", ZIP_STORED)
            prepare(full, template)
            with ZipFile(template) as t, ZipFile(full) as f:
                self.assertEqual(t.namelist(), f.namelist())
                self.assertEqual(json.loads(t.read(CONFIG)),
                                 {"backend_url": "", "app_name": "viranet", "server_group": "auto"})
                for path in set(f.namelist()) - {CONFIG}:
                    self.assertEqual(t.read(path), f.read(path))
                    self.assertEqual(t.getinfo(path).compress_type, f.getinfo(path).compress_type)

    def test_rejects_unexpected_config_without_output(self):
        with tempfile.TemporaryDirectory() as temp:
            full, template = Path(temp) / "full.apk", Path(temp) / "template.apk"
            with ZipFile(full, "w") as z:
                z.writestr(CONFIG, '{"backend_url":"x","key_passphrase":"y","unexpected":"z"}')
            with self.assertRaises(ValueError):
                prepare(full, template)
            self.assertFalse(template.exists())


if __name__ == "__main__":
    unittest.main()

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "poe-knowledge"))
import catalog


class Check(unittest.TestCase):
    def test_catalog(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.sqlite3"
            record = dict.fromkeys(catalog.FIELDS, "demo")
            record.update(game="poe1", source="https://example.invalid/", name_zh="测试", name_tw="測試", name_en="Sample")
            self.assertEqual(catalog.find(db, "poe1", "demo", ""), [])
            catalog.add(db, record)
            catalog.add(db, dict(record, desc_en="revision"))
            for term in ["测试", "測試", "sample"]:
                rows = catalog.find(db, "poe1", "demo", term)
                self.assertEqual([r["desc_en"] for r in rows], ["revision", "demo"])
                self.assertFalse(catalog.find(db, "poe2", "demo", term))
                self.assertFalse(catalog.find(db, "poe1", "other", term))
            for bad in [dict(record, source="https://example.invalid/?private"), dict(record, name_en="")]:
                self.assertRaises(ValueError, catalog.add, db, bad)


if __name__ == "__main__":
    unittest.main()

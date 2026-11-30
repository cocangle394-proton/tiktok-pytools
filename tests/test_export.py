"""Test export XLSX/JSON/TXT — cùng bảng với CSV, theo format export của extension
(2 sheet "Analytics" + "Provenance", metadata, formulaSafe).
Chạy: python3 -m unittest discover -s tests -v
"""
import argparse
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiktok_tools.cli import cmd_export
from tiktok_tools.store import Store, formula_safe

HAS_OPENPYXL = importlib.util.find_spec("openpyxl") is not None


def _video(vid, caption, views):
    return {"videoId": vid, "caption": caption,
            "author": {"id": "a1", "username": "shop_x"},
            "createdAt": 1764000000, "createdAtIso": "2025-11-24T10:00:00Z",
            "stats": {"views": views, "likes": 100, "comments": 5,
                      "shares": 2, "saves": 3},
            "shop": True, "ad": False}


class TestFormulaSafe(unittest.TestCase):
    def test_prefixes_formula_start(self):
        self.assertEqual(formula_safe("=1+1"), "'=1+1")
        self.assertEqual(formula_safe("  @user"), "'  @user")
        self.assertEqual(formula_safe("+849"), "'+849")
        self.assertEqual(formula_safe("-5"), "'-5")

    def test_leaves_normal_text_and_numbers(self):
        self.assertEqual(formula_safe("kem chống nắng"), "kem chống nắng")
        self.assertEqual(formula_safe(""), "")
        self.assertEqual(formula_safe("  "), "  ")
        self.assertEqual(formula_safe(123), 123)
        self.assertIsNone(formula_safe(None))


@unittest.skipUnless(HAS_OPENPYXL, "openpyxl chưa cài")
class TestExportXlsx(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.store.upsert_video(_video("1", "kem chống nắng", 1000))
        self.store.upsert_video(_video("2", "=cmd nguy hiểm", 2000))
        self.store.upsert_video(_video("3", "trà thảo mộc", 500))
        self.store.upsert_product({"id": "p1", "name": "Serum C",
                                   "priceMin": 99000, "priceMax": None,
                                   "commissionRate": 0.12, "sold": 1500})
        self.store.upsert_channel("a1", "shop_x", "Shop X", 120000)

    def tearDown(self):
        self.store.close()

    def _load(self, path):
        from openpyxl import load_workbook
        return load_workbook(path)

    def test_xlsx_videos_sheets_and_values(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "videos.xlsx")
            self.assertEqual(self.store.export_xlsx("videos", path), path)
            wb = self._load(path)
            self.assertEqual(wb.sheetnames, ["Analytics", "Provenance"])
            ws = wb["Analytics"]
            headers = [c.value for c in ws[1]]
            self.assertEqual(headers, ["videoId", "caption", "author_username",
                                       "createdAtIso", "views", "likes",
                                       "comments", "shares", "saves",
                                       "shop", "ad"])
            self.assertEqual(ws.max_row, 4)  # header + 3 video
            rows = [[c.value for c in row] for row in ws.iter_rows(min_row=2)]
            by_id = {r[0]: r for r in rows}
            self.assertEqual(by_id["1"][4], 1000)  # views giữ dạng số
            self.assertIsInstance(by_id["1"][4], int)
            self.assertEqual(by_id["2"][1], "'=cmd nguy hiểm")  # formula_safe
            prov = {r[0].value: r[1].value
                    for r in wb["Provenance"].iter_rows(min_row=2)}
            self.assertEqual(prov["kind"], "videos")
            self.assertEqual(prov["rows"], 3)
            self.assertEqual(prov["platform"], "tiktok")
            self.assertTrue(str(prov["exportedAt"]).endswith("Z"))
            wb.close()

    def test_xlsx_none_becomes_empty_cell(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "products.xlsx")
            self.store.export_xlsx("products", path)
            ws = self._load(path)["Analytics"]
            headers = [c.value for c in ws[1]]
            self.assertEqual(headers, ["product_id", "name", "price_min",
                                       "price_max", "commission_rate", "sold"])
            row = [c.value for c in next(ws.iter_rows(min_row=2))]
            self.assertEqual(row[0], "p1")
            self.assertEqual(row[2], 99000)
            self.assertIsNone(row[3])  # price_max None -> ô trống

    def test_xlsx_channels(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "channels.xlsx")
            self.store.export_xlsx("channels", path)
            ws = self._load(path)["Analytics"]
            self.assertEqual([c.value for c in ws[1]],
                             ["author_id", "username", "name", "followers"])
            self.assertEqual(ws.max_row, 2)
            row = [c.value for c in next(ws.iter_rows(min_row=2))]
            self.assertEqual(row[1], "shop_x")
            self.assertEqual(row[3], 120000)

    def test_xlsx_invalid_kind(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                self.store.export_xlsx("nope", os.path.join(d, "x.xlsx"))

    def test_xlsx_missing_openpyxl(self):
        with mock.patch.dict(sys.modules, {"openpyxl": None}):
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(RuntimeError) as cm:
                    self.store.export_xlsx(
                        "videos", os.path.join(d, "videos.xlsx"))
                self.assertIn("pip install openpyxl", str(cm.exception))


class TestExportJsonTxt(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.store.upsert_video(_video("1", "kem chống nắng", 1000))
        self.store.upsert_video(_video("2", "=cmd nguy hiểm", 2000))

    def tearDown(self):
        self.store.close()

    def test_export_json_shape(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "videos.json")
            self.store.export_json("videos", path)
            with open(path, encoding="utf-8") as f:
                payload = json.load(f)
            self.assertEqual(payload["metadata"]["kind"], "videos")
            self.assertEqual(payload["metadata"]["rows"], 2)
            self.assertEqual(len(payload["records"]), 2)
            by_id = {r["videoId"]: r for r in payload["records"]}
            self.assertEqual(by_id["1"]["views"], 1000)
            self.assertEqual(set(payload["records"][0]),
                             {"videoId", "caption", "author_username",
                              "createdAtIso", "views", "likes", "comments",
                              "shares", "saves", "shop", "ad"})

    def test_export_txt_shape(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "videos.txt")
            self.store.export_txt("videos", path)
            with open(path, encoding="utf-8") as f:
                text = f.read()
            lines = text.split("\n")
            self.assertTrue(lines[0].startswith("platform: tiktok"))
            self.assertIn("kind: videos", lines)
            blank = lines.index("")
            self.assertEqual(lines[blank + 1].split("\t")[0], "videoId")
            self.assertIn("'=cmd nguy hiểm", text)  # formula_safe trong TSV

    def test_export_table_same_rows_all_formats(self):
        fields, data, meta = self.store.export_table("videos")
        self.assertEqual(len(data), 2)
        self.assertEqual(meta["rows"], 2)
        self.assertEqual(sorted(r["videoId"] for r in data), ["1", "2"])


class TestCmdExportFormat(unittest.TestCase):
    def _seed_db(self, d):
        db = os.path.join(d, "t.xlsx.db")
        store = Store(db)
        store.upsert_video(_video("1", "kem chống nắng", 1000))
        store.close()
        return db

    def _args(self, db, out, fmt):
        return argparse.Namespace(db=db, kind="videos", out=out, format=fmt)

    def test_cli_xlsx(self):
        with tempfile.TemporaryDirectory() as d:
            db = self._seed_db(d)
            out = os.path.join(d, "videos.xlsx")
            self.assertEqual(cmd_export(self._args(db, out, "xlsx")), 0)
            self.assertTrue(os.path.getsize(out) > 0)

    def test_cli_default_csv_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            db = self._seed_db(d)
            out = os.path.join(d, "videos.csv")
            self.assertEqual(cmd_export(self._args(db, out, "csv")), 0)
            with open(out, encoding="utf-8") as f:
                self.assertTrue(f.readline().startswith("videoId,"))

    def test_cli_json_txt(self):
        with tempfile.TemporaryDirectory() as d:
            db = self._seed_db(d)
            for fmt, name in (("json", "v.json"), ("txt", "v.txt")):
                out = os.path.join(d, name)
                self.assertEqual(cmd_export(self._args(db, out, fmt)), 0)
                self.assertTrue(os.path.getsize(out) > 0)


if __name__ == "__main__":
    unittest.main()

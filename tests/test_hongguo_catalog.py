"""Hongguo list pages and the browse dialog, without the network."""
import io
import json
import os
import unittest
import urllib.error

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.core import hongguo_catalog as catalog
from app.core.dramabox_catalog import CatalogError
from app.gui.dialogs.hongguo import HongguoDialog

CATEGORY = {"layout": None, "category_$": {
    "recommendList": [
        {"series_id": "7712756416481610777", "series_name": "再婚关系", "episode_cnt": 69,
         "series_intro": "a \n b", "tags": ["爱情", ""]},
        {"series_id": "7712756416481610777", "series_name": "again"},
        {"series_id": "../evil", "series_name": "bad id"},
        "junk",
    ],
    "pagination": {"total": 800, "pageNum": 2, "totalPages": 34},
}}
RANK = {"rank/page": {"content": {
    "rankList": [
        {"seriesId": "7717114600717569048", "title": "异域新序", "description": "x", "tags": ["漫剧"]},
        {"seriesId": "7717114600717569049", "title": "soon", "reservationOnly": True},
    ],
    "pagination": {"pageNum": 1, "totalPages": 5},
}}}


def page(loader):
    return f"<script>window._ROUTER_DATA = {json.dumps({'loaderData': loader})};</script>"


class HongguoCatalog(unittest.TestCase):
    def browse(self, loader, *args):
        self.urls = []

        def opener(request, timeout=None):
            self.urls.append(request.full_url)
            response = io.BytesIO(page(loader).encode("utf-8"))
            response.geturl = lambda: request.full_url
            return response

        return catalog.browse(*args, opener=opener)

    def test_category_page(self):
        result = self.browse(CATEGORY, "real", 2)
        self.assertEqual(self.urls, ["https://hongguoduanju.com/category/real-drama?page=2"])
        self.assertEqual((result["page"], result["pages"], result["total"]), (2, 34, 800))
        self.assertEqual(result["titles"], [{
            "id": "7712756416481610777", "name": "再婚关系", "summary": "a b", "tags": ["爱情"],
            "url": "https://hongguoduanju.com/detail?series_id=7712756416481610777",
            "episodes": 69,
        }])

    def test_ranking_page_skips_dramas_not_out_yet(self):
        result = self.browse(RANK, "hot")
        self.assertEqual(self.urls, ["https://hongguoduanju.com/rank/hot-drama"])
        self.assertEqual([title["name"] for title in result["titles"]], ["异域新序"])
        self.assertEqual(result["pages"], 5)

    def test_unreadable_and_unreachable_pages_explain_themselves(self):
        for body in ("", "<html>Access Denied</html>", page({}), "_ROUTER_DATA = {oops"):
            with self.assertRaisesRegex(CatalogError, "changed its site"):
                catalog.parse_page(body)

        def refused(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 444, "", None, None)

        with self.assertRaisesRegex(CatalogError, "HTTP 444"):
            catalog.browse("hot", opener=refused)


class HongguoDialogTests(unittest.TestCase):
    def test_filter_hides_rows_and_drops_them_from_the_selection(self):
        QApplication.instance() or QApplication([])
        dialog = HongguoDialog()
        self.addCleanup(dialog.deleteLater)
        dialog._load = lambda page=1: None  # no network
        dialog._browse("ai")
        self.assertTrue(dialog.mode_btns["ai"].isChecked())
        self.assertTrue(dialog.lang_combo.isHidden())
        titles = [{"url": name, "name": name, "tags": [], "episodes": 1, "summary": ""}
                  for name in ("red", "blue")]
        dialog._on_loaded(
            dialog._request, {"page": 1, "pages": 2, "total": 0, "titles": titles}, "")
        dialog.list.selectAll()
        self.assertEqual(dialog.add_btn.text(), "Add episodes (2)")
        dialog.search_edit.setText("BLU")
        self.assertEqual(dialog.selected_urls(), ["blue"])
        dialog._on_loaded(dialog._request, {"page": 2, "pages": 2, "total": 0, "titles": [
            {"url": "green", "name": "green", "tags": [], "episodes": 1, "summary": ""}]}, "")
        self.assertTrue(dialog.list.topLevelItem(2).isHidden())


if __name__ == "__main__":
    unittest.main()

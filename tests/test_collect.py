import unittest

from radar.core.http import Fetcher
from radar.core.store import Store
from radar.sources.base import CollectError
from radar.sources.hongguo import HongguoSource
from radar.sources.hongguo.source import board_tags
from tests.helpers import fixture, temp_config

RANK = fixture("hongguo_rank_ai_p2.html")
RANK_TEXT = fixture("hongguo_rank_ai_p2_text_categories.html")
DETAIL = fixture("hongguo_detail.html")
SEARCH = fixture("hongguo_search.html")


def make_opener(calls, fail_rank=False, gone=(), rank=RANK):
    def opener(url, headers, timeout):
        calls.append((url, headers["User-Agent"]))
        if "/rank/" in url:
            return (500, {}, b"") if fail_rank else (200, {}, rank.encode("utf-8"))
        if "/detail" in url and any(g in url for g in gone):
            return 404, {}, b""
        if "/detail" in url:
            return 200, {}, DETAIL.encode("utf-8")
        if "/search/" in url:
            return 200, {}, SEARCH.encode("utf-8")
        return 404, {}, b""
    return opener


def make_source(config, calls, **kw):
    store = Store(config.paths, "hongguo")
    fetcher = Fetcher("drama-radar-test", min_interval=0, backoff=(0,), opener=make_opener(calls, **kw), sleep=lambda s: None)
    return HongguoSource(config, store, log=lambda m: None, fetcher=fetcher), store


class TestCollect(unittest.TestCase):
    def setUp(self):
        self.config = temp_config({"sources": {"hongguo": {"min_items_per_board": 10, "watchlist": ["首辅娇娘"]}}})
        self.calls = []

    def test_first_collect_then_stale(self):
        source, store = make_source(self.config, self.calls)
        result = source.collect("2026-10-17")
        self.assertEqual(result.status, "new")
        snap = result.snapshot
        self.assertEqual(set(snap["boards"]), {"hot", "real", "ai", "comic"})
        self.assertEqual(len(snap["boards"]["hot"]["items"]), 20)
        self.assertEqual(snap["boards"]["hot"]["items"][0]["rank"], 21)
        # 观察列表里的剧不在榜上，也会被追踪
        self.assertIn("7686713195246930968", snap["items"])
        self.assertEqual(snap["watchlist"][0]["status"], "ok")
        item = snap["items"]["7693840102283299902"]
        self.assertTrue(item["heat_exact"])
        self.assertEqual(item["tags"], ["脑洞", "系统", "逆袭"])
        self.assertEqual(item["episodes"], 222)
        self.assertTrue(all(ua == "drama-radar-test" for _, ua in self.calls))  # 不冒充爬虫
        store.save(snap)
        catalog = store.load_catalog()
        self.assertEqual(catalog["7693840102283299902"]["first_seen"], "2026-10-17")

        again = source.collect("2026-10-17")
        self.assertEqual(again.status, "exists")
        stale = source.collect("2026-10-18")
        self.assertEqual(stale.status, "stale")
        forced = source.collect("2026-10-18", allow_stale=True)
        self.assertEqual(forced.status, "new")
        self.assertTrue(forced.snapshot["stale"])

    def test_removed_drama_is_not_an_error(self):
        watched = "7686713195246930968"  # 观察列表里、不在榜上的剧；详情页 404 = 已下架
        source, store = make_source(self.config, self.calls, gone=(watched,))
        result = source.collect("2026-10-17")
        self.assertEqual(result.snapshot["removed"], [watched])
        self.assertEqual(result.snapshot["errors"], [])
        self.assertNotIn(watched, result.snapshot["items"])
        store.save(result.snapshot)
        catalog = store.load_catalog()
        catalog[watched] = {"title": "首辅娇娘", "removed_on": "2026-10-17"}
        store.save_catalog(catalog)
        self.assertNotIn(watched, source._tracked_ids({}, [{"id": watched}], "2026-10-18", catalog))

    def test_board_tags(self):
        old = {"tags": ["脑洞", "系统", "逆袭"]}
        self.assertEqual(board_tags(old, ["都市", "系统"]), (["脑洞", "系统", "逆袭"], []))
        new = {"tags": ["灾难"], "tags_partial": True, "category_extra": ["苏默", "末世灾难"]}
        self.assertEqual(board_tags(new, ["灾难", "末世灾难", "大男主", "穿越"]), (["灾难", "末世灾难", "大男主"], ["苏默"]))
        self.assertEqual(board_tags(new, None), (["灾难"], []))
        self.assertEqual(board_tags({}, ["灾难"]), ([], []))

    def test_text_categories_page_still_gets_three_tags(self):
        source, store = make_source(self.config, self.calls, rank=RANK_TEXT)
        snap = source.collect("2026-12-07").snapshot
        store.save(snap)
        catalog = store.load_catalog()
        on_board = {x["id"] for b in snap["boards"].values() for x in b["items"]}
        for sid in on_board:
            self.assertTrue(1 <= len(snap["items"][sid]["tags"]) <= 3)
            self.assertTrue(catalog[sid]["tags"])

    def test_rank_failure_raises(self):
        source, _ = make_source(self.config, self.calls, fail_rank=True)
        with self.assertRaises(CollectError):
            source.collect("2026-10-17")


if __name__ == "__main__":
    unittest.main()

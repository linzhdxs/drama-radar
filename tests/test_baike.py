import json
import tempfile
import unittest
from pathlib import Path

from radar.core.http import Fetcher
from radar.sources.hongguo.baike import (
    BaikeClient,
    BaikeIndex,
    apply_to_catalog,
    backfill,
    norm,
    parse_drama_head,
    parse_feed,
    series_key,
    sitemap_period,
    synopsis_fallback,
    update_from_feed,
)


def page(name, novel=None, series=None, season=None, published="2026-12-01"):
    tv = {"@type": "TVSeries", "name": name, "datePublished": published}
    if novel:
        tv["basedOn"] = {"@type": "Book", "name": novel}
    if series:
        tv["isPartOf"] = {"@type": "TVSeries", "name": series}
    if season:
        tv["seasonNumber"] = season
    ld = json.dumps({"@context": "https://schema.org", "@graph": [{"@type": "WebSite"}, tv]}, ensure_ascii=False)
    return f'<html><head><script type="application/ld+json">{ld}</script></head><body>…</body></html>'


def feed_xml(entries):
    body = "".join(
        f"<entry><title>{t}</title><link href=\"https://duanjubaike.org/zh-Hans/drama/{i}\"/><updated>{u}</updated></entry>"
        for i, t, u in entries)
    return f"<feed>{body}</feed>"


class FakeSite:
    """按 URL 返回固定内容；没有的页面返回 404。"""

    def __init__(self, pages):
        self.pages = pages
        self.hits = []

    def __call__(self, url, headers, timeout):
        self.hits.append(url)
        if url in self.pages:
            return 200, {}, self.pages[url].encode("utf-8")
        return 404, {}, b""


def client_for(pages):
    site = FakeSite(pages)
    fetcher = Fetcher(user_agent="test", min_interval=0, opener=site, sleep=lambda s: None)
    return BaikeClient(fetcher=fetcher), site


BASE = "https://duanjubaike.org/zh-Hans/drama/"


class TestNames(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(norm("末世靠山王：玩的脏才站得稳"), norm("末世靠山王:玩的脏才站得稳"))
        self.assertEqual(norm(" Nova：新星 "), "nova新星")

    def test_series_key(self):
        base = norm("末世靠山王：玩的脏才站得稳")
        self.assertEqual(series_key("末世靠山王：玩的脏才站得稳第十季"), base)
        self.assertEqual(series_key("末世靠山王：玩的脏才站得稳（第3季）"), base)
        self.assertEqual(series_key("醒狮余烬：末世靠山王5"), norm("醒狮余烬：末世靠山王"))
        self.assertEqual(series_key("身世有诈3"), norm("身世有诈"))
        self.assertEqual(series_key("万妖图录传之云州异客"), norm("万妖图录传之云州异客"))

    def test_sitemap_period(self):
        self.assertEqual(sitemap_period("https://x/sitemap-dramas-zh-Hans-2026-09.xml.gz"), "2026-09")
        self.assertEqual(sitemap_period("https://x/sitemap-dramas-zh-Hans-2026-W49.xml.gz"), "2026-11")
        self.assertIsNone(sitemap_period("https://x/sitemap-pages-zh-Hans.xml.gz"))


class TestParse(unittest.TestCase):
    def test_drama_head(self):
        info = parse_drama_head(page("末世靠山王：玩的脏才站得稳第十季", "无人区走出的靠山王", "末世靠山王：玩的脏才站得稳", 10))
        self.assertEqual(info["novel"], "无人区走出的靠山王")
        self.assertEqual(info["series"], "末世靠山王：玩的脏才站得稳")
        self.assertEqual(info["season"], 10)
        self.assertIsNone(parse_drama_head(page("云舒归来"))["novel"])

    def test_feed(self):
        entries = parse_feed(feed_xml([(141145, "迟来的团圆宴", "2026-12-07T17:01:57+08:00"), (141144, "A&amp;B", "2026-12-07T17:01:53+08:00")]))
        self.assertEqual([e["id"] for e in entries], [141145, 141144])
        self.assertEqual(entries[1]["title"], "A&B")


class TestIndex(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="baike-test-"))

    def index(self, novels):
        idx = BaikeIndex(self.folder)
        for i, (title, novel, series, pub) in enumerate(novels, start=1):
            idx.record({"id": i, "title": title, "novel": novel, "series": series, "published": pub})
        return idx

    def test_lookup_by_title_and_series(self):
        idx = self.index([("末世靠山王：玩的脏才站得稳第九季", "无人区走出的靠山王", "末世靠山王：玩的脏才站得稳", "2026-11-01")])
        hit = idx.lookup("末世靠山王：玩的脏才站得稳第九季")
        self.assertEqual(hit["work"], "无人区走出的靠山王")
        self.assertEqual(hit["platform"], "番茄小说")
        # 别的季没进索引，也能按系列名查到
        self.assertEqual(idx.lookup("末世靠山王：玩的脏才站得稳第十季")["work"], "无人区走出的靠山王")
        self.assertIsNone(idx.lookup("毫不相干的剧"))

    def test_same_name_prefers_closest_date(self):
        idx = self.index([("再婚关系", "书A", None, "2026-06-01"), ("再婚关系", "书B", None, "2026-11-20")])
        self.assertEqual(idx.lookup("再婚关系", "2026-11-22")["work"], "书B")
        self.assertEqual(idx.lookup("再婚关系", "2026-06-03")["work"], "书A")

    def test_record_without_novel_removes(self):
        idx = self.index([("某剧", "某书", None, None)])
        self.assertTrue(idx.record({"id": 1, "title": "某剧", "novel": None}))
        self.assertIsNone(idx.lookup("某剧"))

    def test_save_roundtrip(self):
        idx = self.index([("某剧第二季", "某书", "某剧", "2026-10-01")])
        idx.state["max_id"] = 5
        idx.save()
        again = BaikeIndex(self.folder)
        self.assertEqual(again.lookup("某剧")["work"], "某书")
        self.assertEqual(again.state["max_id"], 5)

    def test_apply_to_catalog(self):
        idx = self.index([("某剧", "某书", None, None)])
        catalog = {
            "1": {"title": "某剧第二季", "adaptation": None},
            "2": {"title": "别的剧", "synopsis": "……改编自番茄小说《另一本书》，作者某某。", "adaptation": None},
            "3": {"title": "第三部", "synopsis": "改编自起点中文网《不收》", "adaptation": {"platform": "起点中文网"}},
        }
        changed = apply_to_catalog(catalog, idx, synopsis_fallback)
        self.assertEqual(changed, 3)
        self.assertEqual(catalog["1"]["adaptation"]["work"], "某书")
        self.assertEqual(catalog["2"]["adaptation"]["work"], "另一本书")
        self.assertIsNone(catalog["3"]["adaptation"])  # 只收番茄


class TestTasks(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="baike-test-"))

    def test_feed_then_incremental(self):
        pages = {
            "https://duanjubaike.org/zh-Hans/atom.xml": feed_xml([(12, "新剧第二季", "2026-12-07T10:00:00+08:00"), (11, "无原著", "2026-12-07T09:00:00+08:00")]),
            BASE + "12": page("新剧第二季", "原著书", "新剧", 2),
            BASE + "11": page("无原著"),
        }
        client, site = client_for(pages)
        idx = BaikeIndex(self.folder)
        update_from_feed(idx, client, log=lambda m: None)
        self.assertEqual(idx.lookup("新剧")["work"], "原著书")
        self.assertEqual(idx.state["max_id"], 12)
        # 订阅没变化时不再看详情页
        site.hits.clear()
        update_from_feed(idx, client, log=lambda m: None)
        self.assertEqual([u for u in site.hits if "/drama/" in u], [])

    def test_backfill_resumes(self):
        sitemap = "<sitemapindex><sitemap><loc>https://duanjubaike.org/sitemap-dramas-zh-Hans-2026-09.xml.gz</loc></sitemap></sitemapindex>"
        month = "<urlset>" + "".join(f"<url><loc>{BASE}{i}</loc></url>" for i in (3, 4, 5)) + "</urlset>"
        pages = {
            "https://duanjubaike.org/sitemap.xml": sitemap,
            "https://duanjubaike.org/sitemap-dramas-zh-Hans-2026-09.xml.gz": month,
            BASE + "5": page("剧五", "书五"),
            BASE + "3": page("剧三", "书三"),
        }  # 4 不存在
        client, _ = client_for(pages)
        idx = BaikeIndex(self.folder)
        idx.state["backfill_next"] = 6
        r1 = backfill(idx, client, since="2026-09", limit=2, log=lambda m: None)
        self.assertEqual((r1["checked"], r1["missing"]), (1, 1))
        self.assertEqual(idx.state["backfill_next"], 4)
        r2 = backfill(idx, client, since="2026-09", log=lambda m: None)
        self.assertEqual(r2["left"], 0)
        self.assertTrue(idx.state["backfill_done"])
        self.assertEqual(idx.lookup("剧三")["work"], "书三")
        self.assertEqual(idx.lookup("剧五")["work"], "书五")


if __name__ == "__main__":
    unittest.main()

"""短剧百科（duanjubaike.org）的原著小说索引：给红果的剧找到它改编自哪本番茄小说。

短剧百科每部剧的详情页开头有一段 JSON-LD，里面写着剧名、所属系列、季号、上线日期，
有原著时还有 `basedOn`（原著书名，只收番茄小说）。页面上的「原著小说」卡片有时只在最新一季显示，
但 JSON-LD 里的 `basedOn` 各季基本都有，所以只读 JSON-LD。

它的搜索页不对程序开放（robots.txt 禁止，Cloudflare 也会拦），所以自己攒一份「剧名 → 原著」索引：

- 订阅：`/zh-Hans/atom.xml` 列出最近更新的 500 部剧（剧名 + 编号），定时读，新剧和有更新的剧逐个看详情页。
- 补旧数据：详情页编号基本连续，从订阅里最大的编号往小扫到 `backfill_since` 那个月的第一个编号
  （从 sitemap 里定位），可以随时中断，下次接着扫。
- 每页只读到 JSON-LD 结束（约 4KB 压缩数据）就断开，不下载整页。

索引只存有原著的剧，剧名和系列名都能当作查找的 key：同一系列的各季只要有一季标了原著，其他季都能查到。
"""

from __future__ import annotations

import gzip
import json
import re
import time
import unicodedata
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from radar.core.http import FetchError, Fetcher, Response
from radar.core.store import read_json, write_json
from radar.core.timeutil import days_between, utc_stamp

PLATFORM = "番茄小说"
SOURCE_LABEL = "短剧百科"

_LD_START = "application/ld+json"
_SEASON_TAIL = re.compile(
    r"(?:[（(]\s*)?第?\s*[0-9一二三四五六七八九十百零两]+\s*[季部](?:\s*[）)])?$|(?<=[^\d])\d{1,2}$"
)


# ---- 剧名归一 ----
def norm(title: Optional[str]) -> str:
    """全角转半角、去掉标点和空白、英文小写；剧名比较都用它。"""
    text = unicodedata.normalize("NFKC", title or "").lower()
    return "".join(ch for ch in text if ch.isalnum())


def series_key(title: Optional[str]) -> str:
    """去掉末尾的季号（第二季、（第3季）、末尾的 2/3/4），得到系列名的归一形式。"""
    text = unicodedata.normalize("NFKC", title or "").strip()
    prev = None
    while prev != text:
        prev = text
        text = _SEASON_TAIL.sub("", text).strip(" ：:·-—")
    return norm(text)


# ---- 解析 ----
class BaikeParseError(Exception):
    pass


def parse_drama_head(html: str) -> Dict[str, Any]:
    """详情页开头的 JSON-LD → {title, series, season, novel, published}。"""
    start = html.find(_LD_START)
    if start < 0:
        raise BaikeParseError("页面里没有 JSON-LD")
    body_start = html.find(">", start) + 1
    end = html.find("</script>", body_start)
    if body_start <= 0 or end < 0:
        raise BaikeParseError("JSON-LD 不完整")
    try:
        data = json.loads(html[body_start:end])
    except json.JSONDecodeError as exc:
        raise BaikeParseError(f"JSON-LD 不是合法 JSON：{exc}") from exc
    graph = data.get("@graph") if isinstance(data, dict) else None
    tv = next((g for g in graph or [] if isinstance(g, dict) and g.get("@type") == "TVSeries"), None)
    if not tv or not tv.get("name"):
        raise BaikeParseError("JSON-LD 里没有 TVSeries")
    novel = (tv.get("basedOn") or {}).get("name") if isinstance(tv.get("basedOn"), dict) else None
    series = (tv.get("isPartOf") or {}).get("name") if isinstance(tv.get("isPartOf"), dict) else None
    season = tv.get("seasonNumber")
    return {
        "title": str(tv["name"]).strip(),
        "series": str(series).strip() if series else None,
        "season": int(season) if isinstance(season, (int, float)) or (isinstance(season, str) and season.isdigit()) else None,
        "novel": str(novel).strip() if novel else None,
        "published": tv.get("datePublished") or None,
    }


_ENTRY_RE = re.compile(r"<entry\b.*?</entry>", re.S)
_DRAMA_ID_RE = re.compile(r"/drama/(\d+)")


def parse_feed(xml: str) -> List[Dict[str, Any]]:
    """atom.xml → [{id, title, updated}]，按出现顺序（新的在前）。"""
    out = []
    for block in _ENTRY_RE.findall(xml):
        link = _DRAMA_ID_RE.search(block)
        title = re.search(r"<title>(.*?)</title>", block, re.S)
        updated = re.search(r"<updated>(.*?)</updated>", block)
        if not link:
            continue
        out.append({
            "id": int(link.group(1)),
            "title": _unescape(title.group(1).strip()) if title else "",
            "updated": updated.group(1).strip() if updated else "",
        })
    return out


def parse_sitemap_index(xml: str, lang: str = "zh-Hans") -> List[str]:
    """sitemap.xml → 这个语言的剧集 sitemap 地址。"""
    return [u for u in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml) if f"sitemap-dramas-{lang}-" in u]


def parse_sitemap_ids(xml: str) -> List[int]:
    return sorted({int(m) for m in re.findall(r"<loc>[^<]*/drama/(\d+)\s*</loc>", xml)})


def sitemap_period(url: str) -> Optional[str]:
    """sitemap-dramas-zh-Hans-2026-09.xml.gz → "2026-09"；按周的 2026-W49 换算成那周周一所在的月份。"""
    m = re.search(r"-(\d{4})-(W?\d{2})\.xml", url)
    if not m:
        return None
    year, part = m.group(1), m.group(2)
    if part.startswith("W"):
        monday = time.strptime(f"{year}-W{part[1:]}-1", "%G-W%V-%u")
        return time.strftime("%Y-%m", monday)
    return f"{year}-{part}"


def _unescape(text: str) -> str:
    import html as _html

    return _html.unescape(text)


# ---- 网络 ----
def _open_head(url: str, headers: Dict[str, str], timeout: float) -> Response:
    """详情页只读到 JSON-LD 结束就断开；sitemap 的 .gz 解压后返回；其余整页读完。

    返回的 body 已解压，headers 去掉 content-encoding，交给 Fetcher 当普通文本处理。
    """
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            encoding = hdrs.pop("content-encoding", "").lower()
            inflater = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else (
                zlib.decompressobj() if encoding == "deflate" else None)
            partial = "/drama/" in url and not url.endswith(".gz")
            raw, text = b"", b""
            while True:
                chunk = resp.read(4096)
                if not chunk:
                    break
                raw += chunk
                if partial:
                    text += inflater.decompress(chunk) if inflater else chunk
                    head = text.decode("utf-8", errors="ignore")
                    start = head.find(_LD_START)
                    if start >= 0 and head.find("</script>", start) >= 0:
                        return resp.status, hdrs, text
            body = text if partial else (inflater.decompress(raw) + inflater.flush() if inflater else raw)
            if url.endswith(".gz") and body[:2] == b"\x1f\x8b":
                body = gzip.decompress(body)
            return resp.status, hdrs, body
    except urllib.error.HTTPError as exc:
        hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return exc.code, hdrs, b""


class BaikeClient:
    def __init__(self, base_url: str = "https://duanjubaike.org", lang: str = "zh-Hans",
                 fetcher: Optional[Fetcher] = None, user_agent: str = "drama-radar/0.1",
                 min_interval: float = 1.0, timeout: float = 20) -> None:
        self.base = base_url.rstrip("/")
        self.lang = lang
        self.fetcher = fetcher or Fetcher(user_agent=user_agent, min_interval=min_interval,
                                          timeout=timeout, opener=_open_head)

    def drama(self, baike_id: int) -> Optional[Dict[str, Any]]:
        """详情页的 JSON-LD；页面不存在（404/410）返回 None。"""
        try:
            html = self.fetcher.get(f"{self.base}/{self.lang}/drama/{baike_id}")
        except FetchError as exc:
            if re.search(r"HTTP 40[34]|HTTP 410", str(exc)):
                return None
            raise
        info = parse_drama_head(html)
        info["id"] = int(baike_id)
        return info

    def feed(self) -> List[Dict[str, Any]]:
        return parse_feed(self.fetcher.get(f"{self.base}/{self.lang}/atom.xml"))

    def sitemaps(self) -> List[str]:
        return parse_sitemap_index(self.fetcher.get(f"{self.base}/sitemap.xml"), self.lang)

    def sitemap_ids(self, url: str) -> List[int]:
        return parse_sitemap_ids(self.fetcher.get(url))


# ---- 索引 ----
class BaikeIndex:
    """`data/baike/novels.json`：{短剧百科编号: {t 剧名, s 系列名, n 原著, p 上线日期}}，只存有原著的剧。
    `data/baike/state.json`：订阅和补旧数据的进度。
    """

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.novels: Dict[str, Dict[str, Any]] = read_json(self.folder / "novels.json", {}) or {}
        self.state: Dict[str, Any] = read_json(self.folder / "state.json", {}) or {}
        self._keys: Optional[Dict[str, List[str]]] = None

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        # 一部剧一行，方便看 git diff
        lines = [f"{json.dumps(k)}:{json.dumps(v, ensure_ascii=False, sort_keys=True)}"
                 for k, v in sorted(self.novels.items(), key=lambda kv: int(kv[0]))]
        tmp = self.folder / ".novels.json.tmp"
        tmp.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
        tmp.replace(self.folder / "novels.json")
        write_json(self.folder / "state.json", self.state)

    def record(self, info: Dict[str, Any]) -> bool:
        """记下一页的解析结果；返回索引是否有变化。"""
        key = str(info["id"])
        if not info.get("novel"):
            return self.novels.pop(key, None) is not None and self._dirty()
        entry = {"t": info["title"], "n": info["novel"]}
        if info.get("series"):
            entry["s"] = info["series"]
        if info.get("published"):
            entry["p"] = info["published"]
        if self.novels.get(key) == entry:
            return False
        self.novels[key] = entry
        return self._dirty()

    def _dirty(self) -> bool:
        self._keys = None
        return True

    def _index(self) -> Dict[str, List[str]]:
        if self._keys is None:
            keys: Dict[str, List[str]] = {}
            for bid, e in self.novels.items():
                for k in {"t:" + norm(e["t"]), "s:" + series_key(e["t"])} | ({"s:" + series_key(e["s"])} if e.get("s") else set()):
                    if len(k) > 3:
                        keys.setdefault(k, []).append(bid)
            self._keys = keys
        return self._keys

    def lookup(self, title: Optional[str], first_visible: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """红果剧名 → 改编信息。先按完整剧名找，找不到再按系列名（去掉季号）找。

        同名有多部、原著又不一样时，取上线日期和红果上线日期最接近的那部；
        都一样时取编号最大（最新）的那部。
        """
        if not title:
            return None
        idx = self._index()
        ids = idx.get("t:" + norm(title)) or idx.get("s:" + series_key(title)) or []
        if not ids:
            return None

        def rank(bid: str) -> Tuple[int, int]:
            pub = self.novels[bid].get("p")
            gap = abs(days_between(pub, first_visible)) if pub and first_visible else 0
            return (gap if len({self.novels[i]["n"] for i in ids}) > 1 else 0, -int(bid))

        best = min(ids, key=rank)
        e = self.novels[best]
        return {"platform": PLATFORM, "work": e["n"], "author": None, "source": SOURCE_LABEL, "baike_id": int(best)}


# ---- 任务 ----
Log = Callable[[str], None]


def update_from_feed(index: BaikeIndex, client: BaikeClient, log: Log = print) -> Dict[str, int]:
    """读订阅：比上次多出来的新剧、以及更新时间变了的剧，逐个看详情页。"""
    entries = client.feed()
    seen_updated = index.state.get("feed_updated") or ""
    max_id = int(index.state.get("max_id") or 0)
    todo = [e for e in entries if e["id"] > max_id or (e["updated"] and e["updated"] > seen_updated)]
    changed = checked = 0
    for e in todo:
        try:
            info = client.drama(e["id"])
        except (FetchError, BaikeParseError) as exc:
            log(f"[baike] 订阅 {e['id']} 跳过：{exc}")
            continue
        checked += 1
        if info and index.record(info):
            changed += 1
        if checked % 100 == 0:
            log(f"[baike] 订阅：已看 {checked}/{len(todo)} 页，有原著 {len(index.novels)} 部")
            index.save()
    if entries:
        index.state["feed_updated"] = max([seen_updated] + [e["updated"] for e in entries if e["updated"]])
        index.state["max_id"] = max([max_id] + [e["id"] for e in entries])
        index.state.setdefault("backfill_next", min(e["id"] for e in entries))
    oldest = min((e["id"] for e in entries), default=0)
    if max_id > 0 and oldest > max_id + 1:
        # 两次读订阅隔得太久，中间有编号没进过订阅，交给补旧数据
        log(f"[baike] 订阅接不上上次的进度，{max_id + 1}–{oldest - 1} 交给补旧数据")
        index.state["gaps"] = index.state.get("gaps", []) + [[max_id + 1, oldest - 1]]
    index.state["feed_checked_at"] = utc_stamp()
    log(f"[baike] 订阅 {len(entries)} 条，看了 {checked} 页，索引变化 {changed} 条，现有 {len(index.novels)} 部有原著")
    return {"entries": len(entries), "checked": checked, "changed": changed}


def resolve_floor(index: BaikeIndex, client: BaikeClient, since: str, log: Log = print) -> int:
    """从 sitemap 里找 since（YYYY-MM）那个月起最小的编号，结果缓存在 state 里。"""
    cached = index.state.get("floor") or {}
    if cached.get("since") == since:
        return int(cached["id"])
    floor = None
    for url in client.sitemaps():
        period = sitemap_period(url)
        if period and period >= since:
            ids = client.sitemap_ids(url)
            if ids:
                floor = min(ids) if floor is None else min(floor, min(ids))
    if floor is None:
        raise FetchError(f"sitemap 里没有 {since} 以后的剧集")
    index.state["floor"] = {"since": since, "id": floor}
    log(f"[baike] {since} 起的第一个编号是 {floor}")
    return floor


def backfill(index: BaikeIndex, client: BaikeClient, since: str, max_seconds: float = 2400,
             limit: Optional[int] = None, log: Log = print, clock: Callable[[], float] = time.monotonic,
             save_every: int = 200) -> Dict[str, int]:
    """从 backfill_next 往小扫到 since 那个月的第一个编号，到时间或数量上限就停，进度存在 state。"""
    floor = resolve_floor(index, client, since, log)
    nxt = int(index.state.get("backfill_next") or 0)
    if nxt <= 0:
        entries = client.feed()
        nxt = max(e["id"] for e in entries) + 1 if entries else 0
    started = clock()
    checked = missing = changed = errors = 0

    def budget_left() -> bool:
        return (limit is None or checked + missing < limit) and clock() - started < max_seconds

    def visit(bid: int) -> bool:
        """看一页；返回 False 表示失败太多应该停下。"""
        nonlocal checked, missing, changed, errors
        try:
            info = client.drama(bid)
        except (FetchError, BaikeParseError) as exc:
            errors += 1
            log(f"[baike] {bid} 失败：{exc}")
            return not (errors >= 20 and errors > (checked + missing) // 5)
        if info is None:
            missing += 1
        else:
            checked += 1
            if index.record(info):
                changed += 1
        if (checked + missing) % save_every == 0:
            index.save()
        return True

    # 先补订阅没接上的空档（从新到旧）
    gaps = [list(g) for g in index.state.get("gaps", [])]
    stopped = False
    while gaps and budget_left() and not stopped:
        lo, hi = gaps[-1]
        while hi >= lo and budget_left():
            if not visit(hi):
                stopped = True
                break
            hi -= 1
        if hi < lo:
            gaps.pop()
        else:
            gaps[-1] = [lo, hi]
    index.state["gaps"] = gaps

    while not stopped and nxt > floor and budget_left():
        bid = nxt - 1
        if not visit(bid):
            log("[baike] 失败太多，先停下")
            break
        nxt = bid  # 失败的那页也跳过，不卡住整个进度
        index.state["backfill_next"] = nxt
    index.state["backfill_next"] = nxt
    done = nxt <= floor
    index.state["backfill_done"] = done
    left = max(nxt - floor, 0)
    log(f"[baike] 补旧数据：看了 {checked} 页，{missing} 页不存在，{errors} 页失败，新增/更新 {changed} 条；"
        + ("已经补完" if done else f"还剩约 {left} 个编号"))
    return {"checked": checked, "missing": missing, "errors": errors, "changed": changed, "left": left}


def apply_to_catalog(catalog: Dict[str, Dict[str, Any]], index: BaikeIndex,
                     fallback: Optional[Callable[[Optional[str]], Optional[Dict[str, Any]]]] = None) -> int:
    """按索引重算剧集目录里每部剧的 adaptation；返回有变化的部数。

    fallback：短剧百科查不到时的后备（比如简介里写明「改编自番茄小说《…》」）。
    """
    changed = 0
    for entry in catalog.values():
        found = index.lookup(entry.get("title"), entry.get("first_visible"))
        if found is None and fallback is not None:
            found = fallback(entry.get("synopsis"))
        if entry.get("adaptation") != found:
            entry["adaptation"] = found
            changed += 1
    return changed


def synopsis_fallback(synopsis: Optional[str]) -> Optional[Dict[str, Any]]:
    """简介里明确写了「改编自番茄小说《…》」的，也算番茄原著。只收番茄。"""
    from radar.core.text import parse_adaptation

    found = parse_adaptation(synopsis)
    if found and found.get("platform") == PLATFORM:
        return {**found, "source": "简介"}
    return None


def index_folder(data_root: Path) -> Path:
    return Path(data_root) / "baike"



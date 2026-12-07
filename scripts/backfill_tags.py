"""回填 2026-11 榜单页改版后丢失的题材标签。

红果约在 2026-11-11 把榜单页的分类行从 3 个 <span> 改成纯文本「题材 · 主角 · 主角」，
旧解析器一个题材都拿不到，于是：
- 目录里这之后第一次上榜的剧 tags 为空（剧集库页的题材是空的）；
- 快照里这些剧兜底用了详情页的全部标签（常有七八个），题材分析的口径被带偏。

旧版榜单的 3 个分类和详情页标签的前 3 个约 96% 一致，所以统一回填为详情页前 3 个标签：
- 目录：tags 为空、有 detail_tags 的剧；没有 detail_tags 的剧补抓一次详情页。
- 快照：tags 和 detail_tags 完全相同且多于 3 个的条目（即当时走了兜底）。
回填的目录条目和快照条目带 "tags_backfilled": true 标记。

用法：
    python3 scripts/backfill_tags.py           # 预览
    python3 scripts/backfill_tags.py --write   # 写入 data/
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from radar.core.config import load_config  # noqa: E402
from radar.core.http import FetchError, Fetcher  # noqa: E402
from radar.core.store import Store  # noqa: E402
from radar.sources.hongguo.parse import ParseError, parse_detail_page  # noqa: E402


def backfill_catalog(catalog: dict, fetch_detail) -> dict:
    stats = {"empty": 0, "from_detail_tags": 0, "fetched": 0, "still_empty": 0}
    for sid, entry in catalog.items():
        if entry.get("tags"):
            continue
        stats["empty"] += 1
        detail_tags = entry.get("detail_tags")
        if not detail_tags and not entry.get("removed_on"):
            detail_tags = fetch_detail(sid)
            if detail_tags:
                entry["detail_tags"] = detail_tags
                stats["fetched"] += 1
        if detail_tags:
            entry["tags"] = list(detail_tags[:3])
            entry["tags_backfilled"] = True
            stats["from_detail_tags"] += 1
        else:
            stats["still_empty"] += 1
    return stats


def backfill_snapshot(snapshot: dict) -> int:
    changed = 0
    for item in (snapshot.get("items") or {}).values():
        tags, detail_tags = item.get("tags") or [], item.get("detail_tags") or []
        if len(detail_tags) > 3 and tags == detail_tags:
            item["tags"] = detail_tags[:3]
            item["tags_backfilled"] = True
            changed += 1
    return changed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="写入 data/（默认只预览）")
    args = parser.parse_args()

    config = load_config()
    settings = config.source("hongguo")
    store = Store(config.paths, "hongguo")
    fetcher = Fetcher(user_agent=settings.get("user_agent", "drama-radar/0.1"),
                      min_interval=float(settings.get("request_interval_seconds", 1.0)),
                      timeout=float(settings.get("timeout_seconds", 20)))
    base = settings.get("base_url", "https://hongguoduanju.com").rstrip("/")
    tz = config.tz_offset

    def fetch_detail(sid):
        try:
            return parse_detail_page(fetcher.get(f"{base}/detail?series_id={sid}"), tz).get("detail_tags")
        except (FetchError, ParseError) as exc:
            print(f"  详情页 {sid}：{exc}")
            return None

    catalog = store.load_catalog()
    stats = backfill_catalog(catalog, fetch_detail)
    print(f"目录：{len(catalog)} 部，题材为空 {stats['empty']} 部；"
          f"用详情页标签补上 {stats['from_detail_tags']} 部（其中补抓详情页 {stats['fetched']} 部），仍为空 {stats['still_empty']} 部")

    total = 0
    for day in store.dates():
        snap = store.load(day)
        changed = backfill_snapshot(snap)
        if changed:
            total += changed
            print(f"  快照 {day}：改 {changed} 条")
            if args.write:
                store.save(snap)
    print(f"快照：共改 {total} 条")

    if args.write:
        store.save_catalog(catalog)
        print("已写入。")
    else:
        print("预览模式，没有写入；加 --write 写入。")


if __name__ == "__main__":
    main()

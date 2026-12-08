"""单剧档案：每部出现过的剧一个历史文件（看板详情面板用），外加一个搜索索引。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from radar.analysis.runner import dumps
from radar.core.registry import ANALYZERS

# 详情页标签里表示时代背景的那几个，剧集库按它筛「题材」；同时出现多个时按这个顺序取第一个（「架空」常和「古代」一起出现）
ERA_TAGS = ("现代", "古代", "年代", "民国", "未来", "架空")
KIND_BOARDS = ("real", "ai", "comic")

# 男女频：红果不直接给，按详情页标签推断。有「大男主」「大女主」的直接定；
# 否则数两边的倾向标签，哪边多算哪边，一样多（含都没有）就不判断。
MALE_TAGS = frozenset((
    "大男主", "系统", "玄幻", "玄幻仙侠", "修真", "修仙问道", "升级流", "无敌强者", "男强", "战神", "赘婿", "赘婿逆袭",
    "异能", "末世", "末世灾难", "无限流", "热血", "战斗", "势力纷争", "扮猪吃虎", "征战", "王朝争霸", "御兽",
    "副本闯关", "游戏世界", "都市玄幻", "降妖除魔", "法宝神器", "传承觉醒", "囤物资", "求生", "兵王", "神豪",
    "江湖武侠", "武修", "养妻女",
))
FEMALE_TAGS = frozenset((
    "大女主", "爱情", "都市爱情", "古风爱情", "年代爱情", "奇幻爱情", "恋爱", "先婚后爱", "闪婚", "总裁", "宠妻",
    "追妻", "萌宝", "团宠", "女性成长", "女强", "直爽女主", "替嫁", "高糖甜蜜", "甜宠", "宫斗", "宅斗", "落魄千金",
    "马甲文", "大叔", "年龄差", "暗恋成真", "双向救赎", "忠诚男主", "日久生情", "暧昧拉扯", "逃婚", "逼婚", "虐恋",
    "姐妹情", "真假千金",
))


def guess_channel(tags) -> Optional[str]:
    t = set(tags or [])
    if "大男主" in t:
        return "男频"
    if "大女主" in t:
        return "女频"
    male, female = len(t & MALE_TAGS), len(t & FEMALE_TAGS)
    if male != female:
        return "男频" if male > female else "女频"
    return None

META_KEYS = ("tags", "detail_tags", "synopsis", "cover", "adaptation", "first_visible", "episodes", "cast", "first_seen", "last_seen", "boards_seen")


@ANALYZERS.register("dramas", depends=["metrics"], order=40)
def dramas(ctx) -> Dict[str, Any]:
    h = ctx.history
    m = ctx.results["metrics"]
    ids = set(h.catalog)
    for snap in h.snaps:
        ids.update((snap.get("items") or {}).keys())
    index = []
    for item_id in sorted(ids):
        points = h.series(item_id)
        if not points:
            continue
        meta = h.catalog.get(item_id) or {}
        best = {}
        for p in points:
            for board, rank in p["ranks"].items():
                best[board] = min(rank, best.get(board, rank))
        latest = m["dramas"].get(item_id) or {}
        record = {
            "id": item_id,
            "title": h.title(item_id),
            "url": ctx.source.item_url(item_id),
            "meta": {k: meta[k] for k in META_KEYS if meta.get(k)},
            "best_ranks": best,
            "latest": {k: latest[k] for k in ("ranks", "deltas", "d_heat", "d_fav", "r_heat", "age_days", "is_new", "kind") if latest.get(k) is not None},
            "points": points,
        }
        ctx.emit(f"dramas/{item_id}.json", dumps(record))
        detail_tags = meta.get("detail_tags") or []
        labels = [t for t in dict.fromkeys((meta.get("tags") or []) + detail_tags) if t not in ERA_TAGS]
        seen = meta.get("boards_seen") or []
        kind = latest.get("kind") if latest.get("kind") not in (None, "unknown") else next((b for b in KIND_BOARDS if b in seen), "unknown")
        fav = next((p["fav"] for p in reversed(points) if p.get("fav") is not None), None)
        adaptation = meta.get("adaptation") or {}
        index.append({
            "id": item_id,
            "title": record["title"],
            "tags": labels,
            "era": next((t for t in ERA_TAGS if t in detail_tags), None),
            "channel": guess_channel(detail_tags or meta.get("tags")),
            "kind": kind,
            "fav": fav,
            "first_visible": meta.get("first_visible"),
            "novel": adaptation.get("work"),
            "last_seen": points[-1]["date"],
            "best": min(best.values()) if best else None,
            "ranks": latest.get("ranks") or {},
            "heat": points[-1].get("heat"),
        })
    index.sort(key=lambda r: (r["last_seen"], r["heat"] or 0), reverse=True)  # 最近出现的在前，同一天按热度从高到低
    return {"date": m["date"], "count": len(index), "items": index}

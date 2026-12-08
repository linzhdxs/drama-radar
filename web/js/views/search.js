// 剧集库：采集到的所有剧，包括已经掉榜的。可按剧名搜索，按题材（时代背景）、男女频、类型、标签、是否改编自番茄筛选，显示哪些列可以勾选。

import { h, clear } from "../lib/dom.js";
import * as fmt from "../lib/format.js";
import * as ui from "../lib/ui.js";

const COLS_KEY = "drama-radar:search-columns";
const KIND_ORDER = ["real", "ai", "comic", "unknown"];
const CHANNEL_ORDER = ["男频", "女频", "未判断"];

export default {
  id: "search",
  title: "剧集库",
  icon: "search",
  async render(root, app) {
    const data = await app.data.get("dramas");
    const items = data.items;
    let query = app.params.get("q") || "";
    let era = app.params.get("era") || "";
    let kind = app.params.get("kind") || "";
    let channel = app.params.get("channel") || "";
    let onlyNovel = app.params.get("novel") === "1";
    let tag = app.params.get("tag") || "";

    const tagSelect = h("select", { "aria-label": "按标签筛选" });
    // 列定义：剧名固定显示；其余可勾选。默认显示题材、收藏量、上线时间等，标签排在最后
    const columns = [
      { id: "era", label: "题材", on: true, col: { key: "era", label: "题材", render: (r) => r.era || "—" } },
      { id: "channel", label: "男女频", on: true, col: { key: "channel", label: "男女频", render: (r) => r.channel || "—" } },
      { id: "kind", label: "类型", on: true, col: { key: "kind", label: "类型", value: (r) => KIND_ORDER.indexOf(r.kind), render: (r) => ui.kindBadge(r.kind) } },
      { id: "fav", label: "收藏量", on: true, col: { key: "fav", label: "收藏量", num: true, render: (r) => fmt.count(r.fav) } },
      { id: "first_visible", label: "上线时间", on: true, col: { key: "first_visible", label: "上线时间", render: (r) => r.first_visible || "—" } },
      { id: "ranks", label: "今天名次", on: true, col: { key: "ranks", label: "今天名次", sortable: false, render: (r) => Object.entries(r.ranks || {}).map(([b, v]) => `${app.boardLabel(b)} ${v}`).join(" · ") || "不在榜" } },
      { id: "heat", label: "最近热度", on: true, col: { key: "heat", label: "最近热度", num: true, render: (r) => fmt.count(r.heat) } },
      { id: "best", label: "历史最好", on: false, col: { key: "best", label: "历史最好", num: true } },
      { id: "last_seen", label: "最后出现", on: false, col: { key: "last_seen", label: "最后出现" } },
      { id: "novel", label: "原著", on: true, col: { key: "novel", label: "原著", render: (r) => (r.novel ? `《${r.novel}》` : "—") } },
      { id: "tags", label: "标签", on: true, col: { key: "tags", label: "标签", sortable: false, wrap: true, render: (r) => ui.tagChips(r.tags, (t) => { tag = t; tagSelect.value = t; app.setParams({ tag: t }); draw(); }) } },
    ];
    const shown = loadColumns(columns);

    root.append(ui.pageHead("剧集库", `采集以来出现过的 ${data.count} 部剧，包括已经掉榜的。可以搜剧名，按题材、男女频、类型、标签筛选。男女频按标签推断，判断不了的归为「未判断」。`));

    const input = h("input", { type: "search", placeholder: "剧名", value: query, "aria-label": "搜索剧名", style: { width: "min(100%, 240px)" } });
    const eraSelect = h("select", { "aria-label": "按题材筛选" });
    const channelSelect = h("select", { "aria-label": "按男女频筛选" });
    const kindSelect = h("select", { "aria-label": "按类型筛选" });
    const novelBox = h("input", { type: "checkbox", checked: onlyNovel });
    const novelCount = items.filter((r) => r.novel).length;
    fillSelect(eraSelect, "全部题材", countBy(items, (r) => (r.era ? [r.era] : [])), era);
    fillSelect(channelSelect, "全部男女频", countBy(items, (r) => [r.channel || "未判断"]), channel, (k) => k, CHANNEL_ORDER);
    fillSelect(kindSelect, "全部类型", countBy(items, (r) => [r.kind]), kind, (k) => ui.KIND_LABEL[k] || k, KIND_ORDER);
    fillSelect(tagSelect, "全部标签", countBy(items, (r) => r.tags || []), tag);

    const colBox = h("div", { class: "controls", role: "group", "aria-label": "显示哪些列" }, h("span", { style: { color: "var(--muted)" } }, "显示列："));
    for (const c of columns) {
      const box = h("input", { type: "checkbox", checked: shown.has(c.id) });
      box.addEventListener("change", () => {
        if (box.checked) shown.add(c.id); else shown.delete(c.id);
        saveColumns(columns, shown);
        draw();
      });
      colBox.append(h("label", { class: "check" }, box, c.label));
    }

    const body = h("div", { class: "section" });
    root.append(h("div", { class: "controls" }, input, eraSelect, channelSelect, kindSelect, tagSelect, h("label", { class: "check" }, novelBox, `只看改编自番茄（${novelCount}）`)), colBox, body);

    input.addEventListener("input", () => { query = input.value.trim(); app.setParams({ q: query }); draw(); });
    eraSelect.addEventListener("change", () => { era = eraSelect.value; app.setParams({ era }); draw(); });
    channelSelect.addEventListener("change", () => { channel = channelSelect.value; app.setParams({ channel }); draw(); });
    novelBox.addEventListener("change", () => { onlyNovel = novelBox.checked; app.setParams({ novel: onlyNovel ? "1" : null }); draw(); });
    kindSelect.addEventListener("change", () => { kind = kindSelect.value; app.setParams({ kind }); draw(); });
    tagSelect.addEventListener("change", () => { tag = tagSelect.value; app.setParams({ tag }); draw(); });

    function draw() {
      const q = query.toLowerCase();
      let rows = items;
      if (q) rows = rows.filter((r) => (r.title || "").toLowerCase().includes(q));
      if (era) rows = rows.filter((r) => r.era === era);
      if (channel) rows = rows.filter((r) => (r.channel || "未判断") === channel);
      if (kind) rows = rows.filter((r) => r.kind === kind);
      if (onlyNovel) rows = rows.filter((r) => r.novel);
      if (tag) rows = rows.filter((r) => (r.tags || []).includes(tag));
      const cols = [{ key: "title", label: "剧名", render: (r) => ui.dramaLink(app, r) }, ...columns.filter((c) => shown.has(c.id)).map((c) => c.col)];
      clear(body).append(ui.card(`${rows.length} 部`, null, ui.table(cols, rows, { limit: 100 })));
    }
    draw();
  },
};

// 记住勾选的列；之后新加的列（上次保存时还没有的）按默认显示
function loadColumns(columns) {
  const defaults = new Set(columns.filter((c) => c.on).map((c) => c.id));
  try {
    const saved = JSON.parse(localStorage.getItem(COLS_KEY) || "null");
    if (saved && Array.isArray(saved.shown)) {
      const known = new Set(saved.known || []);
      return new Set(columns.filter((c) => saved.shown.includes(c.id) || (!known.has(c.id) && c.on)).map((c) => c.id));
    }
  } catch (e) { /* 读不出来就用默认 */ }
  return defaults;
}

function saveColumns(columns, shown) {
  localStorage.setItem(COLS_KEY, JSON.stringify({ shown: [...shown], known: columns.map((c) => c.id) }));
}

function countBy(rows, keysOf) {
  const counts = new Map();
  for (const r of rows) for (const k of keysOf(r)) if (k) counts.set(k, (counts.get(k) || 0) + 1);
  return counts;
}

// 下拉框：按出现次数从多到少；给了 order 就按 order 排
function fillSelect(select, allLabel, counts, current, labelOf = (k) => k, order = null) {
  clear(select);
  select.append(h("option", { value: "" }, allLabel));
  const keys = order ? order.filter((k) => counts.has(k)) : [...counts.keys()].sort((a, b) => counts.get(b) - counts.get(a));
  for (const k of keys) select.append(h("option", { value: k, selected: k === current }, `${labelOf(k)}（${counts.get(k)}）`));
}

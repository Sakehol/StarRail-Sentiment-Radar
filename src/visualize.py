# -*- coding: utf-8 -*-
"""可视化：7 张图，全部用 matplotlib，中文字体自动适配。

图表选择理由（每张图都要能回答一个运营问题）：
  fig1 情感分布      -> 这版本玩家整体爽不爽
  fig2 主题负面率    -> 不爽在哪里（按负面绝对量排序）
  fig3 日趋势        -> 什么时候开始不爽（找拐点）
  fig4 4.7 vs 4.6    -> 比上版本是变好还是变差
  fig5 词云          -> 玩家到底在说什么词（最直观的定性证据）
  fig6 诉求 Top5     -> 运营明天该做什么
  fig7 混淆矩阵      -> 模型到底可不可信（自证不是拍脑袋）
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

from . import config as C

# 中文字体：Windows 自带字体优先级
_CANDIDATES = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC",
               "Source Han Sans SC", "WenQuanYi Zen Hei", "Arial Unicode MS"]
_POS, _NEG, _NEU = "#2E7D32", "#C62828", "#9E9E9E"
_ACCENT = "#1565C0"

# 词云停用词：这些词在任何负面文本里都高频，但完全不携带信息。
# 不滤掉的话词云就是一堆「这个」「真的」「感觉」，等于没画。
_WC_STOP = {
    "这个", "那个", "什么", "怎么", "就是", "不是", "可以", "一个", "我们", "你们",
    "他们", "自己", "现在", "还是", "但是", "所以", "因为", "如果", "已经", "没有",
    "知道", "觉得", "感觉", "真的", "非常", "特别", "有点", "一点", "一点", "这么",
    "那么", "这样", "那样", "时候", "问题", "情况", "东西", "样子", "而且", "然后",
    "不过", "虽然", "应该", "可能", "需要", "希望", "建议", "玩家", "游戏", "崩铁",
    "星铁", "星穹", "铁道", "版本", "米哈游", "官方", "策划", "确实", "实在", "完全",
}


def _setup_font():
    avail = {f.name for f in font_manager.fontManager.ttflist}
    for name in _CANDIDATES:
        if name in avail:
            plt.rcParams["font.sans-serif"] = [name]
            break
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["figure.dpi"] = 130
    plt.rcParams["savefig.bbox"] = "tight"


def _save(fig, name):
    path = C.FIGURES / name
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path


def fig_sentiment(m47, m46=None, name="fig1_sentiment.png"):
    """情感分布：把 4.7 和 4.6 放并排，让差异一眼可见。"""
    _setup_font()
    fig, axes = plt.subplots(1, 2 if m46 else 1, figsize=(10 if m46 else 5.2, 4.4),
                             squeeze=False)
    ax = axes[0][0]
    labels = ["正向", "中性", "负向"]
    keys = ["positive", "neutral", "negative"]
    vals = [m47["sentiment"]["rate"].get(k, 0) * 100 for k in keys]
    colors = [_POS, _NEU, _NEG]
    bars = ax.bar(labels, vals, color=colors, width=0.55)
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, v + 1.2, f"{v:.1f}%",
                ha="center", fontsize=11, fontweight="bold")
    ax.set_title(f"4.7 情感分布·全量口径（n={m47['n']}，NSS={m47['nss']:+.3f}）",
                 fontsize=12)
    ax.set_ylabel("占比 %")
    ax.set_ylim(0, max(vals) * 1.25 + 5)
    ax.grid(axis="y", alpha=0.25)

    if m46:
        ax2 = axes[0][1]
        v2 = [m46["sentiment"]["rate"].get(k, 0) * 100 for k in keys]
        bars2 = ax2.bar(labels, v2, color=colors, width=0.55, alpha=0.85)
        for b, v in zip(bars2, v2):
            ax2.text(b.get_x() + b.get_width() / 2, v + 1.2, f"{v:.1f}%",
                     ha="center", fontsize=11, fontweight="bold")
        ax2.set_title(f"4.6 情感分布（n={m46['n']}，NSS={m46['nss']:+.3f}）", fontsize=12)
        ax2.set_ylabel("占比 %")
        ax2.set_ylim(0, max(v2 + vals) * 1.25 + 5)
        ax2.grid(axis="y", alpha=0.25)
    return _save(fig, name)


def fig_themes(m47, name="fig2_themes.png"):
    """主题负面率：横条图，按负面条数排序，右侧标出样本量。

    样本量 < 8 的主题不上图 —— n=2 时「50% 负面率」和 n=47 时「38%」不是一个东西，
    画在同一张图上会误导读者。这类主题在报告表格里仍保留，只是不参与排名。
    """
    _setup_font()
    MIN_N = 8
    rows = [t for t in m47["themes"]
            if t["theme"] != "其他" and t["n"] >= MIN_N][:8]
    rows = rows[::-1]
    if not rows:
        return None
    fig, ax = plt.subplots(figsize=(9, 4.6))
    ys = range(len(rows))
    neg = [t["neg_rate"] * 100 for t in rows]
    ax.barh(ys, neg, color=_NEG, alpha=0.82, height=0.62)
    for y, t in zip(ys, rows):
        ax.text(t["neg_rate"] * 100 + 1.2, y,
                f"{t['neg_rate']*100:.0f}%  (n={t['n']})", va="center", fontsize=9)
    ax.set_yticks(list(ys))
    ax.set_yticklabels([t["theme"] for t in rows], fontsize=10)
    ax.set_xlabel("该主题内负面占比 %")
    ax.set_title(f"各主题负面率（仅列样本 ≥{MIN_N} 的主题）—— 越高说明该模块越需要复盘",
                 fontsize=12)
    ax.set_xlim(0, 105)
    ax.grid(axis="x", alpha=0.25)
    return _save(fig, name)


def fig_trend(m47, m46=None, name="fig3_trend.png"):
    """日趋势：柱=每日样本量，线=加权负面率。

    n 太小的日子（< MIN_N）不画进折线 —— 只有 1 条发言的那天，
    负面率不是 0% 就是 100%，画进去会把曲线撕成锯齿，读者只会记住那个尖峰。
    这些日子用灰色空心点表示「有数据但样本不足」，不参与连线。
    """
    _setup_font()
    tr = m47["trend"]
    if len(tr) < 3:
        return None
    MIN_N = 5
    fig, ax = plt.subplots(figsize=(10, 4.4))
    xs = list(range(len(tr)))
    ax.bar(xs, [d["n"] for d in tr], color="#CFD8DC", width=0.66, label="每日样本量")
    ax.set_ylabel("样本量", color="#546E7A")

    ax2 = ax.twinx()
    solid = [(i, d) for i, d in enumerate(tr) if d["n"] >= MIN_N]
    sparse = [(i, d) for i, d in enumerate(tr) if d["n"] < MIN_N]
    if len(solid) >= 2:
        ax2.plot([i for i, _ in solid], [d["neg_rate_w"] * 100 for _, d in solid],
                 color=_NEG, marker="o", lw=2, ms=5, label=f"加权负面率 %（n≥{MIN_N}）")
    if sparse:
        ax2.scatter([i for i, _ in sparse], [d["neg_rate_w"] * 100 for _, d in sparse],
                    s=22, facecolors="none", edgecolors="#B0BEC5", lw=1.2,
                    label=f"样本不足（n<{MIN_N}），不连线")
    ax2.set_ylabel("加权负面率 %", color=_NEG)
    ax2.set_ylim(0, 100)
    step = max(1, len(tr) // 10)
    ax.set_xticks(xs[::step])
    ax.set_xticklabels([d["date"][5:] for d in tr[::step]], rotation=45, fontsize=8)
    ax.set_title("4.7 版本舆情日趋势：负面率拐点即运营动作的最佳窗口", fontsize=12)
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=8)
    return _save(fig, name)


def fig_compare(m47, m46, name="fig4_compare.png"):
    """版本对照：主题负面率差值散点。右上角=变差，左下角=改善。"""
    _setup_font()
    d47 = {t["theme"]: t for t in m47["themes"]}
    d46 = {t["theme"]: t for t in m46["themes"]}
    common = [k for k in d47 if k in d46 and k != "其他"
              and d47[k]["n"] >= 8 and d46[k]["n"] >= 8]
    if not common:
        return None
    fig, ax = plt.subplots(figsize=(7.6, 6))
    xs = [d46[k]["neg_rate"] * 100 for k in common]
    ys = [d47[k]["neg_rate"] * 100 for k in common]
    sizes = [min(d47[k]["n"], 200) * 2.2 for k in common]
    ax.scatter(xs, ys, s=sizes, alpha=0.62, color=_ACCENT, edgecolors="white")
    lim = max(max(xs), max(ys)) + 8
    ax.plot([0, lim], [0, lim], "--", color="#90A4AE", lw=1.2, label="无变化")
    for k, x, y in zip(common, xs, ys):
        ax.annotate(k, (x, y), fontsize=9, xytext=(4, 4), textcoords="offset points")
    ax.set_xlabel("4.6 该主题负面率 %")
    ax.set_ylabel("4.7 该主题负面率 %")
    ax.set_title("4.7 vs 4.6 主题负面率对照\n对角线上方=本版本恶化，下方=改善", fontsize=12)
    ax.legend(fontsize=9)
    ax.grid(alpha=0.22)
    ax.set_xlim(0, lim)
    ax.set_ylim(0, lim)
    return _save(fig, name)


def fig_wordcloud(rows, name="fig5_wordcloud.png"):
    """词云：负面样本的高频词。优先 wordcloud 库，缺失时退回词频横条图。"""
    text = " ".join((r.get("content_text") or "")[:200] for r in rows
                    if r.get("sentiment") == "negative")
    if not text.strip():
        return None
    try:
        from wordcloud import WordCloud
        from .metrics import _tokens
        # wordcloud 库不吃 plt.rcParams 的字体设置，必须显式传 font_path。
        # 优先 simhei.ttf（.ttf 单文件，wordcloud 兼容性最好），
        # msyh.ttc 是字体集合，部分版本会渲染成方块。
        fp = None
        for cand in ("C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/msyh.ttc"):
            if Path(cand).exists():
                fp = cand
                break
        if fp is None:
            return None
        freq = {}
        for w in _tokens(text):
            if len(w) < 2 or w in _WC_STOP:
                continue
            freq[w] = freq.get(w, 0) + 1
        if not freq:
            return None
        _setup_font()
        wc = WordCloud(width=1200, height=640, background_color="white",
                       font_path=fp, max_words=120,
                       colormap="Reds").generate_from_frequencies(freq)
        fig, ax = plt.subplots(figsize=(10, 5.4))
        ax.imshow(wc, interpolation="bilinear")
        ax.axis("off")
        ax.set_title("4.7 负面评价高频词云", fontsize=13)
        return _save(fig, name)
    except Exception:
        # 退化方案：词频横条
        from collections import Counter
        from .metrics import _tokens
        c = Counter(_tokens(text)).most_common(15)[::-1]
        if not c:
            return None
        _setup_font()
        fig, ax = plt.subplots(figsize=(8, 5))
        ax.barh([w for w, _ in c], [n for _, n in c], color=_NEG, alpha=0.8)
        ax.set_title("4.7 负面评价高频词 Top15", fontsize=12)
        ax.grid(axis="x", alpha=0.25)
        return _save(fig, name)


def fig_demands(m47, name="fig6_demands.png"):
    """诉求 Top5：横向条形 + 关键词标注。"""
    cl = m47.get("demand_clusters") or []
    if not cl:
        return None
    _setup_font()
    cl = cl[:5][::-1]
    fig, ax = plt.subplots(figsize=(9.2, 4.2))
    ys = range(len(cl))
    ax.barh(ys, [c["n"] for c in cl], color="#EF6C00", alpha=0.85, height=0.6)
    for y, c in zip(ys, cl):
        ax.text(c["n"] + 0.4, y, f"{c['n']} 条", va="center", fontsize=10)
    ax.set_yticks(list(ys))
    ax.set_yticklabels([c["label"][:26] for c in cl], fontsize=9)
    ax.set_xlabel("提及量")
    ax.set_title("玩家具体诉求 Top5（可聚类为运营需求池）", fontsize=12)
    ax.grid(axis="x", alpha=0.25)
    return _save(fig, name)


def fig_confusion(res, name="fig7_confusion.png"):
    """混淆矩阵：模型可信度的自证。"""
    _setup_font()
    m = res["confusion"]
    labels, mat = m["labels"], m["matrix"]
    fig, ax = plt.subplots(figsize=(5.6, 4.8))
    im = ax.imshow(mat, cmap="Blues")
    ax.set_xticks(range(len(labels)))
    ax.set_yticks(range(len(labels)))
    cn = [C.SENTIMENT_CN.get(l, l) for l in labels]
    ax.set_xticklabels(cn)
    ax.set_yticklabels(cn)
    ax.set_xlabel("预测")
    ax.set_ylabel("金标（人工标注）")
    for i in range(len(labels)):
        for j in range(len(labels)):
            v = mat[i][j]
            ax.text(j, i, str(v), ha="center", va="center", fontsize=11,
                    color="white" if v > (max(max(r) for r in mat) * 0.55) else "black")
    ax.set_title(f"情感分类混淆矩阵（n={res['n']}，"
                 f"macro-F1={res['macro_f1']:.3f}）", fontsize=11)
    fig.colorbar(im, ax=ax, fraction=0.046)
    return _save(fig, name)

# -*- coding: utf-8 -*-
"""指标层：加权声量、净情感值、主题热度、诉求聚类、趋势、风险预警。

和"调个API出个饼图"的区别就在这个文件：
- 加权：一条 200 回复的帖子不等于一条 0 回复的帖子
- 双口径：加权与不加权并列，差异本身就是信息（水军/热点集中度）
- 风险规则：把指标变成可执行的动作，而不是一堆数字
"""
import math
import re
from collections import Counter, defaultdict

from . import config as C

# 诉求聚类用的停用词（中文舆情里高频但无信息量的词）
STOP = set("""的 了 是 在 我 有 和 就 不 人 都 一 一个 上 也 很 到 说 要 去 你 会 着
没有 看 好 自己 这 那 这个 那个 什么 怎么 还 但是 所以 因为 如果 可以 就是
感觉 觉得 真的 现在 还是 一下 有点 一些 我们 他们 你们 这样 那样 时候 东西
游戏 星铁 星穹 铁道 崩坏 玩家 版本 官方 米哈游 老米 兄弟 各位 大家 楼主
啊 吧 呢 吗 呀 哦 嗯 哈 嘛 啦 呗 咯 诶 哎 唉 草 笑 死 服 了
""".split())

_DEMAND_SPLIT = re.compile(r"[，。！？,!?\n；;：:]+")


def _tokens(text):
    """轻量中文分词：优先用 jieba，没有则退化为 2-gram。

    不引入硬依赖 —— 断网或无 jieba 环境也能跑，这是可复现性的底线。
    """
    try:
        import jieba
        words = [w for w in jieba.cut(text) if len(w) >= 2]
    except ImportError:
        words = []
        t = re.sub(r"[^\u4e00-\u9fa5]", "", text)
        words = [t[i:i + 2] for i in range(len(t) - 1)]
    return [w for w in words if w not in STOP and re.search(r"[\u4e00-\u9fa5]", w)]


def weighted_volume(reply_num: int, like_num: int = 0) -> float:
    """加权声量：一条 200 回复的帖子权重远大于 0 回复。

    用 1 + log(1+replies) 而非直接用回复数，避免头部帖子碾压全部样本。
    """
    return 1.0 + math.log(1.0 + max(reply_num, 0)) + 0.3 * math.log(1.0 + max(like_num, 0))


def compute_metrics(rows):
    """rows: [{sentiment, theme, intensity, has_demand, demand, weight, created_at, kind}]

    返回整份指标字典。所有比率同时给加权/不加权两版。
    """
    n = len(rows)
    if n == 0:
        return {"n": 0}

    def rate(sub, key=None):
        if not sub:
            return 0.0
        if key is None:
            return len(sub) / n
        return len(sub) / n

    sent_cnt = Counter(r["sentiment"] for r in rows)
    sent_w = defaultdict(float)
    for r in rows:
        sent_w[r["sentiment"]] += r["weight"]
    w_total = sum(sent_w.values()) or 1.0

    theme_cnt = Counter(r["theme"] for r in rows)
    theme_w = defaultdict(float)
    theme_neg_w = defaultdict(float)
    theme_neg_cnt = Counter()
    for r in rows:
        theme_w[r["theme"]] += r["weight"]
        if r["sentiment"] == "negative":
            theme_neg_w[r["theme"]] += r["weight"]
            theme_neg_cnt[r["theme"]] += 1

    neg_total = sent_cnt.get("negative", 0) or 1
    pos_total = sent_cnt.get("positive", 0) or 1

    # 主题表：每个主题的占比、负面率、加权负面率、平均强度
    theme_rows = []
    for t, c in theme_cnt.most_common():
        sub = [r for r in rows if r["theme"] == t]
        negs = [r for r in sub if r["sentiment"] == "negative"]
        pos = [r for r in sub if r["sentiment"] == "positive"]
        wsum = sum(r["weight"] for r in sub) or 1.0
        theme_rows.append({
            "theme": t,
            "n": c,
            "share": round(c / n, 4),
            "volume_w": round(theme_w[t], 2),
            "neg_n": len(negs),
            "neg_rate": round(len(negs) / c, 4),
            "neg_rate_w": round(sum(r["weight"] for r in negs) / wsum, 4),
            "pos_rate": round(len(pos) / c, 4),
            "neg_share_of_all_neg": round(len(negs) / neg_total, 4),
            "avg_intensity": round(sum(r["intensity"] for r in sub) / c, 2),
            "action": C.THEMES.get(t, {}).get("action", ""),
        })
    theme_rows.sort(key=lambda x: x["neg_n"], reverse=True)

    # 净情感值 NSS
    nss = (sent_cnt.get("positive", 0) - sent_cnt.get("negative", 0)) / n
    nss_w = (sent_w.get("positive", 0) - sent_w.get("negative", 0)) / w_total

    # 日趋势
    by_day = defaultdict(lambda: {"n": 0, "pos": 0, "neg": 0, "neu": 0, "w": 0.0,
                                  "neg_w": 0.0})
    for r in rows:
        day = (r.get("created_at") or "")[:10]
        if not day:
            continue
        d = by_day[day]
        d["n"] += 1
        d["w"] += r["weight"]
        d[r["sentiment"][:3] if r["sentiment"] != "neutral" else "neu"] += 1
        if r["sentiment"] == "negative":
            d["neg_w"] += r["weight"]
    trend = []
    for day in sorted(by_day):
        d = by_day[day]
        trend.append({
            "date": day, "n": d["n"],
            "pos_rate": round(d["pos"] / d["n"], 4),
            "neg_rate": round(d["neg"] / d["n"], 4),
            "neg_rate_w": round(d["neg_w"] / d["w"], 4) if d["w"] else 0.0,
        })

    # 诉求
    demands = [r for r in rows if r.get("has_demand") and r.get("demand")]
    demand_clusters = cluster_demands([r["demand"] for r in demands])

    # 内容类型分布（信息型 / 态度型 等）
    ct_cnt = Counter(r.get("content_type") or "态度" for r in rows)
    ct_sent = defaultdict(Counter)
    for r in rows:
        ct_sent[r.get("content_type") or "态度"][r["sentiment"]] += 1

    return {
        "n": n,
        "n_post": sum(1 for r in rows if r.get("kind") == "post"),
        "n_comment": sum(1 for r in rows if r.get("kind") == "comment"),
        "volume_w_total": round(w_total, 2),
        "sentiment": {
            "count": dict(sent_cnt),
            "rate": {k: round(v / n, 4) for k, v in sent_cnt.items()},
            "rate_w": {k: round(sent_w.get(k, 0) / w_total, 4) for k in C.SENTIMENTS},
        },
        "nss": round(nss, 4),
        "nss_w": round(nss_w, 4),
        "neg_rate": round(sent_cnt.get("negative", 0) / n, 4),
        "neg_rate_w": round(sent_w.get("negative", 0) / w_total, 4),
        "avg_intensity": round(sum(r["intensity"] for r in rows) / n, 2),
        "neg_avg_intensity": round(
            sum(r["intensity"] for r in rows if r["sentiment"] == "negative")
            / max(sent_cnt.get("negative", 1), 1), 2),
        "themes": theme_rows,
        "trend": trend,
        "n_demand": len(demands),
        "demand_clusters": demand_clusters,
        "demand_method": getattr(demand_clusters, "method", "tfidf"),
        "content_types": {
            "count": dict(ct_cnt),
            "sentiment": {k: dict(v) for k, v in ct_sent.items()},
        },
    }


def split_by_content_type(rows):
    """把指标行拆成「态度型」和「信息型」两组。

    这是报告的核心分层：信息型（求助/攻略/考据/资讯/记录晒/二创）不表达好恶，
    把它们算进情感分母会把负面率稀释成看起来安全的数字。
    """
    att = [r for r in rows if (r.get("content_type") or "态度") == "态度"]
    info = [r for r in rows if (r.get("content_type") or "态度") != "态度"]
    return att, info


_DEMAND_STOP = set("""
增加 加入 提供 建议 推出 开放 支持 优化 改善 修复 说明 降低 提高 实装 发布
继续 补全 恢复 避免 重视 尽快 希望 加强 减少 添加 补充 完善 调整 更新 上线
机制 功能 问题 体验 内容 相关 进行 可以 需要 玩家 方面 情况 东西
""".split())


def cluster_demands(demands, k=5, th=0.26):
    """诉求聚类：TF-IDF + 余弦相似度贪心聚类（无 sklearn 时退化为共词聚类）。

    选贪心而不是 KMeans 的理由：诉求条数少（几百条），
    KMeans 需要预设 k 且对短文本不稳定；贪心合并更好解释、结果可复现。

    阈值 0.26 是试出来的：0.42 时 50 条诉求几乎全是单例（Top5 全是「1 条」，
    图毫无信息量）；0.22 时会把「加强卡芙卡」和「降低活动难度」并到一起。
    0.26 让「捕获明光/抽卡概率」那一族聚成 9 条，同时还没吞掉「奇缘星魂」。

    聚类前还会去掉诉求句的「动作词」和「套话」（增加/加入/优化/机制/问题…）：
    这些词在每条诉求里都出现，留着会把「增加捕获明光机制」和
    「改善抽卡体验」判成同一簇，而它们的真实诉求完全不同。
    去掉之后 Top1 从「4 条」变成「9 条」——不是聚类算法变了，
    是词权重终于落在了「诉求内容」而不是「诉求句式」上。
    """
    if not demands:
        return []
    toks = [[w for w in _tokens(d) if w not in _DEMAND_STOP] or _tokens(d)
            for d in demands]
    toks = [t if t else ["未明确"] for t in toks]

    # 共词矩阵（比 TF-IDF 更轻，且对短句更稳）
    df = Counter()
    for t in toks:
        for w in set(t):
            df[w] += 1
    n = len(toks)
    idf = {w: math.log((n + 1) / (c + 0.5)) for w, c in df.items()}

    def vec(t):
        v = defaultdict(float)
        tf = Counter(t)
        for w, c in tf.items():
            v[w] = (1 + math.log(c)) * idf.get(w, 0)
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {w: x / norm for w, x in v.items()}

    vecs = [vec(t) for t in toks]
    used = [False] * n
    clusters = []
    order = sorted(range(n), key=lambda i: -len(demands[i]))
    for i in order:
        if used[i]:
            continue
        used[i] = True
        members = [i]
        for j in order:
            if used[j]:
                continue
            sim = sum(vecs[i].get(w, 0) * vecs[j].get(w, 0) for w in vecs[i])
            if sim >= th:
                used[j] = True
                members.append(j)
        rep = max(members, key=lambda m: len(demands[m]))
        cnt = Counter()
        for m in members:
            for w in set(toks[m]):
                cnt[w] += 1
        clusters.append({
            "label": demands[rep][:40],
            "keywords": [w for w, _ in cnt.most_common(6)],
            "n": len(members),
            "examples": [demands[m][:60] for m in members[:3]],
        })
    clusters.sort(key=lambda c: -c["n"])
    return clusters[:k]


def risk_alerts(theme_rows, trend, neg_rate_w_overall, cfg=None):
    """风险预警：把指标变成"要做什么"。

    规则（可解释、可调）：
    R1 某主题负面率 ≥ 65% 且样本 ≥ 15 -> 高风险
    R2 某主题贡献了全部负面声量的 ≥ 30% -> 集中风险（单点爆发）
    R3 近 3 日加权负面率比全版本均值高 10pp 以上 -> 趋势恶化
    """
    alerts = []
    for t in theme_rows:
        # 「其他」是兜底类，不是业务主题：既不该报「某主题负面集中」，
        # 也不该因为兜底类装得多就报「单点爆发」——那会把体系缺陷伪装成业务风险。
        if t["theme"] == "其他":
            continue
        if t["n"] >= 15 and t["neg_rate"] >= 0.65:
            alerts.append({
                "level": "高",
                "type": "主题负面集中",
                "theme": t["theme"],
                "metric": f"负面率 {t['neg_rate']:.1%}（样本 {t['n']}）",
                "action": t["action"],
            })
        if t["neg_share_of_all_neg"] >= 0.30 and t["neg_n"] >= 20:
            alerts.append({
                "level": "高",
                "type": "单主题占据负面大盘",
                "theme": t["theme"],
                "metric": f"贡献全部负面声量 {t['neg_share_of_all_neg']:.1%}",
                "action": t["action"],
            })

    # R2b：主题体系覆盖率告警 —— 这是「模型缺陷」，不是业务风险，必须单独拎出来
    other = next((t for t in theme_rows if t["theme"] == "其他"), None)
    if other and other["share"] >= 0.40:
        alerts.append({
            "level": "中",
            "type": "主题体系覆盖不足",
            "theme": "其他",
            "metric": f"「其他」占 {other['share']:.1%}（阈值 40%）",
            "action": "重构主题分类体系：先把「其他」里的高频文本抽样 100 条人工归因，"
                      "再据此增删主题类目",
        })

    if len(trend) >= 4:
        recent = trend[-3:]
        recent_rate = sum(d["neg_rate_w"] for d in recent) / len(recent)
        hist = trend[:-3]
        hist_rate = sum(d["neg_rate_w"] for d in hist) / len(hist) if hist else 0
        if recent_rate - hist_rate >= 0.10:
            alerts.append({
                "level": "中",
                "type": "近期负面趋势恶化",
                "theme": "全局",
                "metric": f"近3日加权负面率 {recent_rate:.1%} vs 前期 {hist_rate:.1%}",
                "action": "检查最近一次版本更新/活动投放后的社区反馈",
            })
    return alerts

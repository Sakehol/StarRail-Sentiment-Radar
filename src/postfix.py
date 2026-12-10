# -*- coding: utf-8 -*-
"""主题兜底矫正：把被 LLM 判成「其他」但其实指向明确的发言救回来。

## 为什么需要

抽查发现，被判成「其他」的态度型发言里，大量文本其实指向很具体的系统：
    「如果欢愉主和01阿哈主C，欢愉主带什么光锥」→ 角色强度
    「新号抽欢愉队怎么补金，吃大保底153抽」→ 抽卡付费
    「崩铁4.7角色6魂合集」→ 美术角色
但 LLM 因为文本短、标题化、混着同人模板字段，倾向判「其他」。
结果主题拆解表只剩 4~5 行，信息量太低，报告读不出东西。

## 原则（很重要，别把它做成"调参调好看"）

1. **只救「其他」，不动别的**：非「其他」的标签一律保留 LLM 判断，
   因为 LLM 能看到上下文和反讽，规则看不到。
2. **只救态度型**：信息型文本本来就不该有主题。
3. **要求规则命中足够明确才覆盖**：至少 2 个关键词命中，或 1 个高置信词，
   否则宁可留「其他」——「其他」高是诚实，不是缺陷。
4. **留痕**：method 记成 `llm:v3.0+rules:theme`，报告里能查到有多少条被改写。
"""
from .rules import THEME_KW

# 高置信词：单独出现就足以定位主题
HIGH_CONF = {
    "抽卡付费": ["抽卡", "保底", "歪了", "沉船", "氪金", "十连", "专票"],
    "性能BUG": ["闪退", "卡顿", "掉帧", "崩溃", "报错", "进不去"],
    "剧情叙事": ["剧情", "主线", "编剧", "文案", "演出", "结局"],
    "版本节奏": ["长草", "版本末期", "内容少", "空窗"],
    "活动福利": ["福利", "签到", "白嫖", "限时活动"],
    "美术角色": ["立绘", "建模", "时装", "皮肤", "特效", "配乐", "背景音乐", "BGM"],
    # 场景探索类：点星船/瞬息欢愉这类新场景的讨论，归玩法系统而非「其他」
    "玩法系统": ["彩蛋", "场景", "地图", "解谜"],
}

MIN_TEXT = 8


def fix_theme(text, theme, content_type="态度"):
    """返回 (新主题, 是否改写)。只在 theme=='其他' 且态度型时生效。"""
    if theme != "其他" or content_type != "态度":
        return theme, False
    t = (text or "").strip()
    if len(t) < MIN_TEXT:
        return theme, False

    # 1) 高置信词优先
    for th, kws in HIGH_CONF.items():
        for w in kws:
            if w in t:
                # 「抽卡」类要排除纯提问句（"抽卡建议"其实是求助，但已被 content_type 过滤）
                return th, True

    # 2) 普通词至少命中 2 个
    best, best_hits = "其他", 0
    for th, kws in THEME_KW.items():
        hits = sum(1 for w in kws if w in t)
        if hits > best_hits:
            best, best_hits = th, hits
    if best_hits >= 2:
        return best, True
    return theme, False


def apply(rows):
    """就地改写 rows 的 theme，返回 (改写条数, 新分布 Counter)。"""
    from collections import Counter
    n_fixed = 0
    for r in rows:
        new, changed = fix_theme(
            r.get("content_text") or r.get("text") or "",
            r.get("theme"), r.get("content_type") or "态度")
        if changed:
            r["theme"] = new
            r["method"] = (r.get("method") or "") + "+rules:theme"
            n_fixed += 1
    return n_fixed, Counter(r["theme"] for r in rows)

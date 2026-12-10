# -*- coding: utf-8 -*-
"""分类层：v2/v3 LLM 分类 + 规则兜底。

迭代设计（对应 docs/迭代记录.md）：
- v1.1 规则词典
- v2.0 LLM 单条 zero-shot（本次以 batch 形式，但提示词是 v2.0 的极简版）
- v2.1 加 JSON 容错与重试（llm.py 里已实现，这里可切换严格模式）
- v3.0 few-shot + 黑话锚点 + 分类体系微调（默认版本）
- v3.1 规则兜底（LLM 失败样本回落规则，保证 100% 覆盖率）
"""
import json
import random

from . import config as C
from .llm import classify_batch
from .rules import rule_classify

# ---------------- 提示词：三个版本的差异是"迭代记录"的核心素材 ----------------

SYS_V20 = """你是游戏社区舆情分析助手。对每条玩家发言判断情感倾向和讨论主题。
输出严格的 JSON 数组，不要任何解释文字。"""

USER_V20 = """判断下列 {n} 条玩家发言。
sentiment 取 positive/neutral/negative 之一；theme 取 {themes} 之一。

{items}

输出 JSON 数组，每项格式：
{{"i":序号,"sentiment":"...","theme":"..."}}"""

SYS_V30 = """你是《崩坏：星穹铁道》的资深社区运营分析师，正在为版本复盘做玩家舆情标注。

你的判断标准（务必遵守）：
1. 情感看的是「玩家对游戏内容的态度」，不是字面褒贬。「这版本没什么可玩的」是负向，不是中性。
2. 玩家自嘲、反讽、阴阳怪气（如「米哈游真是太良心了呢」）按真实情绪判负向。
3. 主题按「玩家在抱怨/称赞的是哪个系统」判定，不要按出现的名词判定。
   例：「活动送得太少了」→ 活动福利，而非版本节奏。
4. 只有确实没有具体指向的纯情绪发泄才归「其他」。
5. 情绪强度 1-5：1=轻描淡写，3=明确不满/满意，5=强烈愤怒或极度赞赏。
6. has_demand：这条发言是否包含可以被运营执行的具体诉求（建议加强/要求补偿/希望改进）。纯吐槽不算。
7. demand 字段：若有诉求，用不超过 20 字概括成一句运营能直接读懂的诉求；无诉求留空字符串。

输出必须是严格 JSON 数组，不要 Markdown 代码块，不要解释。"""

# few-shot：从真实语料里挑的典型样本（v3.0 新增）
FEWSHOT = [
    {"text": "这版本真的是长草，每天上线五分钟就没事干了",
     "out": {"sentiment": "negative", "theme": "版本节奏", "intensity": 4,
             "has_demand": 1, "demand": "增加版本中后期可玩内容"}},
    {"text": "阿哈这个角色强度有点超模了吧，配队起来伤害太离谱",
     "out": {"sentiment": "negative", "theme": "角色强度", "intensity": 3,
             "has_demand": 0, "demand": ""}},
    {"text": "米哈游真是太良心了呢，送二十抽还要我签到七天",
     "out": {"sentiment": "negative", "theme": "活动福利", "intensity": 4,
             "has_demand": 1, "demand": "福利发放不要捆绑签到任务"}},
    {"text": "这次主线剧情演出真的顶，阿哈那段笑着说话我起鸡皮疙瘩",
     "out": {"sentiment": "positive", "theme": "剧情叙事", "intensity": 5,
             "has_demand": 0, "demand": ""}},
    {"text": "异器盈界终于来了，等了好久，双倍掉落真的香",
     "out": {"sentiment": "positive", "theme": "活动福利", "intensity": 3,
             "has_demand": 0, "demand": ""}},
    {"text": "抽卡歪了三次才出，大保底吃满，这概率是不是有问题",
     "out": {"sentiment": "negative", "theme": "抽卡付费", "intensity": 4,
             "has_demand": 1, "demand": "公示并核查抽卡概率"}},
    {"text": "手机端进游戏一直闪退，4.7更新后就崩，优化一下吧",
     "out": {"sentiment": "negative", "theme": "性能BUG", "intensity": 4,
             "has_demand": 1, "demand": "修复移动端闪退问题"}},
    {"text": "1",
     "out": {"sentiment": "neutral", "theme": "其他", "intensity": 1,
             "has_demand": 0, "demand": ""}},
]


def _fmt_items(batch, with_slang=True):
    lines = []
    for i, it in enumerate(batch):
        t = it["text"].replace("\n", " ")[:500]
        if with_slang and it.get("slang"):
            lines.append(f'{i}. 原文：{t}\n   术语提示：{it["slang"]}')
        else:
            lines.append(f"{i}. {t}")
    return "\n".join(lines)


def build_user_prompt_v20(batch):
    return USER_V20.format(n=len(batch), themes="/".join(C.THEME_NAMES),
                           items=_fmt_items(batch, with_slang=False))


def build_user_prompt_v30(batch):
    shots = "\n".join(
        f'输入：{s["text"]}\n输出：{json.dumps(s["out"], ensure_ascii=False)}'
        for s in FEWSHOT[:5]
    )
    return f"""下面是已标注好的示例，请严格模仿其判断口径与输出格式：

{shots}

现在标注以下 {len(batch)} 条。逐条独立判断，输出 JSON 数组，每项包含
i / sentiment / theme / intensity / has_demand / demand 六个字段，
i 为下面条目的序号。

{_fmt_items(batch, with_slang=True)}

只输出 JSON 数组。"""


def _parse_one(obj, idx, batch):
    if not isinstance(obj, dict):
        return None
    sent = str(obj.get("sentiment", "")).lower().strip()
    if sent not in C.SENTIMENTS:
        sent = {"正": "positive", "负": "negative", "中": "neutral",
                "positive": "positive", "negative": "negative"}.get(sent, "neutral")
    theme = str(obj.get("theme", "")).strip()
    if theme not in C.THEME_NAMES:
        # 模糊匹配：LLM 可能输出"活动"而非"活动福利"
        for name in C.THEME_NAMES:
            if theme and (theme in name or name in theme):
                theme = name
                break
        else:
            theme = "其他"
    try:
        inten = int(obj.get("intensity", 3))
    except (TypeError, ValueError):
        inten = 3
    inten = max(1, min(5, inten))
    hd = obj.get("has_demand", 0)
    if isinstance(hd, str):
        hd = 1 if hd.strip().lower() in ("1", "true", "yes", "是") else 0
    has_demand = 1 if hd else 0
    demand = str(obj.get("demand", "") or "").strip()[:60]
    if not has_demand:
        demand = ""
    return {"sentiment": sent, "theme": theme, "intensity": inten,
            "has_demand": has_demand, "demand": demand}


def classify(items, mode="v3", conn=None, log=print, limit=None,
             on_batch=None, version=None, items_by_id=None):
    """对 items 分类，返回 {item_id: label}。mode: v1 | v2 | v3

    v3 失败样本自动回落规则（v3.1 兜底），保证覆盖率 100%。
    传 on_batch/version/items_by_id 时，每批完成即增量落库（防中断丢进度）。
    """
    if mode in ("v1", "v1.0"):
        out = {}
        for it in items:
            r = rule_classify(it["text"], use_v11=False)
            r["demand_llm"] = ""
            out[it["item_id"]] = r
        return out, {"mode": "v1.0", "fallback": 0}

    if mode in ("v1.1", "v11"):
        out = {}
        for it in items:
            r = rule_classify(it["text"], use_v11=True)
            r["demand_llm"] = ""
            out[it["item_id"]] = r
        return out, {"mode": "v1.1", "fallback": 0}

    todo = items[:limit] if limit else items
    if mode == "v2":
        sys_p, user_fn, stage, tag = SYS_V20, build_user_prompt_v20, "classify_v2", "llm:v2.0"
    else:
        sys_p, user_fn, stage, tag = SYS_V30, build_user_prompt_v30, "classify_v3", "llm:v3.0"

    def _parse_with_tag(obj, i):
        r = _parse_one(obj, i, todo)
        if r:
            r["method"] = tag
        return r

    log(f"  [LLM] mode={mode} 样本 {len(todo)} 条")
    if on_batch is None and conn is not None and version:
        _ibd = items_by_id or {it["item_id"]: it for it in todo}

        def on_batch(out):
            save_labels(conn, out, _ibd, version)
    res, meta = classify_batch(todo, sys_p, user_fn, _parse_with_tag,
                               stage=stage, conn=conn, log=log,
                               on_batch=on_batch)

    # 兜底：LLM 未覆盖的样本用规则补，保证 100% 有标签
    fallback = 0
    out = {}
    for it in todo:
        iid = it["item_id"]
        if iid in res:
            r = res[iid]
            r["method"] = tag
        else:
            r = rule_classify(it["text"], use_v11=True)
            r["method"] = "rule:fallback"
            fallback += 1
        r["demand_llm"] = r.get("demand", "") if r.get("method", "").startswith("llm") else ""
        out[iid] = r
    meta.update({"mode": mode, "fallback": fallback, "total": len(todo),
                 "llm_ok": len(res)})
    log(f"  [LLM] 完成：LLM 成功 {len(res)}，规则兜底 {fallback}")
    return out, meta


def save_labels(conn, labels, items_by_id, version):
    """写入 labels 表。"""
    rows = []
    for iid, lab in labels.items():
        it = items_by_id.get(iid) or {}
        rows.append((
            iid, version, str(hash(it.get("text", ""))), lab.get("sentiment"),
            lab.get("theme"), lab.get("intensity"), lab.get("has_demand", 0),
            lab.get("demand", ""), lab.get("demand_llm", ""), lab.get("method", ""),
        ))
    conn.executemany(
        "INSERT OR REPLACE INTO labels (item_id,version,text_hash,sentiment,theme,"
        "intensity,has_demand,demand,demand_llm,method) VALUES (?,?,?,?,?,?,?,?,?,?)",
        rows)
    conn.commit()
    return len(rows)

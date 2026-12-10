# -*- coding: utf-8 -*-
"""清洗层：去噪、去重、黑话归一。

运营视角的清洗不是"洗干净"，是"把噪音和信号分开"。
三类必须处理：
1. 机器噪声 —— 抽奖转发、纯表情、广告、签到打卡（占米游社很大比例）
2. 语言噪声 —— 游戏黑话（长草/歪了/退环境/数值膨胀）
3. 结构噪声 —— 同一帖被多关键词重复搜到（post_id 去重已解决）、
                引用块/话题标签残留
"""
import re
from collections import Counter

from .metrics import weighted_volume

# 黑话 -> 标准表述。这张表是 v1.1 迭代的核心产物，
# 也是后面既做规则分类、又喂给 LLM 做上下文锚点的关键。
SLANG = {
    "长草": "版本内容少、无内容可玩",
    "把草": "版本内容少",
    "歪了": "抽卡没抽到目标角色",
    "歪": "抽卡偏离目标",
    "退环境": "角色强度跟不上、被新角色淘汰",
    "强度膨胀": "数值膨胀",
    "数值膨胀": "数值膨胀、新角色强于旧角色",
    "Meta": "强度环境",
    "meta": "强度环境",
    "超模": "强度过强、影响平衡",
    "下水道": "角色强度极低",
    "刮痧": "伤害过低",
    "毕业": "角色养成完成",
    "满命": "抽满命座（高额付费）",
    "月卡党": "低付费玩家",
    "白嫖": "零付费玩家",
    "沉船": "抽卡全部失败",
    "出货": "抽到目标角色",
    "保底": "抽卡保底机制",
    "大保底": "必定获得当期角色的保底",
    "小保底": "50%概率的保底",
    "自选": "自选道具/角色",
    "智识": "命途：智识",
    "虚无": "命途：虚无",
    "毁灭": "命途：毁灭",
    "存护": "命途：存护",
    "同谐": "命途：同谐",
    "欢愉": "命途：欢愉",
    "记忆": "命途：记忆",
    "巡猎": "命途：巡猎",
    "丰饶": "命途：丰饶",
    "阿哈": "4.7 新五星角色星神★阿哈",
    "奇缘星魂": "4.7 新养成系统",
    "异器盈界": "4.7 遗器双倍活动",
    "货币战争": "常驻玩法",
    "遗器": "装备系统",
    "光锥": "武器系统",
    "星琼": "游戏内货币（抽卡资源）",
    "专票": "限定池抽卡券",
    "通票": "常驻池抽卡券",
    "开拓者": "玩家自称",
    "老米": "米哈游（玩家对其的称呼）",
    "米桑": "米哈游（含调侃）",
    "哈基米": "玩家圈昵称",
    "前瞻": "版本前瞻直播",
    "爆料": "未公开信息泄露",
    "内鬼": "爆料者",
    "抬轿": "抽取当期角色以支持流水",
    "流水": "营收数据",
    "复刻": "旧角色重新开放抽取",
    "活动": "限时活动",
    "周本": "周常副本",
    "深渊": "忘却之庭/虚构叙事等高难内容",
    "混沌": "混沌回忆",
    "虚构": "虚构叙事",
    "末日": "末日幻影",
}

# 纯噪音模式：抽奖、打卡、广告、纯表情
NOISE_PATTERNS = [
    r"^[\s\W]*$",                          # 空/纯符号
    r"^[\U0001F300-\U0001FAFF\s]+$",       # 纯 emoji
    r"(转发|抽奖|中奖|关注.*?私信|点击.*?领取|扫码)",
    r"(签到|打卡|每日一水|水一贴|水贴|经验\+3)",
    r"(代充|代练|售卖|交易|低价|私聊|加群|QQ群|vx|微信)",
    r"(沙发|板凳|顶|路过|mark|收藏了)",
    r"^(哈+|啊+|1+|6+|草+|\?+)$",
]

# 含这些片段的帖子，几乎一定是抽奖/活动转发贴，不是舆论文本
NOISE_TITLE_PATTERNS = [
    r"【.*?活动】", r"抽奖", r"获奖名单", r"中奖公示", r"名单公布",
    r"兑换码", r"版本更新说明", r"更新公告", r"维护公告", r"补偿公告",
]

_HASHTAG_RE = re.compile(r"#[^#\s]{1,20}#")
_AT_RE = re.compile(r"@[\w\u4e00-\u9fa5-]{1,20}")
_URL_RE = re.compile(r"https?://\S+")
_BRACKET_EMOJI = re.compile(r"\[[^\]]{1,8}\]")   # 米游社表情占位符
_REPEAT_RE = re.compile(r"(.)\1{4,}")            # 哈哈哈哈哈哈


def normalize(text: str) -> str:
    """文本归一：去 @/话题/URL/表情占位、压重复字符。"""
    if not text:
        return ""
    t = _URL_RE.sub(" ", text)
    t = _HASHTAG_RE.sub(" ", t)
    t = _AT_RE.sub(" ", t)
    t = _BRACKET_EMOJI.sub(" ", t)
    t = _REPEAT_RE.sub(r"\1\1\1", t)
    t = re.sub(r"[ \t\u3000]+", " ", t)
    return t.strip()


def is_noise(text: str, subject: str = "") -> tuple:
    """判断是否为噪音。返回 (是否噪音, 原因)。"""
    t = (text or "").strip()
    if len(t) < 6:
        return True, "too_short"
    for pat in NOISE_PATTERNS:
        if re.search(pat, t[:60], flags=re.I):
            return True, "noise_pattern"
    for pat in NOISE_TITLE_PATTERNS:
        if re.search(pat, subject or ""):
            return True, "announcement"
    # 中文字符占比过低（多为表情/符号堆砌）
    cn = len(re.findall(r"[\u4e00-\u9fa5]", t))
    if cn < 5 or cn / max(len(t), 1) < 0.25:
        return True, "low_chinese"
    # 同一字符重复占比过半（"啊啊啊啊"类）
    if t:
        top = Counter(t).most_common(1)[0][1]
        if top / len(t) > 0.5:
            return True, "repeated_char"
    return False, ""


def annotate_slang(text: str) -> str:
    """给文本附加黑话释义（供 LLM 阅读，不改变原文）。"""
    hits = [f"{k}={v}" for k, v in SLANG.items() if k in text]
    if not hits:
        return ""
    return "；".join(hits[:8])


def build_corpus(conn, version: str):
    """从库里拉出帖子与评论，清洗后写入 processed 表（临时视图用）。

    返回 (items, dropped) —— items 为待分类文本列表，dropped 为被丢弃统计。
    """
    dropped = Counter()
    items = []

    rows = conn.execute(
        "SELECT * FROM posts WHERE version=?", (version,)).fetchall()
    for r in rows:
        subject = normalize(r["subject"])
        body = normalize(r["content_text"])
        text = (subject + "。" + body).strip("。") if subject else body
        # 帖子太短但回复多 -> 说明标题本身就是观点，保留
        bad, why = is_noise(text, r["subject"])
        if bad and r["reply_num"] < 20:
            dropped[why] += 1
            continue
        items.append({
            "item_id": f"post:{r['post_id']}",
            "kind": "post",
            "post_id": r["post_id"],
            "version": version,
            "text": text[:1200],
            "subject": subject,
            "weight": weighted_volume(r["reply_num"] or 0, r["like_num"] or 0),
            "created_at": r["created_at"],
            "reply_num": r["reply_num"] or 0,
            "like_num": r["like_num"] or 0,
            "slang": annotate_slang(text),
        })

    crows = conn.execute(
        "SELECT * FROM comments WHERE version=?", (version,)).fetchall()
    for r in crows:
        text = normalize(r["content_text"])
        bad, why = is_noise(text)
        if bad:
            dropped[why] += 1
            continue
        items.append({
            "item_id": f"comment:{r['comment_id']}",
            "kind": "comment",
            "post_id": r["post_id"],
            "version": version,
            "text": text[:800],
            "subject": "",
            "weight": 1.0,
            "created_at": r["created_at"],
            "reply_num": 0,
            "like_num": 0,
            "slang": annotate_slang(text),
        })

    return items, dropped


def dedupe(items):
    """近似去重：前缀 40 字完全相同视为重复（水军/复读）。

    返回 (去重后列表, 重复条数)。
    """
    seen = set()
    out = []
    n_dup = 0
    for it in items:
        key = re.sub(r"[\s\W]", "", it["text"])[:40]
        if key and key in seen:
            n_dup += 1
            continue
        if key:
            seen.add(key)
        out.append(it)
    return out, n_dup

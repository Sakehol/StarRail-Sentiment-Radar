# -*- coding: utf-8 -*-
"""全局配置：路径、采集参数、版本窗口、LLM provider。

设计原则：
1. 所有可调参数集中在此，改行为不用翻代码。
2. LLM provider 可插拔 —— 免费档 / 自有 API key 档一行切换。
"""
import os
from pathlib import Path

# ---------- 路径 ----------
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
OUTPUT = ROOT / "output"
FIGURES = OUTPUT / "figures"
DOCS = ROOT / "docs"
EVAL = ROOT / "eval"
DB_PATH = DATA / "starrail.db"

for _p in (RAW, PROCESSED, OUTPUT, FIGURES, DOCS, EVAL):
    _p.mkdir(parents=True, exist_ok=True)

GAME = "崩坏：星穹铁道"
TODAY = os.environ.get("SR_TODAY", "2026-12-10")

# ---------- 版本窗口（用于对照组分析） ----------
# 4.7「此刻，将群星付之一笑」：2026/11/11 06:00 更新 -> 2026/12/23 06:00 结束
#    分析截止日取 2026-12-10（今天），即版本中期偏后的截面
# 4.6「月升之前，与兽共舞」：2026/09/28 06:00 更新 -> 2026/11/11 06:00 结束
#    窗口取首个完整自然日到版本结束前一日，与 4.7 同长度口径（30 天 vs 30 天）
VERSIONS = {
    "4.7": {"start": "2026-11-11", "end": "2026-12-10",
            "label": "此刻，将群星付之一笑"},
    "4.6": {"start": "2026-09-28", "end": "2026-11-10",
            "label": "月升之前，与兽共舞"},
}
TARGET_VERSION = "4.7"

# ---------- 采集参数 ----------
# 米游社 BBS
MIYOUSHE_API = "https://bbs-api.mihoyo.com"
MIYOUSHE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"
    ),
    "Referer": "https://bbs.mihoyo.com/",
    "Accept": "application/json",
}
# 星铁 gids=6；forum_id 52=综合讨论区 61=攻略区 53=官方公告
SR_GIDS = 6
SR_FORUMS = [52, 61]

# 搜索关键词：v1.0 用泛词，v1.1 起改用「版本专属实体词」。这是采集层最关键的一次迭代。
#
# 迭代记录（采集侧）：
#   v1.0 泛词：「星穹铁道 4.7」「星铁 剧情」等 9 个泛化关键词，每词 12 页。
#        实测命中率极低：[星铁 剧情] 12 页仅 5 条在 4.7 窗口内，9 个词合计不到 60 条。
#        原因：米游社 searchPosts 是标题/正文全文检索，泛词召回的是全站历史帖子，
#        last_id 翻页只会往更早的时间走，翻到第 12 页时已回到 2026-08 甚至 2024 年。
#   v1.1 版本实体词：改用只会在该版本出现的实体（新角色名/新场景名/新活动名/版本号）。
#        每个实体词天然带时间锚定，实测 30 个词 4 页/词拿到 917 条 4.7 窗口内唯一帖子，
#        命中率从 ~3% 提升到 ~40%，且覆盖面从「只有标题含泛词」扩展到「正文提到任一实体」。
SEARCH_KEYWORDS = [
    # 版本核心概念
    "阿哈", "星神阿哈", "欢愉", "4.7版本", "星铁4.7", "崩铁4.7", "星铁新版本",
    # 新场景/新玩法
    "点星船", "瞬息欢愉", "二相乐园", "当第一声阿哈响起",
    "奇缘星魂", "奇缘星幕", "货币战争", "入画奇航", "奇库寻遗",
    # 版本活动
    "群星乐透", "万象和鸣", "幻乐秀场", "绒绒号", "星际和平盛典", "成名之路",
    "归寂的馈赠", "异器盈界", "魔术请柬",
    # 角色/养成
    "椒丘", "贪饕",
    # 玩家情绪侧（量小但信号强，保留）
    "星铁长草", "星铁退环境", "星铁数值膨胀",
]
# 4.6 对照组：同样用 4.6 的版本实体词（真珠/生研院/月升之前/…）
SEARCH_KEYWORDS_46 = [
    "真珠", "月升之前", "生研院", "4.6版本",
    "爱幽灵与机器人", "一镜到底", "星际幻宠", "星际碰碰",
    "云边拾暖", "月待花时", "千冶刃", "绯英",
]
SEARCH_PAGES = 4           # 每关键词翻页数（版本实体词 4 页即可覆盖该实体的全部讨论）
SEARCH_PAGE_SIZE = 20
REQUEST_SLEEP = 0.55       # 基础请求间隔（秒），礼貌抓取
MAX_POSTS_47 = 760         # 4.7 目标帖子数
MAX_POSTS_46 = 420         # 4.6 对照目标帖子数
REPLY_MIN_COUNT = 4        # 回复数 >= 此值才抓评论（把请求预算花在热帖上）
REPLY_MAX_PAGES = 3        # 每个帖子最多抓几页评论
REPLY_TARGET = 2400        # 4.7 目标评论数
REPLY_TARGET_46 = 1200

# 时间窗口过滤：只保留窗口内的帖子（用帖子 created_at 判断）
WINDOW_47 = VERSIONS["4.7"]
WINDOW_46 = VERSIONS["4.6"]

# B站：只做「热度/声量」侧信号，不做文本（评论接口每视频硬限 3 条，已实测）
BILI_ENABLED = True
BILI_KEYWORD = "崩坏星穹铁道 4.7"
BILI_KEYWORD_46 = "崩坏星穹铁道 4.6"
BILI_VIDEO_LIMIT = 40

# ---------- LLM ----------
# provider: pollinations(免费无key) | openai(自有key) | none(仅规则)
LLM_PROVIDER = os.environ.get("SR_LLM_PROVIDER", "pollinations")
LLM_CONFIG = {
    "pollinations": {
        "base_url": "https://text.pollinations.ai/openai",
        "api_key": None,
        "model": "openai",
        "timeout": 60,
        "max_retry": 3,
    },
    "openai": {
        "base_url": os.environ.get("SR_OPENAI_BASE", "https://api.openai.com/v1"),
        "api_key": os.environ.get("SR_OPENAI_KEY", ""),
        "model": os.environ.get("SR_OPENAI_MODEL", "gpt-4o-mini"),
        "timeout": 60,
        "max_retry": 3,
    },
}
LLM_BATCH_SIZE = 24        # 单次请求压几条文本（32 条起会撞 max_tokens 截断）
LLM_CONCURRENCY = 1        # 免费额度下必须串行
LLM_MIN_INTERVAL = 46.0    # 相邻请求最小间隔秒数（免费层限 1 次/45s）
LLM_DAILY_CAP = 4000       # 单次运行最多调用多少条样本，防止意外烧钱

# ---------- 分类体系（运营视角） ----------
SENTIMENTS = ["positive", "neutral", "negative"]
SENTIMENT_CN = {"positive": "正向", "neutral": "中性", "negative": "负向"}

# 主题 -> 运营动作。分类名不是重点，映射到的动作才是。
THEMES = {
    "角色强度":   {"desc": "角色战斗力、配队、数值膨胀、退环境、meta", "action": "版本平衡复盘 / 后续调整沟通节奏"},
    "抽卡付费":   {"desc": "抽卡概率、保底、歪了、氪金、礼包定价", "action": "商业化节奏 / 付费舆情风险预警"},
    "剧情叙事":   {"desc": "主线剧情、角色塑造、编剧、演出、文案", "action": "内容质量复盘 / 编剧与演出反馈"},
    "活动福利":   {"desc": "活动玩法、奖励数量、送的东西、肝度", "action": "福利投放节奏 / 活动性价比校准"},
    "版本节奏":   {"desc": "长草期、内容量少、更新慢、版本空窗", "action": "版本节奏规划（星铁最高频痛点）"},
    "玩法系统":   {"desc": "货币战争、遗器、奇缘星魂、模拟宇宙等系统机制", "action": "玩法调优优先级排序"},
    "性能BUG":    {"desc": "闪退、卡顿、掉帧、bug、卡池异常、连不上", "action": "转技术侧工单 / 修复优先级"},
    "美术角色":   {"desc": "立绘、建模、皮肤时装、角色设计", "action": "美术方向 / 商业化皮肤反馈"},
    "运营服务":   {"desc": "客服、活动规则、补偿、封号、官方态度", "action": "运营服务体验改进"},
    "其他":       {"desc": "无明确指向的纯情绪、灌水", "action": "不进入诉求分析"},
}
THEME_NAMES = list(THEMES.keys())

# 情绪强度 1-5
INTENSITY_RANGE = (1, 5)

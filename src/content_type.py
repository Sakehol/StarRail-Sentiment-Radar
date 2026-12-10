# -*- coding: utf-8 -*-
"""语料结构分析：把「信息型」发言和「态度型」发言分开。

## 为什么需要这一层

第一版报告直接拿全部 1543 条算情感分布，结论是「中性 70%，一切正常」。
逐条读原文后发现这是个假象：

    米游社的版本讨论区里，大量帖子是攻略、考据、求助、成就记录、版本资讯。
    这类文本天然不带情绪 —— 它不表达"我喜欢/我讨厌"，它表达"我卡在这了/我给你讲讲"。
    把它们混进分母，等于用一堆"没意见"稀释掉少量"有意见"，
    最终得到"负面率 7%"这种让运营误判安全的数字。

## 所以这一层做两件事

1. `content_type()` 用功能意图（这条发言想干什么）判定 **信息型 / 态度型**。
   注意判的是意图，不是"有没有情绪词"。
2. `annotate()` 给每条打标，报告里先把两类的量分开报，
   再把情感/主题分析限定在态度型子集上。

这不是为了把数字做好看 —— 分开之后态度型子集的负面率会**变高**，
更接近运营真正该警惕的水平。
"""
import re

# 提问 / 求助
_HELP = [
    r"[?？]", r"在哪里", r"怎么(配|搭|打|选|过|办|弄|做)", r"求(问|助|教|带|个)",
    r"有没有(人|大佬)", r"萌新(求|问)", r"大佬(们)?(我|帮|指)",
    r"请问", r"想(问|知道)", r"该(抽|练|选)谁", r"值得(抽|练)吗",
    r"谁能(告诉|帮)", r"选(哪个|什么)", r"不知道(该|要)", r"求助", r"求指教",
    r"互助", r"留言互", r"求带", r"回坑", r"回坑求", r"回归求",
    r"怎么(选|挑)", r"求推荐", r"推荐?(选|哪个)",
]

# 攻略 / 养成 / 打法
_GUIDE = [
    r"配队", r"词条", r"遗器", r"光锥(选|推|搭)", r"刷(取|本|遗器)",
    r"打法", r"作业", r"速(刷|通)", r"满分", r"满星", r"通关(阵容|配置)",
    r"攻略", r"机制(解析|讲)", r"思路", r"教学", r"实测", r"手法",
    r"面板", r"毕业", r"强度(对比|分析)", r"阵容", r"配装", r"循环",
    r"解密", r"解谜", r"乐谱", r"位置", r"获得方法", r"获取方法", r"在哪(里|拿)",
    r"怎么(去|拿|解|开|找)", r"坐标", r"路线", r"顺序", r"步骤",
    r"打法(分享|整理)", r"上分", r"配装(推荐)", r"代肝",
]

# 考据 / 整理 / 科普
_LORE = [
    r"考据", r"猜测", r"推测", r"汇总", r"一览", r"解析", r"整理",
    r"科普", r"盘点", r"梳理", r"时间线", r"关系图", r"剧情(解析|整理|梳理)",
    r"伏笔", r"细节", r"到底(是|怎么)", r"考据党", r"世界观", r"设定",
    r"是谁", r"为什么(会|要)", r"含义", r"寓意", r"原型", r"梗(来源|科普)",
]

# 资讯 / 搬运 / 官方
_NEWS = [
    r"更新说明", r"版本更新", r"公告", r"前瞻(直播)?", r"预告",
    r"搬运", r"情报", r"官方(发布|公告|消息)", r"活动(说明|规则)",
    r"补偿", r"停服(维护)?", r"卡池(信息|一览)", r"新版本(内容|信息)",
    r"联动", r"周边", r"一番赏", r"发售", r"上线(时间)?", r"开服",
    r"维护(公告)?", r"预约", r"新闻",
    # 回归邀请码 / 兑换码 / CG 搬运 / 前瞻直播
    r"邀请码", r"助力回归", r"兑换码", r"激活码", r"回归码",
    r"CG", r"版本CG", r"PV", r"EP\b", r"主题曲", r"OP\b", r"ED\b",
    r"直播(回放|录像)", r"录播", r"预告片", r"演示",
    # 汇总型内容：满赠总览、活动一览、版本汇总
    r"满赠", r"总览", r"一览表", r"汇总表", r"清单", r"目录",
    r"时间[:：]", r"版本[:：]", r"起止", r"截止",
]

# 记录 / 晒 / 成就
_REC = [
    r"成就", r"宝箱", r"全收集", r"收集(贴|记录|向)", r"记录", r"盘点",
    r"图鉴", r"查漏", r"补漏", r"第一次", r"终于(出|过|满)", r"晒",
    r"进度", r"打卡", r"统计", r"纪念", r"爽局", r"开门",
    r"多少(发|抽)", r"抽(到|了|数)", r"出货", r"毕业(了)?",
    r"通关(纪念)?", r"满星(纪念)?", r"A\d+-\d+", r"第\S{1,3}章",
    r"图集", r"壁纸", r"截图", r"录屏", r"合集", r"存档",
    # 抽卡记录 / 凑齐 / 出货炫耀
    r"凑齐", r"全齐", r"三金", r"满命", r"满精", r"第\d+发",
    r"\d+抽(出|到)", r"保底", r"大保底", r"小保底", r"歪了",
    r"面板分享", r"毕业面板", r"伤害测试",
    # 打局过程记录：第N把 / 猜猜 / 这局
    r"第[一二三四五六七八九十\d]+(把|局|次)", r"猜猜", r"这局",
    r"开了?\S{0,4}号", r"新号", r"小号", r"大号",
]

# 二创 / 同人
_CREATE = [
    r"二创", r"同人", r"手书", r"小说", r"假如", r"脑洞", r"画了",
    r"厨力", r"文(章|楼)", r"诗", r"曲", r"翻唱", r"cos",
    # 米游社同人投稿的标准模板字段（作品标题/作者名/作品描述/UID 几乎必现）
    r"作品标题", r"作者名", r"作品描述", r"岩彩画", r"集绘", r"群星集",
    r"手指舞", r"捏人", r"描改", r"MMD", r"剪辑", r"配音", r"填词",
    r"涂鸦", r"立绘", r"插画", r"短漫", r"条漫", r"连载", r"投稿",
    r"CAST", r"cast", r"分镜", r"配音表", r"字幕", r"翻配", r"混剪",
    r"全员", r"群像", r"手书", r"原创曲", r"翻填",
]

# 明确的态度表达（反向保护：出现足够多态度词，即使含攻略/考据词也算态度型）
_ATTITUDE = [
    r"垃圾", r"恶心", r"呕吐", r"退(游|坑)", r"弃坑", r"失望", r"后悔",
    r"无语", r"摆烂", r"吃相", r"智障", r"脑残", r"烂", r"差评", r"骂",
    r"受不了", r"破防", r"难受", r"离谱", r"良心", r"太(好|棒|香|爽)了",
    r"笑死", r"乐死", r"真心(觉得)?", r"哭(了|死)", r"答辩", r"劝退",
    r"香", r"值(得|了)", r"坑", r"难绷", r"绷不住", r"抽象", r"逆天",
]

_CATS = [
    ("求助", _HELP),
    ("攻略", _GUIDE),
    ("考据", _LORE),
    ("资讯", _NEWS),
    ("记录晒", _REC),
    ("二创", _CREATE),
]
_CATS_RE = [(name, [re.compile(p) for p in pats]) for name, pats in _CATS]
_ATT_RE = [re.compile(p) for p in _ATTITUDE]

INFO_TYPES = [name for name, _ in _CATS]
ATTITUDE_TYPE = "态度"


def _count(res, text):
    return sum(1 for r in res if r.search(text))


def classify_content_type(text, subject=""):
    """返回 (类型, 命中说明)。

    类型 ∈ {求助, 攻略, 考据, 资讯, 记录晒, 二创, 态度}
    规则优先级：
        1. 态度词 ≥2 个 → 态度（强态度压过一切功能词）
        2. 六个功能类里命中数最多的 → 该类（平票按 HELP > GUIDE > LORE > NEWS > REC > CREATE）
        3. 无命中 → 态度（默认：不带明确功能意图的短文本，就是随口表达）
    """
    full = f"{subject or ''} {text or ''}".strip()
    if not full:
        return "态度", "空文本默认态度"

    att = _count(_ATT_RE, full)
    if att >= 2:
        return "态度", f"态度词 {att} 个"

    scored = []
    for name, res in _CATS_RE:
        c = _count(res, full)
        if c:
            scored.append((c, name))

    if not scored:
        # 极短且无任何功能词/态度词的文本，多半是标题、角色名、口令刷屏，
        # 不是"在表态"。判为「记录晒」而不是「态度」，避免污染情绪分母。
        stripped = re.sub(r"\s+", "", text or "")
        if len(stripped) <= 12 and not re.search(r"[，。！？、；：,.!?;:]", stripped):
            return "记录晒", "极短无功能词，按刷屏/标题处理"
        return "态度", "无功能意图词"

    scored.sort(key=lambda x: (-x[0], INFO_TYPES.index(x[1])))
    best_c, best_name = scored[0]

    # 单个弱命中 + 有 1 个态度词 → 判态度（如"宝箱开出来好开心啊"）
    if best_c == 1 and att >= 1 and best_name in ("求助", "记录晒"):
        return "态度", f"{best_name}弱命中 + 态度词"

    return best_name, f"{best_name}命中 {best_c}"


def annotate(items):
    """给语料打 content_type 字段，返回分布 Counter。"""
    from collections import Counter
    cnt = Counter()
    for it in items:
        ct, _why = classify_content_type(it.get("text", ""), it.get("subject", ""))
        it["content_type"] = ct
        cnt[ct] += 1
    return cnt


def split_stats(items, label_key="sentiment"):
    """按 content_type 分组统计标签分布，供报告用。"""
    from collections import Counter, defaultdict
    out = defaultdict(Counter)
    for it in items:
        lab = it.get(label_key)
        if lab is None:
            continue
        out[it.get("content_type", "态度")][lab] += 1
    return dict(out)

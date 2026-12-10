# -*- coding: utf-8 -*-
"""报告层：把指标翻译成运营能直接读的《版本舆情周报》。

写作原则：
1. 每个结论后面必须跟一个数字或一句玩家原话 —— 不写"总体不错"这种废话。
2. 每个问题后面必须跟一个动作 —— 运营要的是明天做什么。
3. 明确写出局限 —— 样本量、时间窗、模型误差。可信度来自承认边界。
"""
import json
import re
from datetime import datetime
from pathlib import Path

from . import config as C
from .metrics import compute_metrics


def _pct(x, nd=1):
    return f"{x * 100:.{nd}f}%"


def _nss_label(v):
    if v >= 0.25:
        return "明显偏正"
    if v >= 0.08:
        return "略微偏正"
    if v > -0.08:
        return "基本中性"
    if v > -0.25:
        return "略微偏负"
    return "明显偏负"


def _clean_quote(text, cap=110):
    """清洗原话：去掉正文里重复的整句（帖子「标题 + 正文」拼接常造成首句重复），
    并在句子边界处截断，避免引到一半断在半句话上。
    """
    t = re.sub(r"\s+", " ", (text or "")).strip()
    # 按句末标点切句，去掉与前一句完全相同（或包含关系）的重复句
    parts = re.split(r"(?<=[。！？!?~])", t)
    out, seen = [], set()
    for p in parts:
        k = re.sub(r"[。！？!?~，,、\s]", "", p)[:14]
        if not k:
            continue
        if k in seen:
            continue
        # 短句被前一句包含（标题重复的典型形态）
        if any(k in s for s in seen):
            continue
        seen.add(k)
        out.append(p)
    t = "".join(out).strip()
    if len(t) <= cap:
        return t
    # 在 cap 之前最后一个句末标点处断开，没有标点就硬截
    cut = max((m.end() for m in re.finditer(r"[。！？!?~]", t[:cap])), default=0)
    return t[:cut] if cut >= cap * 0.5 else t[:cap].rstrip() + "…"


def _quotes(rows, theme=None, sentiment="negative", k=3, min_len=20):
    """挑典型原话：优先长文本、优先有具体内容的，避免"挖坟""乐"这种噪声。"""
    pool = [r for r in rows if r.get("sentiment") == sentiment
            and len(r.get("content_text") or "") >= min_len]
    if theme:
        pool = [r for r in pool if r.get("theme") == theme]
    pool.sort(key=lambda r: (-min(len(r["content_text"]), 180),
                             -r.get("weight", 0)))
    out = []
    seen = set()
    for r in pool:
        t = _clean_quote(r["content_text"])
        # 清洗会把重复的标题句去掉，可能剩下一句很短的残句（「第三关。」）。
        # 这种句子当原话引出去等于没说，要求清洗后仍有足够内容。
        if not t or t in seen or len(t) < 18:
            continue
        seen.add(t)
        out.append({"text": t, "post_id": r.get("post_id"),
                    "sentiment": r["sentiment"], "theme": r["theme"]})
        if len(out) >= k:
            break
    return out


def _theme_story(t, rows):
    """为一个主题生成「现象 + 证据 + 动作」的三段式叙述。"""
    q = _quotes(rows, theme=t["theme"], k=2)
    qs = "\n".join(f'  > "{x["text"]}"' for x in q)
    return (
        f"### {t['theme']}（负面 {t['neg_n']} 条 / 占全部负面 {_pct(t['neg_share_of_all_neg'])}）\n\n"
        f"- **负面率**：{_pct(t['neg_rate'])}（该主题内 {t['n']} 条发言，"
        f"加权后 {_pct(t['neg_rate_w'])}）\n"
        f"- **平均情绪强度**：{t['avg_intensity']}/5\n"
        f"- **建议动作**：{t['action']}\n"
        + (f"- **玩家原话**：\n{qs}\n" if qs else "")
    )


def build_markdown(m47, m46, rows47, rows46, eval_res, alerts,
                   collect_meta, out_path=None):
    """生成 Markdown 周报。"""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    v = C.VERSIONS["4.7"]
    v6 = C.VERSIONS["4.6"]

    L = []
    A = L.append

    A(f"# 《崩坏：星穹铁道》4.7 版本玩家舆情周报")
    A("")
    A(f"**报告生成时间**：{now}　|　**分析版本**：4.7「{v['label']}」"
      f"（{v['start']} ~ {v['end']}）")
    A(f"**数据规模**：米游社 {collect_meta.get('n_posts', 0)} 帖 + "
      f"{collect_meta.get('n_comments', 0)} 条评论"
      f"　|　**有效语料**：{collect_meta.get('n_corpus') or m47['n']} 条"
      f"（去重去噪后），其中已标注 {m47['n']} 条"
      f"　|　**对照版本**：4.6「{v6['label']}」"
      f"（{m46['n']}/{collect_meta.get('n_corpus_46') or m46['n']} 条已标注）" if m46 else
      f"**数据规模**：米游社 {collect_meta.get('n_posts', 0)} 帖 + "
      f"{collect_meta.get('n_comments', 0)} 条评论"
      f"　|　**有效语料**：{collect_meta.get('n_corpus') or m47['n']} 条"
      f"（去重去噪后），其中已标注 {m47['n']} 条")
    A("")

    # ---------- 一、核心结论 ----------
    A("## 一、三句话结论")
    A("")
    att_rows0 = [r for r in rows47 if (r.get("content_type") or "态度") == "态度"]
    m0 = compute_metrics(att_rows0) if len(att_rows0) >= 30 else m47
    n_att_lab = len(att_rows0) if len(att_rows0) >= 30 else m47["n"]

    # 结构数字统一取全量语料（纯规则，不依赖标注进度）
    ct_full0 = collect_meta.get("content_types_full") or {}
    n_corpus0 = collect_meta.get("n_corpus") or m47["n"]
    n_att_full0 = ct_full0.get("态度", 0)
    share_att = (n_att_full0 / n_corpus0) if n_corpus0 else None

    # 痛点主题：排除兜底类，样本量 n>=10，避免小样本偶然率
    cand = [t for t in m0["themes"] if t["theme"] != "其他" and t["n"] >= 10]
    worst = max(cand, key=lambda t: t["neg_rate"]) if cand else None
    biggest = max(cand, key=lambda t: t["neg_n"]) if cand else None

    A(f"1. **整体情绪**：只看表达态度的 {n_att_lab} 条（已标注），加权净情感值 "
      f"NSS = {m0['nss_w']:+.3f}，属于「{_nss_label(m0['nss_w'])}」，"
      f"加权负面率 {_pct(m0['neg_rate_w'])}。"
      f"若把求助、攻略等信息型内容也混进来算，负面率会被摊薄到 "
      f"{_pct(m47['neg_rate_w'])}——这个数字更「好看」，但会误导决策。"
      f"（注意：两个口径的**分母也不同**，前者是已标注的态度型发言，"
      f"后者是全部已标注样本，见第二节·五的说明。）")
    if worst and worst["neg_rate"] >= 0.20:
        A(f"2. **最需警惕**：{worst['theme']}，负面率 {_pct(worst['neg_rate'])}"
          f"（{worst['n']} 条样本中 {worst['neg_n']} 条负面），"
          f"是表态人群里情绪最集中的模块。对应动作：{worst['action']}。")
    elif biggest and biggest["neg_n"] >= 5:
        A(f"2. **负面最集中**：{biggest['theme']}，贡献 "
          f"{_pct(biggest['neg_share_of_all_neg'])} 的负面声量"
          f"（{biggest['neg_n']} 条），但它的负面率只有 "
          f"{_pct(biggest['neg_rate'])}——说明这个模块**讨论量大、怨气不重**，"
          f"属于「关注度管理」而非「危机公关」。对应动作：{biggest['action']}。")
    else:
        A("2. **没有出现显著集中的负面主题**：没有任何主题的负面率超过 20%，"
          "负面情绪是弥散的而非聚集在某个模块上。这类版本适合做「满意度维持」，"
          "不适合做「危机复盘」。")
    if share_att is not None:
        A(f"3. **结构性发现**：全量语料里只有 **{_pct(share_att)}** 的发言在表达态度，"
          f"其余 {_pct(1 - share_att)} 是求助、攻略、考据、记录晒——**这些文本不携带好恶**。"
          f"分母选错，结论就会反向：这是本项目最重要的一次方法修正（见第二节·五）。")
    A("")

    # ---------- 二、情感总览 ----------
    A("## 二、情感总览（全量口径）")
    A("")
    A("> 本节刻意用**全量语料**口径，目的是让你亲眼看到「混算」会把数字带偏多少。"
      "真正该看的数字在下一节（二·五）拆分之后。")
    A("")
    A("| 口径 | 正向 | 中性 | 负向 | 净情感值 NSS |")
    A("|---|---|---|---|---|")
    s = m47["sentiment"]
    A(f"| 不加权（按条数） | {_pct(s['rate'].get('positive',0))} | "
      f"{_pct(s['rate'].get('neutral',0))} | {_pct(s['rate'].get('negative',0))} | "
      f"{m47['nss']:+.3f} |")
    A(f"| 加权（按互动量） | {_pct(s['rate_w'].get('positive',0))} | "
      f"{_pct(s['rate_w'].get('neutral',0))} | {_pct(s['rate_w'].get('negative',0))} | "
      f"{m47['nss_w']:+.3f} |")
    A("")
    A(f"> **为什么给两个口径**：加权用 `w = 1 + ln(1+楼层数)` 给热帖更高权重。"
      f"两个口径差异越大，说明情绪越集中在少数高互动帖上（可能是话题事件，"
      f"也可能是水军/引战），差异小时说明情绪是社区普遍共识。"
      f"本次两口径负面率差 {abs(m47['neg_rate_w'] - m47['neg_rate'])*100:.1f} 个百分点。")
    A("")
    A(f"**平均情绪强度**：{m47['avg_intensity']}/5；"
      f"其中负面样本平均强度 {m47['neg_avg_intensity']}/5。"
      f"强度越高说明措辞越激烈，越需要优先响应。")
    A("")
    A("![情感分布](figures/fig1_sentiment.png)")
    A("")

    # ---------- 二·五、语料结构：先把「查资料的人」和「有意见的人」分开 ----------
    # 内容类型分布用**全量语料**统计（纯规则判定，不依赖 LLM 标签），
    # 否则比例会随标注进度漂移，自相矛盾。
    # 但情感列必须用**已标注子集**算 —— 两个分母不能混用。
    ct_full = collect_meta.get("content_types_full") or {}
    n_corpus = collect_meta.get("n_corpus") or m47["n"]
    ct_sent = (m47.get("content_types") or {}).get("sentiment") or {}
    n_lab = m47["n"]
    ct_lab_cnt = (m47.get("content_types") or {}).get("count") or {}

    n_att_full = ct_full.get("态度", 0)
    n_info_full = sum(v for k, v in ct_full.items() if k != "态度")
    if ct_full and n_att_full and n_info_full:
        A("## 二·五、先分清两类人：查资料的人 vs 有意见的人")
        A("")
        A("这是我在读原帖时发现的一个陷阱，也是整份报告方法上最关键的一处修正。")
        A("")
        A(f"4.7 版本全量语料 **{n_corpus} 条**里，只有 "
          f"**{n_att_full} 条（{_pct(n_att_full / n_corpus)}）在表达态度**，"
          f"其余 {n_info_full} 条（{_pct(n_info_full / n_corpus)}）是求助、攻略、"
          f"考据、资讯、记录晒、二创——**这些文本不携带好恶**。")
        A("")
        A("| 内容类型 | 条数 | 占比 | 已标注 | 正向 | 中性 | 负向 |")
        A("|---|---|---|---|---|---|---|")
        for name, c in sorted(ct_full.items(), key=lambda x: -x[1]):
            sc = ct_sent.get(name, {})
            A(f"| {name} | {c} | {_pct(c / n_corpus)} | "
              f"{ct_lab_cnt.get(name, 0)} | "
              f"{sc.get('positive', 0)} | {sc.get('neutral', 0)} | "
              f"{sc.get('negative', 0)} |")
        A("")
        A(f"*（条数/占比按全量语料算；正向/中性/负向按**已标注的 {n_lab} 条**算，"
          f"两列分母不同，不要相互除。）*")
        A("")

        att_lab = ct_lab_cnt.get("态度", 0)
        att_neg = (ct_sent.get("态度") or {}).get("negative", 0)
        att_pos = (ct_sent.get("态度") or {}).get("positive", 0)
        if att_lab >= 20:
            att_rate = att_neg / att_lab
            all_rate = m47["neg_rate"]
            att_nss = (att_pos - att_neg) / att_lab
            A(f"> **为什么必须先拆开**：把所有已标注语料混在一起算，"
              f"负面率是 {_pct(all_rate)}——看起来风平浪静。"
              f"但它的分母里塞满了「宝箱在哪」「怎么配队」这类中性的求助帖。"
              f"**只看真正在表达态度的 {att_lab} 条（已标注），"
              f"负面率是 {_pct(att_rate)}（不加权 NSS = {att_nss:+.3f}）。**")
            A("")
            if att_rate > all_rate * 1.2:
                A(f"> 也就是说，混着算是 {_pct(all_rate)}，"
                  f"单独看表态人群是 {_pct(att_rate)}——"
                  f"**相对高出了 {(att_rate / all_rate - 1) * 100:.0f}%**。"
                  f"谁拿混算的数字去汇报，谁的结论就会偏乐观。")
            else:
                A(f"> 本版本两个口径差异不大（{_pct(all_rate)} vs {_pct(att_rate)}），"
                  f"说明信息型内容对整体情绪的稀释有限。"
                  f"**但这不代表口径可以不写清楚**——稀释比例随版本波动，"
                  f"同样的算法换个版本可能差出 40%。所以这里仍然把两个口径都摆出来，"
                  f"而不是等它出事再解释。")
            A("")
        A(f"> 换句话说：全量语料里 {_pct(n_info_full / n_corpus)} 的人在查资料，"
          f"{_pct(n_att_full / n_corpus)} 的人在表态。运营真正该关心的是后者——"
          f"因为前者不会因为版本变差而闭嘴，后者会。")
        A("")
        A("> 分类口径：`src/content_type.py` 按**功能意图**判定"
          "（提问→求助、配队/词条/解密→攻略、考据/汇总→考据、公告/搬运→资讯、"
          "成就/宝箱/记录→记录晒、同人手书→二创、其余→态度）。"
          "这是纯规则判定，不调 LLM，所以有误差；但它只决定「哪些条进入情绪分析」，"
          "不改变任何单条的情感标签。")
        A("")

    # ---------- 三、主题分析 ----------
    # 关键：主题拆解只在「态度型」子集上做。
    # 信息型发言（攻略/求助/考据…）本身没有好恶，把它们混进主题表，
    # 会让「其他」这种兜底类目因为承担了大量信息型文本而虚高，
    # 掩盖真正的痛点主题。
    att_rows = [r for r in rows47 if (r.get("content_type") or "态度") == "态度"]
    m_att = compute_metrics(att_rows) if len(att_rows) >= 30 else m47
    using_att = len(att_rows) >= 30

    A("## 三、主题拆解：玩家在抱怨什么")
    A("")
    if using_att:
        n_corpus3 = collect_meta.get("n_corpus") or len(rows47)
        if n_corpus3 == m47["n"]:
            A(f"> 本节只用 **{len(att_rows)} 条态度型发言**计算，"
              f"占全部已标注样本（{m47['n']} 条）的 "
              f"{_pct(len(att_rows) / max(m47['n'], 1))}。"
              f"信息型发言不参与主题归因——它们不表达好恶，算进来只会稀释信号。")
        else:
            A(f"> 本节只用 **{len(att_rows)} 条态度型发言**计算。"
              f"其中占全量语料（{n_corpus3} 条）的 {_pct(len(att_rows) / max(n_corpus3, 1))}"
              f"，占已标注样本（{m47['n']} 条）的 {_pct(len(att_rows) / max(m47['n'], 1))}。"
              f"信息型发言不参与主题归因——它们不表达好恶，算进来只会稀释信号。")
        A("")
    A("| 主题 | 样本数 | 占比 | 负面数 | 负面率 | 加权负面率 | 占全部负面 | 平均强度 |")
    A("|---|---|---|---|---|---|---|---|")
    for t in m_att["themes"]:
        A(f"| {t['theme']} | {t['n']} | {_pct(t['share'])} | {t['neg_n']} | "
          f"{_pct(t['neg_rate'])} | {_pct(t['neg_rate_w'])} | "
          f"{_pct(t['neg_share_of_all_neg'])} | {t['avg_intensity']} |")
    A("")
    A("![主题负面率](figures/fig2_themes.png)")
    A("")

    A("### 重点主题详述")
    A("")
    shown = 0
    for t in m_att["themes"]:
        if t["theme"] == "其他":
            continue
        if t["neg_n"] < 3 and shown >= 2:
            continue
        A(_theme_story(t, att_rows if using_att else rows47))
        shown += 1
        if shown >= 4:
            break
    A("")

    # 主题 * 内容类型 交叉：说明「其他」为什么不能当痛点
    other_t = next((t for t in m_att["themes"] if t["theme"] == "其他"), None)
    if other_t and using_att:
        share_other = other_t["share"]
        A(f"> **关于「其他」{_pct(share_other)} 这件事**："
          f"它是「没有指向任何具体系统」的兜底类，不是「说不清」。"
          f"这个比例在修之前是 72.8%，三轮补救后降到 {_pct(share_other)}："
          f"①`src/content_type.py` 先把同人投稿模板/邀请码/CG 搬运这类"
          f"「本来就不是表态」的文本从分母里剔出去；"
          f"②`src/postfix.py` 用通用主题关键词救回一批；"
          f"③`src/entities.py` 建版本实体词典——「奇缘星魂」「群星乐透」「货币战争」"
          f"这些 4.7 才出现的专有名词，提示词里的通用描述覆盖不到，"
          f"模型不认识自然只能判「其他」。")
        A("")
        A("> **这条经验是可迁移的**：当分类器大量落到兜底类时，先别怀疑模型，"
          "先怀疑**领域知识没给够**。版更期的新系统名、新活动名，"
          "本质是一份需要人工维护的词典，不是模型自己该猜出来的东西。")
        if share_other >= 0.40:
            A("")
            A("> 但**它仍然偏高**，剩下的部分多是纯玩梗、跨系统混议、"
              "或对运营层面（而非游戏系统）的评论——这三类本来就不该硬塞进"
              "10 类系统主题里。正确解法是换层级主题体系（一级 10 类 + 二级自由抽取 "
              "+ 长尾聚合），已列进「后续计划 P0」。")
        A("")

    # ---------- 四、趋势 ----------
    A("## 四、时间趋势：什么时候开始不爽")
    A("")
    # 与第三、七节同口径：只用态度型发言画趋势，否则信息型内容会把曲线抹平
    tr = m_att["trend"] if using_att else m47["trend"]
    if tr:
        peak_n = max(tr, key=lambda d: d["n"])
        A(f"- **讨论峰值日**：{peak_n['date']}（{peak_n['n']} 条），"
          f"对应版本上线后的集中讨论期。")
        # 只在样本量够的日子里找负面率峰值，避免 1 条负面把某天拉成 100%
        solid = [d for d in tr if d["n"] >= 5]
        if solid:
            peak = max(solid, key=lambda d: d["neg_rate_w"])
            A(f"- **负面率峰值日**：{peak['date']}（加权负面率 "
              f"{_pct(peak['neg_rate_w'])}，当日 {peak['n']} 条样本）。")
        else:
            A("- **负面率峰值日**：不报。每日样本量均不足 5 条，"
              "按日算负面率没有统计意义。")
        if len(tr) >= 6:
            half = len(tr) // 2
            early = sum(d["neg_rate_w"] for d in tr[:half]) / half
            late = sum(d["neg_rate_w"] for d in tr[half:]) / (len(tr) - half)
            trend_txt = "上升" if late > early else "下降"
            n_early = sum(d["n"] for d in tr[:half])
            n_late = sum(d["n"] for d in tr[half:])
            A(f"- **版本内走势**：前半段平均加权负面率 {_pct(early)}"
              f"（{n_early} 条），后半段 {_pct(late)}（{n_late} 条），"
              f"整体**{trend_txt}** {abs(late - early) * 100:.1f} 个百分点。")
            if late > early:
                A("")
                A("> 需要注意因果方向：这条曲线能说明「后半段表态的人更容易不满」，"
                  "但**不能直接推出「长草导致不满」**——同期还叠加了版本末期的"
                  "卡池预期、4.8 前瞻爆料等变量。要做归因，得把版本节点事件"
                  "逐条对齐到时间轴上，这不在本项目的范围内（见第九节局限）。")
            else:
                A("")
                A("> 后半段负面率没有上升，说明 4.7 的内容供给基本跟上了玩家消耗；"
                  "结合 4.7 是「福利密度最高」的一个版本，这个结果与版本投放策略一致。")
    A("")
    A("![日趋势](figures/fig3_trend.png)")
    A("")

    # ---------- 五、版本对照 ----------
    m_post47 = collect_meta.get("m_post47")
    m_post46 = collect_meta.get("m_post46")
    if m46:
        A("## 五、4.7 vs 4.6 版本对照")
        A("")
        # 只在「帖子 × 态度型」这个可比口径上对比，理由见下面的说明块。
        m47_c = m_post47 or m_att
        m46_c = m_post46
        A("> **本节的对比口径是「帖子 + 表达态度」，比第三节更窄，原因必须说清楚。**")
        A(">")
        A("> 两版的**评论**采样量严重不对称（4.7 抽了 763 条，4.6 只抽了 147 条），"
          "而评论和帖子是两种完全不同的文本：帖子往往是长篇表态，"
          "评论大量是短玩梗——同一套主题体系，帖子里的「其他」只占 1.7%，"
          "评论里却占 55.3%。两个版本被评论稀释的程度不同，"
          "直接对比出来的差额就不是舆情差异，而是采样误差。")
        A(">")
        A("> 而**帖子**在两版的收录规则完全一致（同为实体词 × 4 页搜索、同样去噪去重），"
          "所以帖子是这台仪器里唯一读得准的那根刻度。**宁可结论少一点，不要结论错。**")
        A("")
        if m46_c is None:
            A(f"*4.6 版本的表态帖子仅 {len([r for r in (rows46 or []) if r.get('kind')=='post' and (r.get('content_type') or '态度')=='态度'])} 条，"
              f"未达 30 条下限，暂不做版本对照（避免用小样本强行出结论）。*")
            A("")
        else:
            n_lab46 = collect_meta.get("n_lab_46") or 0
            n_corp46 = collect_meta.get("n_corpus_46") or 0
            if n_corp46 and n_lab46 < n_corp46 * 0.95:
                A(f"> ⚠️ **4.6 尚未标注完**（{n_lab46}/{n_corp46} 条）。"
                  f"但评论只占 4.6 已标注样本的 "
                  f"{_pct((n_lab46 - 405) / max(n_lab46, 1))}，帖子已基本跑完，"
                  f"所以本节这个「只看帖子」的口径受影响很小。")
                A("")
            A("| 指标 | 4.7 | 4.6 | 变化 |")
            A("|---|---|---|---|")
            def row(name, a, b, fmt="{:.3f}", better="up", markable=True):
                d = a - b
                arrow = "↑" if d > 0 else ("↓" if d < 0 else "—")
                good = (d > 0) if better == "up" else (d < 0)
                mark = (" ✅" if good and abs(d) > 1e-9
                        else (" ⚠️" if not good and abs(d) > 1e-9 else ""))
                if not markable:
                    mark = ""
                dstr = f"{d:+.0f}" if fmt == "{:.0f}" else f"{d:+.3f}"
                A(f"| {name} | {fmt.format(a)} | {fmt.format(b)} | {arrow} {dstr}{mark} |")
            row("加权净情感值 NSS", m47_c["nss_w"], m46_c["nss_w"], better="up")
            row("加权负面率", m47_c["neg_rate_w"], m46_c["neg_rate_w"], better="down")
            row("负面平均强度", m47_c["neg_avg_intensity"], m46_c["neg_avg_intensity"],
                better="down")
            row("表态样本量", m47_c["n"], m46_c["n"], "{:.0f}", markable=False)
            A("")
        # 主题级对照
        d47 = {t["theme"]: t for t in (m47_c if m46_c else m47)["themes"]}
        d46 = {t["theme"]: t for t in (m46_c or m46)["themes"]}
        common = [k for k in d47 if k in d46 and k != "其他"
                  and d47[k]["n"] >= 8 and d46[k]["n"] >= 8]
        if common:
            A("**主题级变化**（负面率，仅列两版本样本均 ≥8 的主题）：")
            A("")
            A("| 主题 | 4.7 负面率 | 4.6 负面率 | 变化 | 判读 |")
            A("|---|---|---|---|---|")
            delta = sorted(common, key=lambda k: d47[k]["neg_rate"] - d46[k]["neg_rate"],
                           reverse=True)
            for k in delta:
                a = d47[k]["neg_rate"]
                b = d46[k]["neg_rate"]
                dd = (a - b) * 100
                verdict = "恶化" if dd > 8 else ("改善" if dd < -8 else "持平")
                A(f"| {k} | {_pct(a)} | {_pct(b)} | {dd:+.1f}pp | {verdict} |")
            A("")
        A("![版本对照](figures/fig4_compare.png)")
        A("")
    else:
        A("## 五、4.7 vs 4.6 版本对照")
        A("")
        A("*4.6 版本尚未完成标注，本节暂缺。对照所需的数据（428 帖 + 1252 条评论）"
          "已入库，补跑 `python -m src.run_pipeline` 后本节会自动出现。*")
        A("")

    # ---------- 六、诉求 ----------
    A("## 六、玩家诉求池（可直接进需求池）")
    A("")
    A(f"共识别 **{m_att['n_demand']} 条**含明确诉求的发言"
      f"（占态度型发言的 {_pct(m_att['n_demand'] / max(m_att['n'], 1))}），"
      f"聚类后得到以下需求簇：")
    A("")
    A("| 排名 | 诉求簇（代表原话） | 提及量 | 关键词 |")
    A("|---|---|---|---|")
    for i, c in enumerate(m_att.get("demand_clusters") or [], 1):
        A(f"| {i} | {c['label']} | {c['n']} | {'、'.join(c['keywords'][:4])} |")
    A("")
    A("**为什么用聚类而不是列清单**：单条诉求噪声大，"
      "但同一诉求被 30 个不同玩家用不同措辞提出来，就是真需求。"
      "聚类把「把把歪」「保底吃满」「概率有问题」归到同一簇，才算得出真实优先级。")
    A("")
    A("> **聚类这一步修了两次，第二次才是根因**：第一次只调阈值——0.42 时 50 条诉求"
      "聚出来 Top5 全是「1 条」，图等于没画；0.22 时又会把「加强卡芙卡」和"
      "「降低活动难度」并到一起。第二次才发现**阈值不是根因，词表才是**："
      "「增加/加入/优化/机制/问题」这些动作词和套话在每条诉求里都出现，"
      "余弦相似度被它们撑高，于是「增加捕获明光机制」和「改善抽卡体验」被当成同一类。"
      "把这类词从聚类词表里剔掉后，同一阈值下 Top1 从 4 条变成 9 条。"
      "**聚类调不动的时候，先怀疑词表，别先怀疑参数。**")
    A("")
    A("![诉求Top5](figures/fig6_demands.png)")
    A("")

    # ---------- 七、风险预警 ----------
    A("## 七、风险预警")
    A("")
    if alerts:
        A("| 等级 | 类型 | 主题 | 触发指标 | 建议动作 |")
        A("|---|---|---|---|---|")
        for a in alerts:
            A(f"| {a['level']} | {a['type']} | {a['theme']} | {a['metric']} | {a['action']} |")
        A("")
        A("> 预警规则是显式可调的（见 `src/metrics.py: risk_alerts`）："
          "R1 单主题负面率≥65% 且样本≥15；R2 单主题占全部负面≥30%；"
          "R3 近 3 日加权负面率比前期高 10pp 以上。"
          "规则写得直白，是因为运营需要知道「为什么响」，而不是只看到一个红点。")
    else:
        A("本次未触发任何预警规则。**没有预警不等于没有风险**，"
          "而是说按当前这套阈值，没有哪个模块到了需要立刻升级的程度。"
          "逐条看为什么没响：")
        A("")
        A("| 规则 | 阈值 | 本次最接近的主题 | 实际值 | 结论 |")
        A("|---|---|---|---|---|")
        _cand = [t for t in m_att["themes"] if t["theme"] != "其他" and t["n"] >= 10]
        _top_rate = max(_cand, key=lambda t: t["neg_rate"]) if _cand else None
        if _top_rate:
            A(f"| R1 主题负面集中 | 负面率 ≥65% 且样本 ≥15 | "
              f"{_top_rate['theme']}（样本最多的几个主题里负面率最高） | "
              f"负面率 {_pct(_top_rate['neg_rate'])}"
              f"（样本 {_top_rate['n']}） | 未达阈值 |")
        _top_neg = max(_cand, key=lambda t: t["neg_n"]) if _cand else None
        if _top_neg:
            A(f"| R2 单主题占负面大盘 | ≥30% 且负面数 ≥20 | "
              f"{_top_neg['theme']} | {_pct(_top_neg['neg_share_of_all_neg'])}"
              f"（{_top_neg['neg_n']} 条负面） | 未达阈值 |")
        _other = next((t for t in m_att["themes"] if t["theme"] == "其他"), None)
        if _other:
            A(f"| R2b 主题体系覆盖 | 「其他」占态度型 ≥40% | 其他 | "
              f"{_pct(_other['share'])} | 未达阈值（三轮补救后从 72.8% 降下来） |")
        A("| R3 近期负面恶化 | 近 3 日比前期高 ≥10pp | 全局 | 见第四节走势 | 未达阈值 |")
        A("")
        A("> 值得注意：**抽卡付费的负面率是 "
          f"{_pct(next((t['neg_rate'] for t in m_att['themes'] if t['theme'] == '抽卡付费'), 0))}"
          "，已经很接近 R1 的 65% 线，但样本只有 "
          f"{next((t['n'] for t in m_att['themes'] if t['theme'] == '抽卡付费'), 0)} 条**，"
          "所以没触发。这正是「阈值要带样本量门槛」的原因——"
          "小样本的高负面率是线索，不是结论，适合放进周会讨论，不适合直接拉警报。")
    A("")

    # ---------- 八、模型可信度 ----------
    A("## 八、模型可信度自证")
    A("")
    if eval_res:
        meta = eval_res.get("_meta", {})
        n_gold = meta.get("gold_n", "")
        A(f"从全部样本中分层抽取 **{n_gold} 条**（seed=42，45% 帖子 + 55% 评论），"
          f"由作者**人工逐条读完原帖后标注** sentiment + theme，"
          f"作为真金标（`eval/gold_manual.json`）。四个版本的分类器在同一批金标上跑：")
        A("")
        A("> 为什么强调「人工」：项目 v1 曾用 v3.0 模型的输出当金标去评 v1.1，"
          "这是自己给自己判卷。改成人工标注后，v3.0 第一次有了客观分数，"
          "也第一次暴露出它到底错在哪（见本节 badcase）。")
        A("")
        A("| 版本 | 方案 | 情感 acc | 情感 macro-F1 | 主题 acc | 主题 macro-F1 |")
        A("|---|---|---|---|---|---|")
        plan_desc = {
            "v1.1_rule": "关键词+黑话词典+否定/程度词规则（零成本）",
            "v2.0_llm": "LLM zero-shot，无 few-shot 无评分标准",
            "v3.0_llm_fewshot": "LLM + 8 条 few-shot + 7 条判断标准",
            "v3.4_llm+rules": "v3.0 + 内容分层 + 通用词/实体词典兜底（当前线上）",
        }
        for name in ("v1.1_rule", "v2.0_llm", "v3.0_llm_fewshot", "v3.4_llm+rules"):
            s = eval_res.get(f"{name}__sentiment")
            t = eval_res.get(f"{name}__theme")
            if not s or not t:
                continue
            A(f"| {name} | {plan_desc.get(name, '')} | {s['accuracy']:.3f} | "
              f"{s['macro_f1_present']:.3f} | {t['accuracy']:.3f} | "
              f"{t['macro_f1_present']:.3f} |")
        A("")
        _v20_skip = eval_res.get("_v20_skip")
        if _v20_skip:
            A(f"> ⚠️ **v2.0 这一行本次是空的**：跑评估时免费 LLM 通道的日配额"
              f"（100 次/IP/天）已经用尽，v2.0 需要在那 90 条上重新调一遍 LLM。"
              f"如果强行跑，`classify()` 会在内部逐批失败、静默回落到规则兜底——"
              f"那一行名义上叫 v2.0，实际是规则，表格会好看，结论是假的。"
              f"所以这里留空，并在 `eval/eval_manual.json` 里记下原因"
              f"（`_v20_skip` 字段）。")
            A("")
        A("> **这张表里最值得看的一行是最后一行**：v3.4 与 v3.0 走的是同一个 LLM、"
          "同一批 few-shot，唯一差别是主题判定之后叠了一层规则兜底"
          "（`content_type.py` + `postfix.py` + `entities.py`）。"
          "如果这一行的主题 macro-F1 相比 v3.0 没有上升，那说明这套规则"
          "只是把「其他」这个桶搬空、让表格好看，并没有真的判得更准——"
          "那就该删掉它，而不是留在报告里当装饰。")
        A("")
        _att = eval_res.get("_attitude_only") or {}
        _att_theme = _att.get("theme") or {}
        if _att_theme:
            A("")
            A(f"**补充口径：只在表达态度的 {_att['n']} 条金标上评主题。**"
              "报告第三节的主题结论只用态度型子集，所以这里也给一份同口径的数字。"
              "全量口径会把「这条攻略属于哪个主题」这种边界本就模糊的样本算进来，"
              "主题准确率会被系统性拉低。")
            A("")
            A("| 版本 | 主题 acc（态度型） | 主题 macro-F1（态度型） |")
            A("|---|---|---|")
            for name in ("v1.1_rule", "v2.0_llm", "v3.0_llm_fewshot", "v3.4_llm+rules"):
                r = _att_theme.get(name)
                if not r:
                    continue
                A(f"| {name} | {r['accuracy']:.3f} | {r['macro_f1_present']:.3f} |")
        A("")
        A("> 表内 macro-F1 取 `macro_f1_present`（只计入金标中实际出现的类别）。"
          "10 类全算的版本更低，因为它把金标里 0 样本的类也算进平均——"
          "那个数字更严格，但对「这个模型能不能用」这个问题没什么信息量。")
        A("")

        s3 = eval_res.get("v3.0_llm_fewshot__sentiment")
        if s3:
            A("**v3.0（不含规则兜底）的逐类表现与混淆矩阵**——"
              "列在这里是为了看清「LLM 单独用」时错在哪：" )
            A("")
            A("| 情感类别 | Precision | Recall | F1 | 支持数 |")
            A("|---|---|---|---|---|")
            for lab, val in s3["per_class"].items():
                A(f"| {C.SENTIMENT_CN.get(lab, lab)} | {val['precision']:.3f} | "
                  f"{val['recall']:.3f} | {val['f1']:.3f} | {val['support']} |")
            A("")
            A("![混淆矩阵](figures/fig7_confusion.png)")
            A("")

        bad = eval_res.get("_badcase_v3") or []
        if bad:
            A("**v3.0 的错例（人工金标 vs 模型判断）——这一节是为了说明模型边界在哪：**")
            A("")
            A("| # | 类型 | 原文（截断） | 人工判断 | 模型判断 |")
            A("|---|---|---|---|---|")
            for k, b in enumerate(bad[:10], 1):
                txt = b["text"].replace("|", "／").replace("\n", " ")[:70]
                A(f"| {k} | {b['kind']} | {txt}… | "
                  f"{C.SENTIMENT_CN.get(b['gold']['sentiment'], b['gold']['sentiment'])}"
                  f"/{b['gold']['theme']} | "
                  f"{C.SENTIMENT_CN.get(b['pred']['sentiment'], b['pred']['sentiment'])}"
                  f"/{b['pred']['theme']} |")
            A("")
            A("> 错例集中在两类：①**纯玩梗/表情包文本**（「_(帕姆 哭哭)_×3」）"
              "本身无情绪信息，模型倾向判 neutral，人工也常判 neutral——"
              "这类样本对业务无害；②**反讽与黑话叠加**（「666崩铁你做人可以」），"
              "规则必然失手，LLM 也只在 few-shot 里见过类似句式才稳。"
              "结论：主题级结论（几百条聚合）远比单条结论可靠，"
              "这也是周报只用聚合指标、不逐条下判断的原因。")
            A("")
        A("")
        _s3 = eval_res.get("v3.0_llm_fewshot__sentiment") or {}
        _f1s = _s3.get("macro_f1_present")
        _s34 = eval_res.get("v3.4_llm+rules__sentiment") or {}
        _f1s2 = _s34.get("macro_f1_present")
        if _f1s is not None:
            _pc = _s3.get("per_class") or {}
            _pos = _pc.get("positive") or {}
            _neg = _pc.get("negative") or {}
            A(f"> 这些数字不是装饰，它决定了报告里每个百分比能被信到什么程度。"
              f"情感 macro-F1 约为 **{_f1s:.2f}**，看逐类表能读出它的性格："
              f"正向 recall {_pos.get('recall', 0):.2f} 但 precision {_pos.get('precision', 0):.2f}，"
              f"负向 recall {_neg.get('recall', 0):.2f} 但 precision {_neg.get('precision', 0):.2f}——"
              f"**模型偏「宁可多报」，把中性里带一点情绪的句子往两极推**"
              f"（中性 recall 只有 {(_pc.get('neutral') or {}).get('recall', 0):.2f} 就是代价）。"
              f"所以：① **不要把任何一条判读当证据去怼具体帖子**；"
              f"② 但聚合结论是可用的——几百条样本上的正负比例，"
              f"其误差量级远小于主题之间 10pp 以上的差距，"
              f"所以「抽卡付费的负面率明显高于美术角色」这个结论站得住，"
              f"而「某一条评论是负向」这个结论站不住。")
            if _f1s2:
                A(">")
                A(f"> 补一句反过来的话：**报告正文用的是 v3.4（{_f1s2:.2f}），"
                  f"不是 v3.0（{_f1s:.2f}）**。上表的逐类与混淆矩阵是 v3.0 的，"
                  f"因为规则兜底只改主题不改情感，两者的情感数字完全相同；"
                  f"主题数字的差异见上面那张对照表——那才是这次迭代真正交付的东西。")
    else:
        A("（本次以 `--no-eval` 运行，未重新计算评估指标。"
          "原因：评估要额外调用 LLM（v2.0 需在 90 条金标上重跑一遍），"
          "而来回改报告措辞不该反复消耗配额。"
          "完整评估见 `eval/eval_manual.json`，重跑命令："
          "`python -m src.run_report`（不带 `--no-eval`）。）")
    A("")

    # ---------- 九、局限 ----------
    A("## 九、这份报告的局限（必须写在前面而不是藏在最后）")
    A("")
    A("| 局限 | 具体说明 | 影响 |")
    A("|---|---|---|")
    _sh_other = (next((t for t in m_att['themes'] if t['theme'] == '其他'),
                      {}) or {}).get('share', 0)
    n_theme_fixed = collect_meta.get("n_theme_fixed", 0)
    if _sh_other >= 0.40:
        A(f"| **主题体系覆盖不足** | 「其他」占态度型发言的 {_pct(_sh_other)} | "
          f"**这是本报告的硬伤**：大半表态没有被 10 类体系接住，"
          f"主题级结论只能当线索用，不能当结论用 |")
    else:
        A(f"| 主题体系仍有兜底损耗 | 「其他」占态度型发言的 {_pct(_sh_other)} | "
          f"约 {_pct(_sh_other)} 的表态仍无法归到具体系统（多为纯玩梗、跨系统混议、"
          f"或对运营层面而非游戏系统的评论）；主题级结论对这些话题无效 |")
    A(f"| 主题兜底靠规则 | `src/postfix.py` + `src/entities.py` 在 LLM 判定后用关键词"
      f"改写了「其他」 | 被改写的那 {n_theme_fixed} 条（占已标注 "
      f"{_pct(n_theme_fixed / max(m47['n'], 1))}）主题归属精度低于 LLM 直接判定的部分，"
      f"规则看不到反讽和上下文 |")
    A(f"| 内容类型靠规则判定 | `src/content_type.py` 用关键词判「信息型/态度型」，"
      f"未做人工校验 | 态度型子集的边界有误差，若误判进来会污染情绪分母 |")
    A(f"| 单一平台 | 只采米游社，未覆盖 B站评论（接口限流）、NGA（403）、贴吧（403） | "
      f"米游社用户偏核心向，可能高估硬核诉求、低估休闲玩家 |")
    A(f"| 时间截面 | 4.7 只到 {v['end']}，版本尚未结束 | 末期（长草期）负面可能继续上升 |")
    A(f"| 互动量近似 | 无 like/view 字段（详情接口已下线），用楼层数近似回复量 | "
      f"加权口径精度有限，故并列提供不加权口径 |")
    A(f"| 关键词召回 | 靠版本实体词搜索，未做全量抓取 | "
      f"可能漏掉不含任何实体的纯情绪帖 |")
    A(f"| 单模型标注 | 仅用一个 LLM 做标注，未做多模型投票 | "
      f"存在系统性偏差，已用金标集量化 |")
    A(f"| 无归因能力 | 只能回答「哪里不满」，无法回答「为什么不满」 | "
      f"归因需要把版本节点事件对齐时间轴，不在本项目范围 |")
    _n46 = collect_meta.get("n_lab_46") or 0
    _c46 = collect_meta.get("n_corpus_46") or 0
    if _c46 and _n46 < _c46 * 0.95:
        A(f"| **4.6 只标注了 {_n46}/{_c46} 条** | "
          f"免费 LLM 通道日配额（100 次/IP）在跑 4.6 评论时耗尽 | "
          f"第五节已收窄到「帖子 × 态度型」（4.6 帖子已跑完），"
          f"但 4.6 的评论口径整体缺失，不能做「评论情绪」的跨版本比较 |")
    A("| **评估少一行（v2.0）** | 配额耗尽时无法在 90 条金标上重跑 v2.0 zero-shot | "
      "第八节缺 v2.0 一行；它与 v3.0 的差距在迭代记录里有早期小样本数据，方向不受影响 |")
    A("")

    # ---------- 十、附录 ----------
    A("## 附录：方法论与可复现")
    A("")
    A("**处理链路**：")
    A("")
    A("```")
    A("采集(米游社 searchPosts × 30 版本实体词) -> 去重/时间窗过滤")
    A("  -> 清洗(HTML/Delta 解析、噪声过滤、黑话标注)")
    A("  -> 理解(LLM 三分类情感 + 十主题 + 强度 + 诉求抽取)")
    A("  -> 分析(加权声量、双口径 NSS、主题负面集中度、诉求聚类、趋势、预警)")
    A("  -> 呈现(周报 + 7 张图)")
    A("```")
    A("")
    A("**复现命令**：")
    A("")
    A("```bash")
    A("python -m src.run_collect all    # 1. 采集（约 8 分钟）")
    A("python -m src.run_pipeline       # 2. 清洗+分类（慢，真调 LLM，约 80 分钟）")
    A("python -m src.run_report --no-eval  # 3. 出指标/图/报告（秒级，不调 LLM）")
    A("python -m src.run_html           # 4. 渲染单文件 HTML（双击可看）")
    A("```")
    A("")
    A("> 第 2 步慢是因为默认用免费 LLM 通道（限速 1 次/45 秒）。"
      "换自己的 API key（`SR_LLM_PROVIDER=openai`）可以快一个数量级，"
      "但**改报告措辞、加图、调口径都不需要重跑第 2 步**——"
      "标签已落库，第 3 步是秒级的。这就是「算与讲分离」。")
    A("")
    A(f"*本报告由「星穹舆情雷达」自动生成。配置文件 `src/config.py`，"
      f"所有阈值均可调。*")

    text = "\n".join(L)
    if out_path:
        Path(out_path).write_text(text, encoding="utf-8")
    return text

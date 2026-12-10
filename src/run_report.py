# -*- coding: utf-8 -*-
"""展示层入口：从已落库的标签重新生成指标、图表和报告，不调用 LLM。

为什么要单独拆出来：
    分类阶段很慢（真实 API，约 80 分钟），但改报告措辞、加一个图、
    调一种口径，都不该重新跑一遍分类。
    所以把「算」和「讲」分开：run_pipeline 负责采+算，run_report 负责讲。

用法：
    python -m src.run_report              # 用 DB 里已有的标签出报告
    python -m src.run_report --no-eval    # 跳过评估（省 LLM 配额）
    python -m src.run_report --eval-only  # 只跑评估
"""
import json
import sys
import time

import matplotlib
matplotlib.use("Agg")

from . import config as C
from .content_type import annotate as annotate_content_type
from .entities import fix_theme as fix_theme_entity
from .metrics import compute_metrics, risk_alerts
from .postfix import apply as apply_theme_postfix
from .preprocess import build_corpus, dedupe
from .report import build_markdown
from .run_pipeline import _load_done, _rows_for_metrics
from .store import connect, init_db
from .visualize import (fig_compare, fig_confusion, fig_demands, fig_sentiment,
                        fig_themes, fig_trend, fig_wordcloud)


def apply_entity_fix(rows):
    """第三轮主题矫正：版本实体词典（entities.py）。

    顺序在 postfix 之后。postfix 靠通用主题关键词，遇到「奇缘星魂」「群星乐透」
    这类 4.7 才有的专有名词完全无感；entities.py 专门补这一层。
    """
    from collections import Counter
    n_fixed = 0
    for r in rows:
        new, changed = fix_theme_entity(
            r.get("content_text") or r.get("text") or "",
            r.get("theme"), r.get("content_type") or "态度")
        if changed:
            r["theme"] = new
            r["method"] = (r.get("method") or "") + "+rules:entity"
            n_fixed += 1
    return n_fixed, Counter(r["theme"] for r in rows)


def load_rows(conn, version, log=print):
    """语料 + 已落库标签 -> 指标行 + 语料列表。

    注意 build_corpus 返回的顺序是「先全部帖子、后全部评论」，
    早期版本直接按顺序跑分类，导致前 N 条标注全是帖子、主题分布严重偏「其他」。
    这里不改顺序（指标层不关心），但分层的口径在 content_type 里，不受影响。
    """
    t0 = time.time()
    items, dropped = build_corpus(conn, version)
    items, n_dup = dedupe(items)
    ct = annotate_content_type(items)
    done = _load_done(conn, version)
    rows = _rows_for_metrics(items, done)
    n_tf, theme_dist = apply_theme_postfix(rows)
    n_te, _ = apply_entity_fix(rows)
    log(f"[{version}] 语料 {len(items)} 条（去重 {n_dup}，丢弃 {sum(dropped.values())}）"
        f" / 已标注 {len(rows)}")
    log(f"  内容类型：{dict(ct.most_common())}")
    log(f"  主题兜底矫正：postfix 改写 {n_tf} 条 + 实体词典改写 {n_te} 条"
        f"（「其他」->具体主题）")
    log(f"  耗时 {time.time()-t0:.1f}s")
    return items, rows, done, ct


def main():
    args = sys.argv[1:]
    no_eval = "--no-eval" in args
    eval_only = "--eval-only" in args

    init_db()
    with connect() as conn:
        if not eval_only:
            items47, rows47, lab47, ct47 = load_rows(conn, "4.7")
            has46 = conn.execute(
                "SELECT COUNT(*) FROM posts WHERE version='4.6'"
            ).fetchone()[0] > 0
            m46, rows46, items46, ct46 = None, [], [], {}
            if has46:
                items46, rows46, _, ct46 = load_rows(conn, "4.6")

            if not rows47:
                print("!! 4.7 没有任何已标注样本，先跑 python -m src.run_pipeline")
                return

            m47 = compute_metrics(rows47)
            print(f"[4.7] n={m47['n']} NSS={m47['nss']:+.3f} "
                  f"加权NSS={m47['nss_w']:+.3f} 加权负面率={m47['neg_rate_w']:.1%} "
                  f"诉求={m47['n_demand']}")
            if rows46:
                m46 = compute_metrics(rows46)
                print(f"[4.6] n={m46['n']} NSS={m46['nss']:+.3f} "
                      f"加权NSS={m46['nss_w']:+.3f} 加权负面率={m46['neg_rate_w']:.1%}")
            else:
                m46 = None

        # ---------- 评估 ----------
        eval_res = None
        p = C.EVAL / "eval_manual.json"
        if not no_eval:
            try:
                from .run_eval import load_gold, run_eval
                items_by_id = {x["item_id"]: x for x in items47}
                print("[评估] 在人工金标上跑 v1.1 / v2.0 / v3.0 ...")
                eval_res = run_eval(load_gold(), items_by_id, conn,
                                    version="4.7", log=print)
                s3 = eval_res.get("v3.0_llm_fewshot__sentiment")
                if s3:
                    fig_confusion(s3)
            except Exception as e:
                print(f"  评估失败（不影响报告）: {type(e).__name__}: {e}")
                if p.exists():
                    eval_res = json.loads(p.read_text(encoding="utf-8"))
        elif p.exists():
            eval_res = json.loads(p.read_text(encoding="utf-8"))
            print("[评估] 复用 eval/eval_manual.json")

        if eval_only:
            return

        # ---------- 态度型子集指标（报告正文与图表统一口径）----------
        def _att_metrics(rows, full, kind=None):
            att = [r for r in rows
                   if (r.get("content_type") or "态度") == "态度"
                   and (kind is None or r.get("kind") == kind)]
            return (compute_metrics(att) if len(att) >= 30 else full), att

        m_att47, att47 = _att_metrics(rows47, m47)
        m_att46 = None
        if m46:
            m_att46, _ = _att_metrics(rows46, m46)

        # 版本对照专用：只取帖子。
        # 原因：采样的不对称（4.7 评论抽了 763 条、4.6 只抽了 147 条）会直接污染
        # 版本间的对比——评论以短玩梗为主，「其他」占比 55%，帖子的「其他」只有 1.7%。
        # 两个版本被评论稀释的程度不同，对比出来的差额是采样误差而不是舆情差异。
        # 帖子在两版的收录规则完全一致（同样 30/12 个实体词 × 4 页搜索），是可比的。
        m_post47, post47 = _att_metrics(rows47, m47, kind="post")
        m_post46 = None
        if m46:
            m_post46, post46 = _att_metrics(rows46, m46, kind="post")

        # ---------- 图 ----------
        print("\n[图表]")
        fig_sentiment(m47, m46)
        fig_themes(m_att47)
        fig_trend(m_att47)
        # 对照图必须与第五节同口径（帖子 × 态度型），否则图与表对不上，
        # 读者会以为图在说另一件事。
        if m_post46:
            fig_compare(m_post47, m_post46)
        fig_wordcloud(rows47)
        fig_demands(m_att47)
        print("  图已生成到 output/figures/")

        # ---------- 报告 ----------
        # 风险预警必须与正文第三节同口径：只在态度型子集上算，
        # 否则信息型内容会把负面率摊薄，导致该响的警报不响。
        alerts = risk_alerts(m_att47["themes"], m_att47["trend"],
                             m_att47["neg_rate_w"])
        meta = {
            "n_posts": conn.execute(
                "SELECT COUNT(*) FROM posts WHERE version='4.7'").fetchone()[0],
            "n_comments": conn.execute(
                "SELECT COUNT(*) FROM comments WHERE version='4.7'").fetchone()[0],
            "n_posts_46": conn.execute(
                "SELECT COUNT(*) FROM posts WHERE version='4.6'").fetchone()[0],
            "n_comments_46": conn.execute(
                "SELECT COUNT(*) FROM comments WHERE version='4.6'").fetchone()[0],
            # 结构统计用全量语料（纯规则，不依赖标注）
            "n_corpus": len(items47),
            "content_types_full": dict(ct47),
            "n_corpus_46": len(items46),
            "content_types_full_46": dict(ct46 or {}),
            "n_lab_46": len(rows46),
            # 主题兜底（postfix + entities）实际改写条数，局限表要引用
            "n_theme_fixed": sum(
                1 for r in rows47 if "+rules:" in (r.get("method") or "")),
        }
        meta["m_post47"] = m_post47
        meta["m_post46"] = m_post46
        out = C.OUTPUT / "版本舆情周报_4.7.md"
        build_markdown(m47, m46, rows47, rows46, eval_res, alerts, meta, out)
        print(f"\n[报告] {out}")

        (C.OUTPUT / "metrics_4.7.json").write_text(
            json.dumps(m47, ensure_ascii=False, indent=2), encoding="utf-8")
        if m46:
            (C.OUTPUT / "metrics_4.6.json").write_text(
                json.dumps(m46, ensure_ascii=False, indent=2), encoding="utf-8")
        (C.OUTPUT / "alerts.json").write_text(
            json.dumps(alerts, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[完成]")


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""一键流水线：清洗 -> 分类 -> 指标 -> 图 -> 报告。

用法：
    python -m src.run_pipeline            # 全流程（LLM 分类）
    python -m src.run_pipeline --rule     # 只用规则（调试用，秒级）
    python -m src.run_pipeline --limit 200
"""
import sys
import time

import matplotlib
matplotlib.use("Agg")

from .classify import classify, save_labels
from .content_type import annotate as annotate_content_type
from .metrics import compute_metrics
from .preprocess import build_corpus, dedupe
from .store import connect, init_db


def _rows_for_metrics(items, labels):
    """把语料 + 标签合成指标层需要的行。"""
    out = []
    for it in items:
        lab = labels.get(it["item_id"])
        if not lab:
            continue
        out.append({
            "item_id": it["item_id"],
            "kind": it["kind"],
            "post_id": it["post_id"],
            "content_text": it["text"],
            "content_type": it.get("content_type", "态度"),
            "created_at": it["created_at"],
            "sentiment": lab["sentiment"],
            "theme": lab["theme"],
            "intensity": lab["intensity"],
            "has_demand": lab.get("has_demand", 0),
            "demand": lab.get("demand", ""),
            "weight": it["weight"],
        })
    return out


def _load_done(conn, version):
    """已落库的标签（断点续跑用）。"""
    done = {}
    for r in conn.execute(
            "SELECT item_id,sentiment,theme,intensity,has_demand,demand,"
            "demand_llm,method FROM labels WHERE version=?", (version,)):
        done[r["item_id"]] = {
            "sentiment": r["sentiment"], "theme": r["theme"],
            "intensity": r["intensity"], "has_demand": r["has_demand"],
            "demand": r["demand"], "demand_llm": r["demand_llm"],
            "method": r["method"],
        }
    return done


def run_version(conn, version, mode="v3", limit=None, log=print, resume=True):
    t0 = time.time()
    log(f"\n{'='*60}\n[{version}] 清洗")
    items, dropped = build_corpus(conn, version)
    log(f"  原始语料 {len(items) + sum(dropped.values())} 条，"
        f"去噪 -{sum(dropped.values())}，剩 {len(items)}")
    log(f"  丢弃原因：{dropped}")
    items, n_dup = dedupe(items)
    log(f"  去重后 {len(items)} 条（重复 {n_dup}）")
    ct_dist = annotate_content_type(items)
    log(f"  内容类型分布：{dict(ct_dist)}")

    items_by_id = {it["item_id"]: it for it in items}
    done = _load_done(conn, version) if resume else {}
    if done:
        todo = [it for it in items if it["item_id"] not in done]
        log(f"  已完成 {len(done)} 条，待分类 {len(todo)} 条（断点续跑）")
    else:
        todo = items

    log(f"[{version}] 分类 (mode={mode})")
    new_labels, meta = classify(todo, mode=mode, conn=conn, log=log, limit=limit,
                                version=version, items_by_id=items_by_id)
    if new_labels:
        save_labels(conn, new_labels, items_by_id, version)
    labels = dict(done)
    labels.update(new_labels)
    log(f"  标签总数 {len(labels)} / 语料 {len(items)}")

    rows = _rows_for_metrics(items, labels)
    log(f"[{version}] 指标（{len(rows)} 行）")
    m = compute_metrics(rows)
    log(f"  n={m['n']}  NSS={m['nss']:+.3f}  加权NSS={m['nss_w']:+.3f}  "
        f"加权负面率={m['neg_rate_w']:.1%}  诉求={m['n_demand']}")
    log(f"  耗时 {time.time()-t0:.1f}s")
    return items, rows, labels, m


def main():
    args = sys.argv[1:]
    rule_only = "--rule" in args
    limit = None
    if "--limit" in args:
        i = args.index("--limit")
        limit = int(args[i + 1])
    mode = "v1.1" if rule_only else "v3"

    init_db()
    with connect() as conn:
        items47, rows47, lab47, m47 = run_version(conn, "4.7", mode, limit)

        has46 = conn.execute("SELECT COUNT(*) FROM posts WHERE version='4.6'"
                             ).fetchone()[0] > 0
        if has46:
            run_version(conn, "4.6", mode, limit)
        else:
            print("[4.6] 无数据，跳过对照", flush=True)

    # 「算」和「讲」分离：这里只负责把标签算出来并落库，
    # 指标/图/报告统一交给 run_report（它不调 LLM，可以反复重跑）。
    # 之前这里自己又生成一遍报告，导致两边口径不同步（图表用全量、
    # 正文用态度型），同一个项目会产出两份数字打架的报告。
    print("\n[转入展示层] python -m src.run_report", flush=True)
    from . import run_report
    run_report.main()


if __name__ == "__main__":
    main()

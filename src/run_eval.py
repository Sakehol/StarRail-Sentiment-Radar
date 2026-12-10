# -*- coding: utf-8 -*-
"""人工金标评估：v1.1 规则 / v2.0 LLM / v3.0 LLM+few-shot 横向对比。

为什么要有这个文件
------------------
项目第一版是用 v3.0 的输出当"金标"去评 v1.1，这等于自己给自己判卷，
任何人看一眼就能看穿。这里改成**人工标注的真金标**：
- `eval/_to_label.json` 是分层抽样出来的 90 条待标注清单（seed=42 可复现）；
- `eval/gold_manual.json` 是我（作者）逐条读完原帖后手写的 sentiment + theme；
- 标注口径与 `src/config.py` 的 3 情感 / 10 主题定义完全一致。

评估口径
--------
- 90 条金标上，同时输出 sentiment 与 theme 两个任务；
- macro-F1 同时给两版：`macro_f1`（按 10 类全算，含金标里没出现的类，会被 0 拉低）
  和 `macro_f1_present`（只算金标中实际出现的类）。两个都报，是因为前者是"最严格"、
  后者是"最能反映真实水平"，只报对自己有利的那个不老实。
- 三条 baseline 一起跑，差异本身就是迭代记录里最有说服力的一节。

用法：
    python -m src.run_eval            # 评估并写 eval/eval_manual.json
"""
import json
import time

from . import config as C
from .classify import classify
from .content_type import classify_content_type
from .evaluate import confusion, evaluate, save_eval
from .llm import LLMError, chat
from .preprocess import build_corpus, dedupe
from .rules import rule_classify
from .store import connect, init_db


def load_gold():
    """读人工金标，返回 {item_id: {sentiment, theme}}。"""
    p = C.EVAL / "gold_manual.json"
    raw = json.loads(p.read_text(encoding="utf-8"))
    return {r["item_id"]: {"sentiment": r["sentiment"], "theme": r["theme"]}
            for r in raw}


def _labels_from_db(conn, version):
    """从 labels 表读回已跑过的 LLM 标签，能省一大笔配额。"""
    rows = conn.execute(
        "SELECT item_id,sentiment,theme,intensity,has_demand,demand,method "
        "FROM labels WHERE version=?", (version,)).fetchall()
    return {r["item_id"]: {"sentiment": r["sentiment"], "theme": r["theme"],
                           "intensity": r["intensity"],
                           "has_demand": bool(r["has_demand"]),
                           "demand": r["demand"] or "", "method": r["method"]}
            for r in rows}


def run_eval(gold, items_by_id, conn, version="4.7", log=print):
    """gold: {item_id: {...}}；items_by_id: {item_id: 语料项}。"""
    ids = [i for i in gold if i in items_by_id]
    log(f"  [评估] 人工金标 {len(ids)} 条（post "
        f"{sum(1 for i in ids if items_by_id[i]['kind']=='post')} / comment "
        f"{sum(1 for i in ids if items_by_id[i]['kind']=='comment')}）")
    items = [items_by_id[i] for i in ids]

    preds = {}

    # --- baseline 1：v1.1 规则词典（零成本，秒出）
    preds["v1.1_rule"] = {it["item_id"]: rule_classify(it["text"], use_v11=True)
                          for it in items}

    # --- v3.0：优先复用流水线已落库的标签，缺的才补跑
    done = _labels_from_db(conn, version)
    missing = [it for it in items if it["item_id"] not in done]
    if missing:
        log(f"  [评估] v3.0 需补跑 {len(missing)} 条")
        extra, _ = classify(missing, mode="v3", conn=conn, log=log)
        done.update(extra)
    preds["v3.0_llm_fewshot"] = {it["item_id"]: done[it["item_id"]]
                                 for it in items if it["item_id"] in done}

    # --- v3.4：在 v3.0 输出上叠一层规则兜底（content_type + postfix + entities）
    #     这一条是为了回答一个会被追问的问题：那些规则后处理到底有没有用？
    #     如果它对主题 macro-F1 没有提升，那它就只是让表格好看，应该删掉。
    from .entities import fix_theme as fix_theme_entity
    from .postfix import fix_theme as fix_theme_generic
    v34 = {}
    for it in items:
        base = done.get(it["item_id"])
        if not base:
            continue
        t = it["text"]
        ctype, _why = classify_content_type(t, it.get("subject") or "")
        th, _c1 = fix_theme_generic(t, base["theme"], ctype)
        th, _c2 = fix_theme_entity(t, th, ctype)
        v34[it["item_id"]] = dict(base, theme=th)
    preds["v3.4_llm+rules"] = v34

    # --- baseline 2：v2.0 LLM zero-shot（同样 90 条，约 4 批）
    #     先探一次配额：免费层是 100 次/天/IP，一旦耗尽，classify() 会在内部
    #     逐批失败并回落到规则兜底——那样 v2.0 这一行名义是 LLM、实际是规则，
    #     表格会好看但结论是假的。宁可留空并说明原因。
    v20_skip = ""
    try:
        chat([{"role": "user", "content": "reply OK"}], max_tokens=5,
             nonce=str(time.time_ns()))
    except LLMError as e:
        v20_skip = str(e)[:120]
        log(f"  [评估] v2.0 跳过：LLM 不可用（{v20_skip}）")
    if not v20_skip:
        log("  [评估] v2.0 开始（LLM zero-shot）")
        p2, _ = classify(items, mode="v2", conn=conn, log=log)
        preds["v2.0_llm"] = p2

    # --- 打分
    results = {}
    for name, pred in preds.items():
        for task in ("sentiment", "theme"):
            pairs = [(gold[i][task], pred[i][task]) for i in ids if i in pred]
            if not pairs:
                continue
            r = evaluate(pairs, task)
            results[f"{name}__{task}"] = r
            save_eval(conn, f"manual:{name}", task, r)
            log(f"  [评估] {name:18s} {task:9s} acc={r['accuracy']:.3f} "
                f"F1(all)={r['macro_f1']:.3f} F1(present)={r['macro_f1_present']:.3f} "
                f"n={r['n']}")

    # --- badcase：给迭代记录用
    bad = []
    for i in ids:
        g, p = gold[i], preds["v3.0_llm_fewshot"].get(i)
        if not p:
            continue
        if g["sentiment"] != p["sentiment"] or g["theme"] != p["theme"]:
            bad.append({"item_id": i, "kind": items_by_id[i]["kind"],
                        "text": items_by_id[i]["text"][:200],
                        "gold": g, "pred": {"sentiment": p["sentiment"],
                                            "theme": p["theme"],
                                            "method": p.get("method", "")}})
    # --- 补充口径：只在语气型发言上评主题
    #     理由：报告第三节的主题结论只用态度型子集。若只报全量口径的主题准确率，
    #     会被大量「攻略/求助」这类主题边界模糊的文本拉低，掩盖规则兜底的真实作用。
    att_ids = [i for i in ids
               if classify_content_type(items_by_id[i]["text"],
                                        items_by_id[i].get("subject") or "")[0] == "态度"]
    att_eval = {}
    if len(att_ids) >= 20:
        for name in ("v1.1_rule", "v2.0_llm", "v3.0_llm_fewshot", "v3.4_llm+rules"):
            pred = preds.get(name) or {}
            pairs = [(gold[i]["theme"], pred[i]["theme"]) for i in att_ids
                     if i in pred and "theme" in pred[i]]
            if not pairs:
                continue
            r = evaluate(pairs, "theme")
            att_eval[name] = {"accuracy": r["accuracy"],
                              "macro_f1_present": r["macro_f1_present"],
                              "n": r["n"]}
            log(f"  [评估] {name:18s} theme(态度型) acc={r['accuracy']:.3f} "
                f"F1(present)={r['macro_f1_present']:.3f} n={r['n']}")
    results["_attitude_only"] = {"n": len(att_ids), "theme": att_eval}

    results["_badcase_v3"] = bad[:20]
    if v20_skip:
        results["_v20_skip"] = v20_skip
    results["_meta"] = {"gold_n": len(ids), "version": version,
                        "gold_file": "eval/gold_manual.json",
                        "labeled_by": "作者人工逐条标注",
                        "note": "sentiment 3 类；theme 10 类；macro_f1 含全部类别，"
                                "macro_f1_present 只含金标出现的类别"}

    C.EVAL.mkdir(parents=True, exist_ok=True)
    (C.EVAL / "eval_manual.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"  [评估] 已写 {C.EVAL / 'eval_manual.json'}")
    return results


def main():
    init_db()
    with connect() as conn:
        items, _ = build_corpus(conn, "4.7")
        items, _dup = dedupe(items)
        items_by_id = {x["item_id"]: x for x in items}
        gold = load_gold()
        res = run_eval(gold, items_by_id, conn)
        print(json.dumps({k: {"acc": v["accuracy"], "f1": v["macro_f1"]}
                          for k, v in res.items() if not k.startswith("_")},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

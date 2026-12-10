# -*- coding: utf-8 -*-
"""评估层：金标集抽样 + 指标计算 + 混淆矩阵。

这一步是整个项目"可信度"的来源。
学生项目常止步于"我觉得效果不错"，而金标评估把主观判断变成了可复核的数字。
"""
import json
import random
from collections import Counter, defaultdict

from . import config as C


def sample_gold(items, n=150, seed=42):
    """分层抽样：保证长文本/短文本、帖/评论都有覆盖。"""
    rng = random.Random(seed)
    posts = [x for x in items if x["kind"] == "post"]
    comments = [x for x in items if x["kind"] == "comment"]
    n_post = min(len(posts), int(n * 0.45))
    n_cmt = min(len(comments), n - n_post)
    if n_cmt < n - n_post:                      # 帖子不够就用评论补
        n_post = min(len(posts), n - n_cmt)
    picked = rng.sample(posts, n_post) + rng.sample(comments, n_cmt)
    rng.shuffle(picked)
    return picked


def prf(y_true, y_pred, labels):
    """逐类 precision / recall / f1 + macro/micro。"""
    per = {}
    for lab in labels:
        tp = sum(1 for t, p in zip(y_true, y_pred) if t == lab and p == lab)
        fp = sum(1 for t, p in zip(y_true, y_pred) if t != lab and p == lab)
        fn = sum(1 for t, p in zip(y_true, y_pred) if t == lab and p != lab)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        per[lab] = {"precision": round(prec, 4), "recall": round(rec, 4),
                    "f1": round(f1, 4), "support": tp + fn}
    macro_f1 = sum(v["f1"] for v in per.values()) / len(labels) if labels else 0.0
    acc = sum(1 for t, p in zip(y_true, y_pred) if t == p) / len(y_true) if y_true else 0.0
    return {"accuracy": round(acc, 4), "macro_f1": round(macro_f1, 4), "per_class": per}


def confusion(y_true, y_pred, labels):
    """混淆矩阵：行=真实，列=预测。"""
    idx = {l: i for i, l in enumerate(labels)}
    m = [[0] * len(labels) for _ in labels]
    for t, p in zip(y_true, y_pred):
        if t in idx and p in idx:
            m[idx[t]][idx[p]] += 1
    return {"labels": labels, "matrix": m}


def evaluate(pairs, task="sentiment", labels=None):
    """pairs: [(gold_label, pred_label)]"""
    labels = labels or (C.SENTIMENTS if task == "sentiment" else C.THEME_NAMES)
    # 金标里没出现的类别不参与 macro 计算（避免拉低分数失真），但保留在 per_class
    present = sorted({t for t, _ in pairs})
    y_true = [t for t, _ in pairs]
    y_pred = [p for _, p in pairs]
    r = prf(y_true, y_pred, labels)
    r["macro_f1_present"] = round(
        sum(v["f1"] for k, v in r["per_class"].items() if k in present) / max(len(present), 1), 4)
    r["confusion"] = confusion(y_true, y_pred, labels)
    r["n"] = len(pairs)
    r["task"] = task
    r["label_dist"] = dict(Counter(y_true))
    return r


def error_examples(pairs_with_text, k=12):
    """挑出错误样本供 badcase 分析（迭代记录的关键素材）。"""
    bad = [(t, g, p) for t, g, p in pairs_with_text if g != p]
    return bad[:k]


def save_eval(conn, version_tag, task, res):
    from datetime import datetime
    conn.execute(
        "INSERT INTO eval_runs (ts,version_tag,task,n,accuracy,macro_f1,detail) "
        "VALUES (?,?,?,?,?,?,?)",
        (datetime.now().isoformat(timespec="seconds"), version_tag, task, res["n"],
         res["accuracy"], res["macro_f1"], json.dumps(res, ensure_ascii=False)))
    conn.commit()

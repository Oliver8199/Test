"""案件のスコアリング（100点満点）。すべてルール計算で、AIも通信も使わない。

各観点を 0.0〜1.0 で評価し、設定画面の配点を掛ける。情報が不明な観点は中間点とし、その分「確信度」を下げる。
"""
import datetime as dt
import json
import re

from . import categories, risk, services
from .defaults import FALLBACK_MIN_HOURLY, FALLBACK_WEEKLY_HOURS, WEIGHT_LABELS
from .importer import nfkc

EXP_FACTOR = {"実務経験あり": 1.0, "個人活動で経験あり": 0.95, "未確認": 0.85, "学習済み・実績なし": 0.75, "学習中": 0.5}
# 本業での経験を、案件文と結びつけるための語
EXP_WORDS = {
    "技術職": r"製造業|メーカー|機械|工場|技術職", "研究開発": r"研究開発|生産技術|製造業|工程", "FMEA": r"FMEA|品質|不具合",
    "技術資料": r"技術資料|仕様書|技術文書|マニュアル|手順書", "業務プロセス": r"業務改善|業務フロー|業務効率|プロセス改善",
    "生成AI": r"生成AI|ChatGPT|Claude|Copilot|AI活用|プロンプト", "初心者": r"初心者|不慣れ|未経験者向け|研修|教材|マニュアル",
}


def limits(profile):
    return {"weekly": profile["weekly_hours"] or FALLBACK_WEEKLY_HOURS,
            "hourly": profile["min_hourly"] or FALLBACK_MIN_HOURLY}


def is_closed(job, today=None):
    today = (today or dt.date.today()).isoformat()
    return bool(job["closed"]) or bool(job["deadline"] and job["deadline"] < today)


def estimate(job, cat):
    """作業時間・総額・手数料差引後の時間単価。根拠の種類（本人入力/案件に記載/推定）を付ける。"""
    qty = categories.amount(cat, job["title"], job["body"])
    if job["user_hours"]:
        hours, src = job["user_hours"], "本人入力"
    elif job["stated_hours"]:
        hours, src = job["stated_hours"], "案件に記載"
    elif job["reward_type"] == "月額":
        hours, src = None, "不明"  # 継続契約に1件分の目安時間は当てはめない
    elif qty and cat.per_unit:
        hours, src = max(1, round(qty * cat.per_unit + 1, 1)), "推定"
    elif cat.hours:
        hours, src = cat.hours, "推定"
    else:
        hours, src = None, "不明"
    lo, hi, kind = job["reward_min"], job["reward_max"], job["reward_type"]
    base = (lo + hi) / 2 if lo is not None and hi is not None else (lo if lo is not None else hi)
    total = gross_hourly = None
    if base is not None:
        if kind == "時間単価":
            gross_hourly = base
            total = base * hours if hours else None
        elif kind == "文字単価":
            m = re.findall(r"(\d[\d,]*)\s*(?:文字|字)", nfkc(job["title"] + job["body"]))
            chars = max((int(x.replace(",", "")) for x in m), default=0)
            total = base * chars if chars >= 100 else None
        elif kind not in ("月額", "件数単価"):
            total = base
    net = net_hourly = None
    fee = services.get(job["service"]).fee
    if total is not None:
        net = total - fee(total)
        net_hourly = net / hours if hours else None
    elif gross_hourly is not None:
        net_hourly = gross_hourly - fee(gross_hourly)
    return {"hours": hours, "hours_source": src, "total": total, "net": net, "net_hourly": net_hourly, "quantity": qty}


def matched_skills(job, profile):
    title, body = nfkc(job["title"]).lower(), nfkc((job["skills"] or "") + "\n" + job["body"]).lower()
    out = []
    for s in profile["skills"]:
        words = [w.strip() for w in nfkc(s["keywords"]).split(",") if w.strip()]
        in_title = [w for w in words if w.lower() in title]
        in_body = [w for w in words if w.lower() in body and w not in in_title]
        if in_title or in_body:
            out.append({"name": s["name"], "experience": s["experience"], "words": in_title + in_body,
                        "strength": (2.0 * len(in_title[:2]) + len(in_body[:3])) * EXP_FACTOR.get(s["experience"], 0.85)})
    return sorted(out, key=lambda x: -x["strength"])


def matched_experiences(job, profile):
    text = nfkc(job["title"] + "\n" + job["body"])
    return [e for e in profile["experiences"]
            if any(k in e and re.search(p, text, re.I) for k, p in EXP_WORDS.items())]


def analyze(job, profile, settings, today=None):
    job = dict(job)
    today = today or dt.date.today()
    lim = limits(profile)
    cat = categories.classify(job["title"], job["body"])
    est = estimate(job, cat)
    skills = matched_skills(job, profile)
    exps = matched_experiences(job, profile)
    gaps = risk.skill_gaps(job, profile)
    need = sum(g["required"] for g in gaps)
    risks = risk.detect(job, est, profile, lim, gaps, today)
    codes = {r["code"] for r in risks}
    text = nfkc(job["title"] + "\n" + job["body"])
    val, why, unknown = {}, {}, []

    strength = sum(s["strength"] for s in skills)
    val["fit"] = min(1, strength / 9 + 0.05 * len(exps)) - 0.3 * need
    why["fit"] = (f"一致: {'、'.join(s['name'] for s in skills[:3])}" if skills else "登録スキルとの一致なし") + \
        (f"／不足の可能性: {'、'.join(g['name'] for g in gaps)}" if gaps else "")

    n, slots = job["applicants"], max(1, job["openings"] or 1)
    if n is None:
        ease, note = 0.5, "応募者数が不明"
        unknown.append("応募者数")
    else:
        ratio = n / slots
        ease = 1.0 if ratio <= 3 else 0.85 if ratio <= 8 else 0.65 if ratio <= 15 else 0.4 if ratio <= 30 else 0.2 if ratio <= 60 else 0.05
        note = f"応募 {n}人／募集 {job['openings'] or '不明'}人"
    if re.search(r"初心者(?:OK|可|歓迎|の方も)|未経験(?:OK|可|歓迎|の方も)|実績不問|経験不問", text, re.I):
        ease, note = ease + 0.1, note + "、未経験者も対象"
    if re.search(r"(?:実績|実務経験|経験)[^\n]{0,8}(?:必須|\d+年以上)", text):
        ease, note = ease - 0.2, note + "、実績・経験が条件"
    val["ease"], why["ease"] = ease - 0.2 * need, note

    h = est["hours"]
    rec, notes = 0.5, []
    if h is None:
        unknown.append("作業時間")
    else:
        rec = 0.75 if h <= 6 else 0.65 if h <= 12 else 0.45 if h <= 25 else 0.25
        notes.append(f"約{h:g}時間（{est['hours_source']}）で完了見込み")
    if cat.key != "other" and skills:
        rec += 0.1
        notes.append(f"販売予定の分野（{cat.name}）の実績になる")
    if job["client_rating"] is not None and job["client_rating"] >= 4.5:
        rec += 0.1
        notes.append("発注者の評価が高い")
    if codes & {"client", "free_test"}:
        rec -= 0.3
        notes.append("発注者の評価や無償テストに懸念")
    if job["reward_type"] == "時間単価" and re.search(r"データ入力|コピペ", text):
        rec -= 0.2
        notes.append("定型作業のため実績として示しにくい")
    val["record"], why["record"] = rec, "、".join(notes) or "判断材料が少ない"

    if h is None:
        load, note = 0.5, "作業時間が不明"
    else:
        weeks = h / lim["weekly"]
        load = 1.0 if weeks <= 1 else 0.8 if weeks <= 2 else 0.5 if weeks <= 4 else 0.2
        note = f"週{lim['weekly']:g}時間なら約{max(1, round(weeks))}週間分" + ("" if profile["weekly_hours"] else "（稼働時間が未設定のため仮の値）")
    if job["remote"] == "不可":
        load, note = load - 0.5, note + "、リモート不可"
    if codes & {"fulltime", "weekly"}:
        load, note = load - 0.6, note + "、拘束条件あり"
    if codes & {"daytime", "deadline"}:
        load, note = load - 0.25, note + "、急ぎ・日中対応の可能性"
    val["load"], why["load"] = load, note

    nh = est["net_hourly"]
    if nh is None:
        reward, note = 0.4, "時間単価を計算できない"
        unknown.append("報酬")
    else:
        r = nh / lim["hourly"]
        reward = min(1, r / 1.5)
        note = f"手数料差引後 約{nh:,.0f}円/時（{'推定' if est['hours_source'] == '推定' else est['hours_source']}の時間で計算）"
    val["reward"], why["reward"] = reward, note

    val["continuity"] = {"あり": 1.0, "なし": 0.2}.get(job["continuous"], 0.4)
    why["continuity"] = {"あり": "継続の記載あり", "なし": "単発の記載あり"}.get(job["continuous"], "継続の記載なし（不明）")
    if job["deadline"] is None:
        unknown.append("募集期限")
    if job["client_rating"] is None and not job["client_history"]:
        unknown.append("発注者の評価・実績")
    if job["openings"] is None:
        unknown.append("募集人数")

    w = settings["weights"]
    items = [{"key": k, "label": WEIGHT_LABELS[k], "max": w[k], "points": round(max(0, min(1, val[k])) * w[k], 1), "why": why[k]}
             for k in WEIGHT_LABELS]
    score = round(sum(i["points"] for i in items))
    rank = next((r for r in "SAB" if score >= settings["ranks"][r]), "C")
    confidence = 100 - 12 * len(unknown) - (15 if est["hours_source"] == "推定" else 0) - (20 if len(job["body"]) < 80 else 0)
    if all(s["experience"] == "未確認" for s in skills):
        confidence -= 5
    confidence = max(10, min(100, confidence))
    severe = any(r["severe"] for r in risks)

    prep = []
    if gaps:
        prep.append("不足の可能性がある要件について、対応できる範囲を確認する")
    if any(s["experience"] in ("学習中", "学習済み・実績なし") for s in skills[:3]):
        prep.append("小さなサンプルを1つ作り、作業の流れを確認しておく")
    prep.append(f"確認しておくこと: {cat.ask}")
    order = sorted((i for i in items if i["max"]), key=lambda i: -i["points"] / i["max"])
    return {
        "score": score, "rank": rank, "confidence": confidence, "severe": severe,
        "items": items, "risks": risks, "estimate": est, "category": cat.name, "category_key": cat.key,
        "skills": [{k: s[k] for k in ("name", "experience", "words")} for s in skills],
        "experiences": exps, "gaps": gaps, "unknown": unknown,
        "reasons": [f"{i['label']}: {i['why']}" for i in order[:3] if i["points"] / i["max"] >= 0.6],
        "appeal": [s["name"] for s in skills[:3]] + exps[:2],
        "work": list(cat.steps), "prep": prep,
        "recommended": rank in "SA" and not severe and not is_closed(job, today),
    }


def save(con, job_id, result):
    from .db import now
    con.execute(
        "INSERT INTO analyses VALUES(?,?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET score=excluded.score,"
        "rank=excluded.rank,confidence=excluded.confidence,severe=excluded.severe,detail=excluded.detail,analyzed_at=excluded.analyzed_at",
        (job_id, result["score"], result["rank"], result["confidence"], int(result["severe"]),
         json.dumps(result, ensure_ascii=False), now()))

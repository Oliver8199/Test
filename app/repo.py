"""案件の保存・重複判定・ステータス変更。"""
import datetime as dt
import difflib
import json
import re

from . import scoring
from .db import FACT_FIELDS, get_profile, get_settings, now
from .defaults import AFTER_APPLY, PRE_APPLY, REPLIED, STATUSES, WON
from .importer import nfkc


class RuleError(ValueError):
    """利用者に見せる、操作できない理由。"""


def _norm(s):
    return re.sub(r"[\W_]+", "", nfkc(s).lower())


def find_same(con, job, is_sample):
    """同一案件（同じサービスの同じID・URL、またはIDなしで案件名と本文が同じ）。"""
    if job["external_id"]:
        row = con.execute("SELECT * FROM jobs WHERE is_sample=? AND service=? AND external_id=?",
                          (is_sample, job["service"], job["external_id"])).fetchone()
        if row:
            return row
    if job["url"]:
        row = con.execute("SELECT * FROM jobs WHERE is_sample=? AND url=?", (is_sample, job["url"])).fetchone()
        if row:
            return row
    for row in con.execute("SELECT * FROM jobs WHERE is_sample=? AND service IN (?, 'other')", (is_sample, job["service"])):
        ids_differ = job["external_id"] and row["external_id"]
        if not ids_differ and _norm(row["title"]) == _norm(job["title"]) and _norm(row["body"])[:400] == _norm(job["body"])[:400]:
            return row
    return None


def find_similar(con, job, is_sample, exclude=None):
    """別サービスへの同時掲載や再掲載の可能性がある案件。"""
    t, b = _norm(job["title"]), _norm(job["body"])[:500]
    for row in con.execute("SELECT * FROM jobs WHERE is_sample=? ORDER BY id", (is_sample,)):
        if row["id"] == exclude:
            continue
        rt, rb = _norm(row["title"]), _norm(row["body"])[:500]
        ts = difflib.SequenceMatcher(None, t, rt, autojunk=False).ratio()
        if ts < 0.6:
            continue
        bs = difflib.SequenceMatcher(None, b, rb, autojunk=False).ratio() if len(b) >= 40 and len(rb) >= 40 else 0
        if bs >= 0.85 or (ts >= 0.95 and bs >= 0.6):
            return row
    return None


def add_job(con, job, is_sample=0, fetched_at=None):
    """-> (id, "new" | "updated" | "similar")。同一案件は増やさず、読み取れた項目だけ更新する。"""
    stamp = fetched_at or now()
    same = find_same(con, job, is_sample)
    with con:
        if same:
            new = {k: job[k] for k in FACT_FIELDS if k not in ("service", "external_id") and job.get(k) not in (None, "")}
            if job["reward_min"] is not None or job["reward_max"] is not None:  # 上限と下限は組で置き換える
                new.update(reward_min=job["reward_min"], reward_max=job["reward_max"])
            if not same["external_id"] and job["external_id"]:
                new.update(service=job["service"], external_id=job["external_id"])
            if len(new.get("body", "")) < len(same["body"]) * 0.5:
                new.pop("body", None)
            new["fetched_at"] = stamp
            con.execute(f"UPDATE jobs SET {','.join(k + '=?' for k in new)} WHERE id=?", (*new.values(), same["id"]))
            job_id, result = same["id"], "updated"
        else:
            similar = find_similar(con, job, is_sample)
            row = {**{k: job.get(k) for k in FACT_FIELDS}, "is_sample": is_sample, "fetched_at": stamp, "created_at": now(),
                   "similar_to": similar["id"] if similar else None}
            row["closed"] = int(bool(row["closed"]))
            cur = con.execute(f"INSERT INTO jobs({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
            job_id, result = cur.lastrowid, "similar" if similar else "new"
    reanalyze(con, job_id)
    return job_id, result


def reanalyze(con, job_id=None):
    profile, settings = get_profile(con), get_settings(con)
    rows = con.execute("SELECT * FROM jobs" + (" WHERE id=?" if job_id else ""), (job_id,) if job_id else ()).fetchall()
    with con:
        for r in rows:
            scoring.save(con, r["id"], scoring.analyze(r, profile, settings))
    return len(rows)


def get(con, job_id):
    return con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


def analysis(con, job_id):
    r = con.execute("SELECT detail FROM analyses WHERE job_id=?", (job_id,)).fetchone()
    return json.loads(r["detail"]) if r else None


def list_jobs(con, samples=None):
    """一覧用。募集終了・推奨は、その日の日付で判定し直す。"""
    q = ("SELECT j.*, a.score, a.rank, a.confidence, a.severe, a.detail, d.body AS draft, d.extra AS draft_extra, d.updated_at AS draft_at "
         "FROM jobs j JOIN analyses a ON a.job_id=j.id LEFT JOIN drafts d ON d.job_id=j.id")
    replied = {r[0] for r in con.execute("SELECT DISTINCT job_id FROM status_history WHERE new IN (?,?,?,?)", REPLIED)}
    out = []
    for r in con.execute(q + (" WHERE j.is_sample=?" if samples is not None else ""), (samples,) if samples is not None else ()):
        j = dict(r)
        j["a"] = json.loads(j.pop("detail"))
        j["was_replied"] = j["id"] in replied  # 返信後に不採用になった案件も返信に数える
        j["is_closed"] = scoring.is_closed(j)
        j["recommended"] = j["rank"] in "SA" and not j["severe"] and not j["is_closed"]
        j["days_left"] = (dt.date.fromisoformat(j["deadline"]) - dt.date.today()).days if j["deadline"] else None
        out.append(j)
    return out


def set_status(con, job_id, status, note="", force=False):
    job = get(con, job_id)
    if status not in STATUSES:
        raise RuleError("存在しないステータスです。")
    if job["status"] == status:
        return
    values = {"status": status}
    if status in AFTER_APPLY and job["status"] not in AFTER_APPLY:
        others = con.execute(
            f"SELECT id,title,status FROM jobs WHERE id<>? AND status IN ({','.join('?' * len(AFTER_APPLY))}) "
            "AND (id=? OR similar_to=? OR (similar_to IS NOT NULL AND similar_to=?))",
            (job_id, *AFTER_APPLY, job["similar_to"], job_id, job["similar_to"])).fetchall()
        if others and not force:
            raise RuleError(f"よく似た案件「{others[0]['title']}」（{others[0]['status']}）にすでに応募しています。別の案件だと確認できた場合だけ「別案件として記録」を選んでください。")
        d = con.execute("SELECT body FROM drafts WHERE job_id=?", (job_id,)).fetchone()
        values.update(applied_at=job["applied_at"] or now(), applied_text=d["body"] if d else None)
    if status in PRE_APPLY and job["applied_at"]:
        values.update(applied_at=None, applied_text=None)
    with con:
        con.execute(f"UPDATE jobs SET {','.join(k + '=?' for k in values)} WHERE id=?", (*values.values(), job_id))
        con.execute("INSERT INTO status_history(job_id,old,new,note,at) VALUES(?,?,?,?,?)", (job_id, job["status"], status, note, now()))


def save_draft(con, job_id, body, engine, extra=None):
    """上書き前の文面は draft_history に残す。"""
    old = con.execute("SELECT * FROM drafts WHERE job_id=?", (job_id,)).fetchone()
    with con:
        if old and old["body"] != body:
            con.execute("INSERT INTO draft_history(job_id,body,engine,saved_at) VALUES(?,?,?,?)", (job_id, old["body"], old["engine"], old["updated_at"]))
        extra = json.dumps(extra, ensure_ascii=False) if extra is not None else old["extra"]
        con.execute("INSERT INTO drafts VALUES(?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET body=excluded.body,engine=excluded.engine,"
                    "extra=excluded.extra,updated_at=excluded.updated_at", (job_id, body, engine, extra, now(), now()))
    if get(con, job_id)["status"] in ("未確認", "応募候補"):
        set_status(con, job_id, "下書き作成済み")


def stats(jobs, settings):
    """応募目標期間での集計。サンプルは呼び出し側で除外しておく。"""
    lo, hi = settings["goal_start"], settings["goal_end"]
    applied = [j for j in jobs if j["applied_at"] and (not lo or j["applied_at"][:10] >= lo) and (not hi or j["applied_at"][:10] <= hi)]
    reached = lambda names: [j for j in applied if j["status"] in names]
    replied, won, n = [j for j in applied if j["was_replied"]], reached(WON), len(applied)
    return {
        "found": len(jobs), "recommended": sum(j["recommended"] and j["status"] in PRE_APPLY for j in jobs),
        "drafted": sum(bool(j["draft"]) for j in jobs), "applied": n, "goal": settings["goal_count"],
        "percent": min(100, round(100 * n / max(1, settings["goal_count"]))),
        "replied": len(replied), "talking": len(reached(["商談中"])), "won": len(won),
        "reply_rate": len(replied) / n if n else None, "win_rate": len(won) / n if n else None,
        "sales": sum(j["contract_amount"] or 0 for j in won), "applied_jobs": applied,
    }

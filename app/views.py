import csv
import datetime as dt
import io
import json
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, flash, g, jsonify, redirect, render_template, request, send_file, url_for

from . import ai, db, drafts, excel, importer, repo, services
from .scoring import is_closed
from .defaults import EXPERIENCE_LEVELS, PRE_APPLY, STATUSES, WEIGHT_LABELS

bp = Blueprint("v", __name__)
SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "sample_jobs.csv"


def con():
    if "con" not in g:
        g.con = db.connect(current_app.config["DB"])
    return g.con


def job_or_404(job_id):
    return repo.get(con(), job_id) or abort(404)


def visible_jobs():
    """実データが1件でもあれば実データだけを使う。なければサンプルを見せる。"""
    real = repo.list_jobs(con(), 0)
    return (real, False) if real else (repo.list_jobs(con(), 1), True)


@bp.app_context_processor
def common():
    return {"services": services, "statuses": STATUSES, "money": drafts.money_range, "pre_apply": PRE_APPLY,
            "has_samples": bool(con().execute("SELECT 1 FROM jobs WHERE is_sample=1 LIMIT 1").fetchone())}


def setup_steps(profile):
    todo = [
        (profile["side_job_ok"], "勤務先の副業規定を確認する", "所属先の規則に反する利用は、クラウドワークスとココナラの規約でも禁止されています。"),
        (profile["weekly_hours"] and profile["min_hourly"], "週に使える時間と最低時給を入れる", "未設定の間は、週6時間・時給1,000円の仮の値で評価します。"),
        (any(s["experience"] != "未確認" for s in profile["skills"]), "スキルの経験区分を選ぶ", "「実務経験あり」などを選ぶと、応募文に書けるようになります。"),
        (bool(profile["portfolios"]), "ポートフォリオを1つ登録する", "ブログやnoteの記事でも構いません。"),
        (bool(profile["display_name"]), "応募文で名乗る名前を入れる", ""),
    ]
    return [{"title": t, "why": w} for done, t, w in todo if not done]


@bp.get("/")
def home():
    jobs, sample = visible_jobs()
    settings, profile = db.get_settings(con()), db.get_profile(con())
    todo = [j for j in jobs if j["status"] in PRE_APPLY and not j["is_closed"]]
    by_score = lambda j: (-j["score"], j["deadline"] or "9999")
    today, seen = [], {j["similar_to"] or j["id"] for j in jobs if j["applied_at"]}
    for j in sorted((j for j in todo if j["recommended"]), key=by_score):
        group = j["similar_to"] or j["id"]
        if group not in seen and len(today) < 5:  # 同じ案件らしいものは1件だけ勧める
            seen.add(group)
            today.append(j)
    soon = sorted((j for j in todo if j["days_left"] is not None and j["days_left"] <= 3 and not j["severe"] and j["rank"] != "C"
                   and j not in today), key=lambda j: j["days_left"])[:5]
    waiting = [j for j in todo if j["draft"] and j["status"] in ("下書き作成済み", "本人確認待ち") and j not in today][:5]
    stats = repo.stats([] if sample else jobs, settings)
    left = max(0, settings["goal_count"] - stats["applied"])
    pace = None
    if settings["goal_end"]:
        days = (dt.date.fromisoformat(settings["goal_end"]) - dt.date.today()).days + 1
        pace = "目標期間が終わっています。設定で期間を見直してください。" if days <= 0 else f"残り{days}日。週あたり約{-(-left * 7 // days)}件のペースです。" if left else "目標を達成しています。"
    return render_template("home.html", jobs=jobs, sample=sample, today=today, soon=soon, waiting=waiting, stats=stats,
                           pace=pace, left=left, steps=setup_steps(profile), settings=settings)


@bp.get("/find")
def find():
    return render_template("find.html", keywords=db.get_settings(con())["keywords"])


@bp.get("/jobs")
def jobs():
    rows, sample = visible_jobs()
    a = request.args
    show = a.get("show", "open")
    if show == "open":
        rows = [j for j in rows if not j["is_closed"] and j["status"] in PRE_APPLY]
    elif show == "recommended":
        rows = [j for j in rows if j["recommended"] and j["status"] in PRE_APPLY]
    elif show == "applied":
        rows = [j for j in rows if j["applied_at"]]
    cats = sorted({j["a"]["category"] for j in rows})
    if a.get("service"):
        rows = [j for j in rows if j["service"] == a["service"]]
    if a.get("category"):
        rows = [j for j in rows if j["a"]["category"] == a["category"]]
    if a.get("q"):
        q = importer.nfkc(a["q"]).lower()
        rows = [j for j in rows if q in importer.nfkc(j["title"] + j["body"] + j["memo"]).lower()]
    keys = {"score": lambda j: (-j["score"], j["id"]),
            "reward": lambda j: -(j["a"]["estimate"]["net"] or 0),
            "hourly": lambda j: -(j["a"]["estimate"]["net_hourly"] or 0),
            "deadline": lambda j: (j["deadline"] or "9999", -j["score"]),
            "new": lambda j: -j["id"]}
    rows.sort(key=keys.get(a.get("sort"), keys["score"]))
    return render_template("jobs.html", jobs=rows, sample=sample, cats=cats, show=show, args=a)


# --- 取り込み ---------------------------------------------------------------------

@bp.route("/import", methods=["GET", "POST"])
def import_():
    if request.method == "GET":
        return render_template("import.html", text="", url="")
    text, url = request.form.get("text", ""), request.form.get("url", "").strip()
    files = [f for f in request.files.getlist("files") if f.filename]
    if not files:
        try:
            found = importer.parse_text(text, url)
        except ValueError as e:
            flash(str(e), "error")
            return render_template("import.html", text=text, url=url), 400
        if len(found) == 1:  # 1件なら、読み取り結果を確認してから保存する
            same = repo.find_same(con(), found[0], 0)
            return render_template("edit.html", job=found[0], job_id=None, same=same, action=url_for("v.create"))
        results, errors = _save_all(found), []
    else:
        results, errors = [], []
        for f in files:
            try:
                found, errs = importer.parse_file(f.filename, f.read())
                results += _save_all(found)
                errors += [f"{f.filename} {e}" for e in errs]
            except ValueError as e:
                errors.append(f"{f.filename}: {e}")
            except Exception as e:  # 1ファイルの不具合で残りを止めない
                current_app.logger.exception(e)
                errors.append(f"{f.filename}: 読み取れませんでした")
    return render_template("imported.html", results=results, errors=errors)


def _save_all(found, is_sample=0):
    out = []
    for job in found:
        job_id, how = repo.add_job(con(), job, is_sample)
        out.append({"id": job_id, "how": how, "title": job["title"]})
    return out


@bp.post("/jobs/new")
def create():
    try:
        job = importer.normalize(request.form)
    except ValueError as e:
        flash(str(e), "error")
        return render_template("edit.html", job=request.form, job_id=None, same=None, action=url_for("v.create")), 400
    job_id, how = repo.add_job(con(), job)
    flash({"new": "案件を保存しました。", "updated": "取り込み済みの案件だったため、内容を更新しました。",
           "similar": "保存しました。よく似た案件がすでにあります。重複応募に注意してください。"}[how], "ok" if how != "similar" else "warn")
    return redirect(url_for("v.detail", job_id=job_id))


@bp.get("/import/template.csv")
def csv_template():
    buf = io.StringIO()
    csv.writer(buf).writerow(importer.CSV_COLUMNS)
    return Response(buf.getvalue().encode("utf-8-sig"), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=anken_template.csv"})


@bp.post("/samples/<action>")
def samples(action):
    if action == "load":
        found, _ = importer.parse_file("sample.csv", SAMPLES.read_bytes())
        base = dt.date.today()
        for i, job in enumerate(found):  # いつ試しても募集中に見えるよう、期限を今日からの日数にする
            job["posted_at"] = (base - dt.timedelta(days=2)).isoformat()
            job["deadline"] = (base + dt.timedelta(days=-1 if job["closed"] or "募集終了" in job["title"] else 2 + i % 9)).isoformat()
        _save_all(found, 1)
        flash("サンプルデータを読み込みました。実在の案件ではありません。", "ok")
    else:
        with con() as c:
            c.execute("DELETE FROM jobs WHERE is_sample=1")
        flash("サンプルデータを削除しました。", "ok")
    return redirect(url_for("v.home"))


# --- 案件 -------------------------------------------------------------------------

@bp.get("/jobs/<int:job_id>")
def detail(job_id):
    job = job_or_404(job_id)
    row = con().execute("SELECT * FROM drafts WHERE job_id=?", (job_id,)).fetchone()
    draft = None
    if row:
        draft = {**dict(row), "extra": json.loads(row["extra"]), "issues": drafts.fact_check(row["body"], db.get_profile(con())),
                 "left": drafts.PLACEHOLDER.findall(row["body"])}
    a = repo.analysis(con(), job_id)

    return render_template("detail.html", job=job, a=a, draft=draft, closed=is_closed(job), ai_ready=ai.available(),
                           engine=db.get_settings(con())["draft_engine"],
                           similar=repo.get(con(), job["similar_to"]) if job["similar_to"] else None,
                           history=con().execute("SELECT * FROM status_history WHERE job_id=? ORDER BY id DESC", (job_id,)).fetchall(),
                           versions=con().execute("SELECT * FROM draft_history WHERE job_id=? ORDER BY id DESC LIMIT 10", (job_id,)).fetchall())


@bp.route("/jobs/<int:job_id>/edit", methods=["GET", "POST"])
def edit(job_id):
    job = job_or_404(job_id)
    action = url_for("v.edit", job_id=job_id)
    if request.method == "GET":
        return render_template("edit.html", job=job, job_id=job_id, same=None, action=action)
    try:
        new = importer.normalize(request.form)
        same = repo.find_same(con(), new, job["is_sample"])
        if same and same["id"] != job_id:
            raise ValueError(f"同じ案件「{same['title']}」がすでに登録されています。")
    except ValueError as e:
        flash(str(e), "error")
        return render_template("edit.html", job=request.form, job_id=job_id, same=None, action=action), 400
    with con() as c:
        c.execute(f"UPDATE jobs SET {','.join(k + '=?' for k in db.FACT_FIELDS)} WHERE id=?", (*(new[k] for k in db.FACT_FIELDS), job_id))
    repo.reanalyze(con(), job_id)
    flash("保存し、評価し直しました。", "ok")
    return redirect(url_for("v.detail", job_id=job_id))


@bp.post("/jobs/<int:job_id>/status")
def status(job_id):
    job_or_404(job_id)
    try:
        repo.set_status(con(), job_id, request.form.get("status", ""), force=request.form.get("force") == "1")
        flash("ステータスを更新しました。", "ok")
    except repo.RuleError as e:
        flash(str(e), "error")
        return redirect(url_for("v.detail", job_id=job_id, conflict=request.form.get("status")) + "#status")
    return redirect(url_for("v.detail", job_id=job_id) + "#status")


@bp.post("/jobs/<int:job_id>/record")
def record(job_id):
    job_or_404(job_id)
    f = request.form
    with con() as c:
        c.execute("UPDATE jobs SET memo=?, user_hours=?, contract_amount=? WHERE id=?",
                  (f.get("memo", "")[:5000], importer.to_float(f.get("user_hours")), importer.to_int(f.get("contract_amount")), job_id))
    repo.reanalyze(con(), job_id)
    flash("記録を保存しました。", "ok")
    return redirect(url_for("v.detail", job_id=job_id) + "#status")


@bp.post("/jobs/<int:job_id>/delete")
def delete(job_id):
    if job_or_404(job_id)["applied_at"]:
        flash("応募履歴のある案件は削除できません。「見送り」や「不採用」で残してください。", "error")
        return redirect(url_for("v.detail", job_id=job_id))
    with con() as c:
        c.execute("DELETE FROM jobs WHERE id=?", (job_id,))
    flash("案件を削除しました。", "ok")
    return redirect(url_for("v.jobs"))


# --- 応募文 -----------------------------------------------------------------------

@bp.post("/jobs/<int:job_id>/draft")
def make_draft(job_id):
    job = job_or_404(job_id)
    if job["applied_at"]:
        return jsonify(error="応募済みの案件です。"), 409
    engine = request.args.get("engine")
    try:
        d = drafts.generate(job, repo.analysis(con(), job_id), db.get_profile(con()), db.get_settings(con()),
                            engine if engine in ("template", "claude_cli") else None)
        repo.save_draft(con(), job_id, d["body"], d["engine"], d["extra"])
    except Exception as e:
        current_app.logger.exception(e)
        return jsonify(error="応募文を作成できませんでした。"), 500
    return jsonify(ok=True, engine=d["engine"], notice=d["extra"]["notice"])


@bp.post("/jobs/<int:job_id>/draft/save")
def save_draft(job_id):
    job = job_or_404(job_id)
    body = request.form.get("body", "").replace("\r\n", "\n").strip()
    if not body:
        flash("応募文が空です。", "error")
    else:
        has = con().execute("SELECT 1 FROM drafts WHERE job_id=?", (job_id,)).fetchone()
        extra = None if has else drafts.build_extra(dict(job), repo.analysis(con(), job_id), db.get_profile(con()), drafts.extract_questions(job["body"]))
        repo.save_draft(con(), job_id, body, "本人編集", extra)
        flash("応募文を保存しました。", "ok")
    return redirect(url_for("v.detail", job_id=job_id) + "#draft")


@bp.get("/jobs/<int:job_id>/prompt")
def prompt(job_id):
    """Claudeなどのチャットに手で貼るための依頼文。"""
    job = dict(job_or_404(job_id))
    text = ai.build_prompt(job, repo.analysis(con(), job_id), db.get_profile(con()), drafts.extract_questions(job["body"]))
    head, tail = text.rsplit("# 出力", 1)
    return Response(head + "# 出力\n応募文の本文だけを出力する。", mimetype="text/plain")


# --- 設定・出力 -------------------------------------------------------------------

@bp.route("/profile", methods=["GET", "POST"])
def profile():
    p = db.get_profile(con())
    if request.method == "POST":
        f = request.form
        lines = lambda k: [x.strip() for x in f.get(k, "").splitlines() if x.strip()]
        names, words, exps = f.getlist("skill_name"), f.getlist("skill_words"), f.getlist("skill_exp")
        p.update(display_name=f.get("display_name", "").strip(), available_note=f.get("available_note", "").strip(),
                 weekly_hours=importer.to_float(f.get("weekly_hours")) or None, min_hourly=importer.to_int(f.get("min_hourly")) or None,
                 side_job_ok=f.get("side_job_ok") == "1", experiences=lines("experiences"), certifications=lines("certifications"),
                 strengths=lines("strengths"), achievements=lines("achievements"),
                 skills=[{"name": n.strip(), "keywords": k.strip() or n.strip(), "experience": e if e in EXPERIENCE_LEVELS else "未確認"}
                         for n, k, e in zip(names, words, exps) if n.strip()])
        folio, bad = [], False
        for t, u, k in zip(f.getlist("pf_title"), f.getlist("pf_url"), f.getlist("pf_words")):
            if u.strip() and not importer.safe_url(u):
                bad = True
            elif t.strip() or u.strip():
                folio.append({"title": t.strip() or "ポートフォリオ", "url": u.strip(), "keywords": k.strip()})
        p["portfolios"] = folio
        db.save_profile(con(), p)
        n = repo.reanalyze(con())
        flash(f"プロフィールを保存し、{n}件の案件を評価し直しました。", "ok")
        if bad:
            flash("http:// または https:// で始まらないURLのポートフォリオは保存していません。", "error")
        return redirect(url_for("v.profile"))
    return render_template("profile.html", p=p, levels=EXPERIENCE_LEVELS)


@bp.route("/settings", methods=["GET", "POST"])
def settings():
    s = db.get_settings(con())
    if request.method == "POST":
        f = request.form
        new = {**s,
               "keywords": list(dict.fromkeys(x.strip() for x in f.get("keywords", "").splitlines() if x.strip())),
               "weights": {k: importer.to_int(f.get("w_" + k)) or 0 for k in WEIGHT_LABELS},
               "ranks": {r: importer.to_int(f.get("r_" + r)) or 0 for r in "SAB"},
               "goal_count": max(1, importer.to_int(f.get("goal_count")) or 40),
               "goal_start": importer.parse_date(f.get("goal_start", "")) or "", "goal_end": importer.parse_date(f.get("goal_end", "")) or "",
               "draft_engine": f.get("draft_engine") if f.get("draft_engine") in ("template", "claude_cli") else "template",
               "claude_model": f.get("claude_model") if f.get("claude_model") in ai.MODELS else ""}
        total = sum(new["weights"].values())
        error = None
        if total != 100:
            error = f"配点の合計が{total}点です。100点になるようにしてください。"
        elif not 100 >= new["ranks"]["S"] > new["ranks"]["A"] > new["ranks"]["B"] > 0:
            error = "評価ランクの境目は、S > A > B の順に大きくしてください。"
        elif new["goal_start"] and new["goal_end"] and new["goal_start"] > new["goal_end"]:
            error = "目標期間の開始日が終了日より後になっています。"
        if error:
            flash(error + "保存していません。", "error")
            return render_template("settings.html", s=new, labels=WEIGHT_LABELS, models=ai.MODELS, ai_ready=ai.available()), 400
        db.save_settings(con(), new)
        repo.reanalyze(con())
        flash("設定を保存し、案件を評価し直しました。", "ok")
        return redirect(url_for("v.settings"))
    return render_template("settings.html", s=s, labels=WEIGHT_LABELS, models=ai.MODELS, ai_ready=ai.available())


@bp.post("/export")
def export():
    rows, _ = visible_jobs()
    rows.sort(key=lambda j: -j["score"])
    s = db.get_settings(con())
    histories = {}
    for h in con().execute("SELECT * FROM status_history ORDER BY id"):
        histories.setdefault(h["job_id"], []).append(h)
    try:
        path = excel.build(rows, repo.stats(rows, s), db.get_profile(con()), s, histories, current_app.config["EXPORTS"])
    except OSError as e:
        current_app.logger.exception(e)
        flash("Excelを保存できませんでした。ディスクの空き容量と、exportsフォルダの書き込み権限を確認してください。", "error")
        return redirect(url_for("v.home"))
    return send_file(path, as_attachment=True, download_name=path.name)

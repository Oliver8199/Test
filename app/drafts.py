"""応募文の下書き。ルール方式が基本で、設定によりClaude Code（ai.py）を使う。

どちらの方式でも、プロフィールに登録された事実だけを使う。金額・納期・稼働時間は確約せず【要確認】として残す。
"""
import re

from . import ai, categories, services
from .importer import nfkc
from .scoring import limits

PLACEHOLDER = re.compile(r"【要(?:確認|記入)[^】]*】")

_ASK_HEAD = re.compile(
    r"(?:応募|ご応募|提案|ご提案|エントリー)[^\n]{0,20}(?:以下|下記|次の|記載|記入|お知らせ|教えて|回答|明記|添え)"
    r"|(?:以下|下記|次)(?:の)?[^\n]{0,14}(?:ご?記載|ご?記入|お知らせ|教えて|お答え|ご?回答|ご?明記)"
    r"|^[\s【■●◆▼〈<]*(?:応募方法|応募項目|応募時の記載事項|応募時に.*|必須記載事項|記載事項|応募フォーマット|応募テンプレート|ご質問)[】〉>\s:]*$")
_BULLET = re.compile(r"^\s*(?:[・\-*●○◆◇■□▪①-⑳]|\(?\d{1,2}[.)、)]|[①-⑳])\s*")
_HEADING = re.compile(r"^\s*(?:【[^】]+】|■[^・]{1,20}$|◆[^・]{1,20}$|▼)")


def extract_questions(body):
    """募集文で指定された回答項目を、書かれている順に取り出す。"""
    lines, out, i = body.split("\n"), [], 0
    while i < len(lines):
        if _ASK_HEAD.search(nfkc(lines[i])):
            j, blanks, got = i + 1, 0, False
            while j < len(lines):
                ln = lines[j].strip()
                if not ln:
                    blanks += 1
                    if blanks > 1 and got:
                        break
                    j += 1
                    continue
                if _HEADING.match(ln) and got and not _BULLET.match(ln):
                    break
                # 丸数字はNFKCで数字になり箇条書きと分からなくなるため、原文で判定する
                if _BULLET.match(ln):
                    item = _BULLET.sub("", ln).strip(" :：")
                    if item:
                        out.append(item)
                        got = True
                elif got or _HEADING.match(ln) is None and len(ln) > 40:
                    break
                blanks = 0
                j += 1
            i = max(j, i + 1)
        else:
            i += 1
    return list(dict.fromkeys(out))[:20]


def _portfolios(job, profile):
    text = nfkc(job["title"] + "\n" + job["body"]).lower()
    hit = [p for p in profile["portfolios"]
           if any(w.strip().lower() in text for w in nfkc(p.get("keywords", "")).split(",") if w.strip())]
    return hit or profile["portfolios"][:1]


def _exp_sentence(analysis, profile):
    exps = analysis["experiences"] or profile["experiences"][:2]
    return f"これまで、{'、'.join(exps[:3])}に携わってきました。" if exps else "【要記入：活かせる経験】"


def _skill_sentences(analysis):
    out = []
    work = [s["name"] for s in analysis["skills"][:4] if s["experience"] == "実務経験あり"]
    personal = [s["name"] for s in analysis["skills"][:4] if s["experience"] == "個人活動で経験あり"]
    if work:
        out.append(f"{'、'.join(work[:2])}は、実務で経験しています。")
    if personal:
        out.append(f"{'、'.join(personal[:2])}は、個人の活動で取り組んできました。")
    return out


def _answer(q, job, analysis, profile):
    """回答項目に、登録済みの事実で答えられれば答え、だめなら【要記入】にする。"""
    n = nfkc(q)
    if re.search(r"ポートフォリオ|作品|URL|成果物|サンプル", n):
        p = _portfolios(job, profile)
        return "、".join(f"{x['title']} {x['url']}".strip() for x in p) if p else f"【要記入：{q}】"
    if re.search(r"実績", n):
        return "、".join(profile["achievements"][:3]) or "【要記入：実績（受注実績がなければ、その旨と活かせる経験）】"
    if re.search(r"稼働|作業(?:可能)?時間|対応可能(?:な)?時間|週に?何", n):
        note = profile["available_note"] or (f"週{profile['weekly_hours']:g}時間程度" if profile["weekly_hours"] else "")
        return f"{note}【要確認：この案件で本当に確保できるか】" if note else "【要記入：稼働できる時間】"
    if re.search(r"資格", n):
        return "、".join(profile["certifications"]) or "なし"
    if re.search(r"氏名|お名前|名前|ニックネーム", n):
        return profile["display_name"] or "【要記入：お名前】"
    if re.search(r"自己紹介|自己PR|経験|経歴|職歴|スキル", n) and not re.search(r"年数|有無|何年", n):
        return _exp_sentence(analysis, profile) + "".join(_skill_sentences(analysis))
    return f"【要記入：{q}】"


def _understanding(job, analysis):
    text = nfkc(job["title"] + "\n" + job["body"])
    aud = re.search(r"([^\s、。・「」【】()をにはがで]{2,14})向け", text)
    tools = [t for t in ("PowerPoint", "Excel", "スプレッドシート", "Word", "ChatGPT", "Claude", "Copilot", "Notion", "Canva")
             if t.lower() in text.lower()]
    unit = {"teaching": "ページ", "manual": "ページ", "slides": "ページ", "writing": "文字", "excel": "件", "research": "件", "tech": "ページ"}
    qty = analysis["estimate"]["quantity"]
    bits = []
    if aud:
        bits.append(f"{aud.group(1)}向けであること")
    if qty and analysis["category_key"] in unit:
        bits.append(f"分量は{qty:,}{unit[analysis['category_key']]}ほどであること")
    if tools:
        bits.append(f"{'・'.join(tools[:3])}を使うこと")
    if job["continuous"] == "あり":
        bits.append("継続の可能性があること")
    head = f"{analysis['category']}のご依頼" if analysis["category_key"] != "other" else "ご依頼内容"
    if not bits:
        return f"{head}について、募集内容を確認いたしました。【要記入：募集文を読んで、特に大切だと感じた点】"
    return f"{head}で、{'、'.join(bits)}を確認いたしました。"


STRENGTH_FOR = {"teaching": "つまずく|小さなステップ", "manual": "小さなステップ|つまずく", "slides": "図解|整理", "writing": "分かりやすく",
                "tool": "負担を軽減|不慣れ", "excel": "整理|不慣れ", "research": "整理", "tech": "整理|図解", "ai": "負担を軽減|不慣れ"}


def template_body(job, analysis, profile, questions):
    cat = next((c for c in categories.CATEGORIES if c.key == analysis["category_key"]), categories.OTHER)
    strengths = [s for s in profile["strengths"] if re.search(STRENGTH_FOR.get(cat.key, "整理"), s)][:2]
    name = profile["display_name"] or "【要記入：お名前】"
    p = [f"はじめまして。{name}と申します。\n「{job['title']}」の募集を拝見し、応募いたしました。",
         _understanding(job, analysis)]
    about = [_exp_sentence(analysis, profile)] + _skill_sentences(analysis)
    if strengths:
        about.append(f"{'ことや、'.join(strengths)}ことを得意としています。")
    if profile["certifications"] and re.search(r"AI|ChatGPT|Copilot|Claude|プロンプト", nfkc(job["title"] + job["body"])):
        about.append(f"保有資格は{'、'.join(profile['certifications'])}です。")
    p.append("■ 活かせる経験\n" + "\n".join(about))
    p.append("■ 進め方\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(cat.steps, 1)))
    p.append(f"■ 納品物\n{cat.deliverable}\nファイル形式など、ご指定があれば合わせます。")
    folio = _portfolios(job, profile)
    if folio and not any(re.search(r"ポートフォリオ|作品|URL", nfkc(q)) for q in questions):
        p.append("■ 参考資料\n" + "\n".join(f"{x['title']} {x['url']}".strip() for x in folio[:2]))
    if questions:
        p.append("■ ご指定の項目への回答\n" + "\n".join(f"・{q}\n　{_answer(q, job, analysis, profile)}" for q in questions))
    p.append("■ 納期・報酬\n納期: 【要確認：納品できる日】\n報酬: 【要確認：希望報酬】")
    p.append(f"■ 確認したいこと\n{cat.ask}を伺えますと、より正確にご提案できます。")
    p.append("ご検討のほど、よろしくお願いいたします。")
    return "\n\n".join(p)


# --- 事実チェック -----------------------------------------------------------------

CERTS = r"MOS|TOEIC|簿記|ITパスポート|基本情報技術者|応用情報技術者|G検定|E資格|中小企業診断士|FP[123]級|宅建|PMP|QC検定|技術士|ウェブ解析士|AWS認定"
NEG = re.compile(r"ありません|ございません|ないため|持って(?:い|お)|未経験|なく、|浅い|これから")


def fact_check(text, profile):
    """登録にない実績・資格・経験年数や、勝手な確約とみられる表現を返す。空リストなら問題なし。"""
    t = nfkc(text)
    facts = nfkc("\n".join([*profile["experiences"], *profile["certifications"], *profile["achievements"], *profile["strengths"],
                            *(f"{p['title']} {p['url']}" for p in profile["portfolios"]), profile["available_note"]]))
    rules = [
        ("登録にない資格", rf"(?:{CERTS})(?=[^。\n]{{0,16}}(?:保有|取得|合格|資格|級|点|持))", 0),
        ("登録にない経験年数", r"\d+\s*年(?:以上|間|ほど|近く)?[^。\n]{0,14}(?:経験|従事|携わ|キャリア|勤務)", r"\d+\s*年"),
        ("登録にない実績件数", r"\d[\d,]*\s*(?:件|社|本|名|冊|記事|サイト|回)(?:以上|超)?[^。\n]{0,14}(?:の実績|実績が|手がけ|(?:対応|支援|担当|制作|執筆|納品|作成|受注)(?:して(?:き|お|い)|しました|いたしました|経験))", r"\d[\d,]*\s*\D"),
        ("根拠のない誇張", r"豊富な(?:実績|経験)|多数の(?:実績|企業|受注|制作)|実績(?:が|は)?(?:多数|豊富)|満足度\s*\d+|業界トップ|プロとして|専門家として", 0),
        ("納期・成果の確約", r"\d+\s*日(?:以内|後)?(?:に|で|までに)[^。\n]{0,6}(?:納品|完成|提出)(?:いた|し|でき|可能)|\d+月\d+日[^。\n]{0,6}(?:納品|完成|提出)(?:いた|し|でき|可能)|必ず[^。\n]{0,14}(?:します|いたします|できます)|保証(?:し|いた)", 0),
        ("登録にない稼働時間の約束", r"(?:週|1日|毎日)\s*\d+\s*時間", r"\d+\s*時間"),
        ("登録にない金額の提示", r"\d[\d,]*\s*(?:万|千)?円(?=[^。\n]{0,10}(?:で(?:お受け|対応|承り|お願い)|を希望|にて))", 0),
    ]
    issues = []
    for label, pat, key in rules:
        for m in re.finditer(pat, t):
            sentence = t[t.rfind("\n", 0, m.start()) + 1:].split("\n")[0]
            sentence = next((s for s in sentence.split("。") if m.group() in s), sentence)
            if NEG.search(sentence[sentence.find(m.group()):]) and "持って" not in sentence:
                continue
            token = re.search(key, m.group()).group() if key else m.group()
            if token in facts:
                continue
            issues.append(f"{label}:「{m.group()}」")
    known = {p["url"] for p in profile["portfolios"]}
    issues += [f"登録にないURL:「{u}」" for u in re.findall(r"https?://[^\s「」（）()、。]+", t) if u not in known]
    return list(dict.fromkeys(issues))


# --- 組み立て ---------------------------------------------------------------------

def reward_hint(job, analysis, profile):
    """希望報酬を本人が決めるための目安（応募文には書かない）。"""
    est, svc = analysis["estimate"], services.get(job["service"])
    out = []
    if job["reward_min"] is not None or job["reward_max"] is not None:
        out.append(f"募集の予算: {money_range(job)}")
    if est["hours"]:
        target = est["hours"] * limits(profile)["hourly"]
        gross = target
        for _ in range(60):  # 手数料が段階制でも、手取りが目標に届く額を求める
            gross = target + svc.fee(gross)
        tag = "" if profile["min_hourly"] else "（最低時給が未設定のため仮に1,000円）"
        out.append(f"作業 約{est['hours']:g}時間（{est['hours_source']}）で最低時給を確保するには {round(gross, -2):,.0f}円以上{tag}")
    out.append(f"手数料: {svc.fee_note or '要確認'}")
    return out


def money_range(job):
    lo, hi = job["reward_min"], job["reward_max"]
    if lo is None and hi is None:
        return "不明"
    kind = f"（{job['reward_type']}）" if job["reward_type"] else ""
    if lo is None:
        return f"{hi:,}円以下{kind}"
    if hi is None:
        return f"{lo:,}円以上{kind}"
    return (f"{lo:,}円" if lo == hi else f"{lo:,}〜{hi:,}円") + kind


def generate(job, analysis, profile, settings, engine=None):
    """-> {"body","engine","extra"}。AIが失敗・事実違反した場合は、理由を添えてルール方式で作る。"""
    job = dict(job)
    questions = extract_questions(job["body"])
    engine, notice, body = engine or settings["draft_engine"], "", None
    ai_confirm = []
    if engine == "claude_cli":
        try:
            body, ai_confirm = ai.write_draft(job, analysis, profile, questions, settings["claude_model"])
            issues = fact_check(body, profile)
            if issues:
                notice = "AIの下書きに登録内容で裏付けられない表現があったため破棄し、ルール方式で作成しました（" + "、".join(issues[:3]) + "）"
                body = None
        except ai.AIError as e:
            notice = f"Claude Codeを使えなかったため、ルール方式で作成しました（{e}）"
        if body is None:
            ai_confirm = []
    used = "claude_cli" if body else "template"
    body = body or template_body(job, analysis, profile, questions)
    return {"body": body, "engine": used, "extra": build_extra(job, analysis, profile, questions, ai_confirm, notice)}


def build_extra(job, analysis, profile, questions, ai_confirm=(), notice=""):
    folio = _portfolios(job, profile)
    confirm = ["希望報酬と納期を自分で決めたか"]
    confirm += [f"回答が必要: {q}" for q in questions if PLACEHOLDER.search(_answer(q, job, analysis, profile))]
    confirm += [f"対応できるか: {g['name']}（募集文: {g['evidence']}）" for g in analysis["gaps"]]
    unset = [s["name"] for s in analysis["skills"][:3] if s["experience"] == "未確認"]
    if unset:
        confirm.append(f"経験区分が未確認のため応募文に書いていないスキル: {'、'.join(unset)}")
    confirm += [c for c in ai_confirm if c not in confirm]
    form = [{"label": "提案・希望金額", "value": "本人が決定", "hint": " ／ ".join(reward_hint(job, analysis, profile))},
            {"label": "納品予定日", "value": "本人が決定", "hint": f"募集期限: {job['deadline'] or '不明'}"},
            {"label": "応募メッセージ", "value": "下書きを貼り付け", "hint": ""}]
    form += [{"label": q, "value": _answer(q, job, analysis, profile), "hint": "募集文で指定された項目"} for q in questions]
    check = ["【要確認】【要記入】がすべて埋まっている", "募集文の指定項目にすべて答えている", "書いた経験・資格・実績はすべて事実である",
             "勤務先の機密や、特定につながる情報を書いていない", "金額・納期・稼働時間は無理なく守れる", "案件がまだ募集中である", "同じ案件に応募していない"]
    if any(r["code"] == "ai_ban" for r in analysis["risks"]):
        check.insert(0, "生成AIの使用条件を確認した（応募文も自分の言葉で書き直した）")
    return {"questions": questions, "confirm": confirm, "form": form, "checklist": check, "notice": notice,
            "portfolio": folio or [], "portfolio_note": "" if folio else f"未登録。{analysis['category']}の小さなサンプルを1点作ると応募に使えます"}

"""Excel出力。蓄積の本体はDBにあり、出力のたびに日時付きの新しいファイルを作る（既存ファイルは上書きしない）。"""
import datetime as dt
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import services
from .defaults import STATUSES, WEIGHT_LABELS
from .drafts import money_range

FONT = "Meiryo UI"
HEAD = PatternFill("solid", fgColor="1F4E5F")
RANK = {"S": "F9D67A", "A": "BFE3C6", "B": "CFE2F3", "C": "E3E3E3"}
LINE = Border(bottom=Side(style="thin", color="D5DADD"))
LISTING_STATUSES = ["アイデア", "競合調査済み", "企画作成済み", "下書き作成済み", "サンプル制作中", "出品済み", "改善中"]
UNKNOWN = "不明"


def _put(ws, row, col, value, bold=False, color=None):
    c = ws.cell(row, col)
    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub("", value)[:32000]
    c.value = value
    if isinstance(value, str):
        c.data_type = "s"  # 案件文が「=」で始まっていても数式として実行させない
    c.font = Font(name=FONT, size=10, bold=bold, color=color)
    c.alignment = Alignment(wrap_text=True, vertical="top")
    return c


def _table(ws, headers, rows, note="", dropdown=None, max_height=400):
    """headers: [(見出し, 列幅)]。セル値が (文字, URL) の組ならハイパーリンクにする。"""
    start = 1
    if note:
        _put(ws, 1, 1, note, color="7A4B00").alignment = Alignment(vertical="center")
        start = 2
    for i, (name, width) in enumerate(headers, 1):
        c = _put(ws, start, i, name, True, "FFFFFF")
        c.fill = HEAD
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[start].height = 32
    for r, row in enumerate(rows, start + 1):
        lines = 1
        for i, v in enumerate(row, 1):
            link = None
            if isinstance(v, tuple):
                v, link = v
            c = _put(ws, r, i, UNKNOWN if v is None else v)
            c.border = LINE
            if link:
                c.hyperlink = link
                c.font = Font(name=FONT, size=10, color="0563C1", underline="single")
            if headers[i - 1][0] == "ランク" and v in RANK:
                c.fill = PatternFill("solid", fgColor=RANK[v])
                c.font = Font(name=FONT, size=10, bold=True)
            if isinstance(v, str):
                w = headers[i - 1][1] / 1.9
                lines = max(lines, sum(1 + int(len(x) // max(w, 1)) for x in v.split("\n")))
        ws.row_dimensions[r].height = min(max_height, 16 * lines + 4)
    last = max(start + 1, start + len(rows))
    ws.auto_filter.ref = f"A{start}:{get_column_letter(len(headers))}{last}"
    ws.freeze_panes = ws.cell(start + 1, min(3, len(headers)))
    names = [h[0] for h in headers]
    if "ステータス" in names:
        dv = DataValidation(type="list", formula1='"' + ",".join(dropdown or STATUSES) + '"', allow_blank=True)
        ws.add_data_validation(dv)
        col = get_column_letter(names.index("ステータス") + 1)
        dv.add(f"{col}{start + 1}:{col}{max(last, start + 200)}")


def _hours(j):
    e = j["a"]["estimate"]
    return f"{e['hours']:g}時間（{e['hours_source']}）" if e["hours"] else None


def _risk(j):
    return "\n".join(("【重大】" if r["severe"] else "") + r["message"] for r in j["a"]["risks"]) or "検出なし"


def _pct(x):
    return "データなし" if x is None else f"{x:.0%}"


def group(jobs, key):
    g = defaultdict(list)
    for j in jobs:
        g[key(j)].append(j)
    return sorted(g.items(), key=lambda kv: -len(kv[1]))


def build(jobs, stats, profile, settings, histories, out_dir):
    wb = Workbook()
    sample = any(j["is_sample"] for j in jobs)
    mark = "※サンプルデータです。実在の案件ではありません。" if sample else ""
    stamp = dt.datetime.now()
    ws = wb.active
    ws.title = "営業ダッシュボード"
    period = f"{settings['goal_start'] or '指定なし'} 〜 {settings['goal_end'] or '指定なし'}"
    _table(ws, [("項目", 30), ("値", 30), ("補足", 60)], [
        ("出力日時", f"{stamp:%Y-%m-%d %H:%M}", mark), ("目標期間", period, ""),
        ("案件数", stats["found"], "取り込み済みの全案件"), ("応募推奨", stats["recommended"], "S・Aランク、重大リスクなし、募集中、未応募"),
        ("応募文作成済み", stats["drafted"], ""), ("応募済み", stats["applied"], f"目標 {stats['goal']}件に対して {stats['percent']}%"),
        ("返信", stats["replied"], f"返信率 {_pct(stats['reply_rate'])}"), ("商談中", stats["talking"], ""),
        ("受注", stats["won"], f"受注率 {_pct(stats['win_rate'])}"), ("売上", f"{stats['sales']:,}円", "契約金額として入力された額の合計（手数料差引前）")])

    def base(j):
        return (services.get(j["service"]).name + ("（サンプル）" if j["is_sample"] else ""), (j["title"], j["url"]) if j["url"] else j["title"])

    ws = wb.create_sheet("案件リサーチ一覧")
    _table(ws, [("サービス名", 16), ("案件名", 42), ("ランク", 8), ("総合評価（推定）", 11), ("確信度%", 9), ("ステータス", 15), ("案件ID", 13),
                ("報酬", 24), ("想定作業時間", 16), ("手取り時給（推定）", 13), ("応募者数", 9), ("募集人数", 9), ("募集開始日", 12), ("募集期限", 12),
                ("状態", 10), ("必要スキル", 24), ("発注者の評価", 10), ("発注者の過去実績", 18), ("リモート", 9), ("継続", 8), ("リスク（推定）", 40),
                ("募集内容", 70), ("情報取得日時", 19), ("メモ", 24)],
           [(*base(j), j["rank"], j["score"], j["confidence"], j["status"], j["external_id"], money_range(j), _hours(j),
             round(j["a"]["estimate"]["net_hourly"]) if j["a"]["estimate"]["net_hourly"] is not None else None,
             j["applicants"], j["openings"], j["posted_at"], j["deadline"], "募集終了" if j["is_closed"] else "募集中",
             j["skills"], j["client_rating"], j["client_history"], j["remote"], j["continuous"], _risk(j), j["body"], j["fetched_at"], j["memo"]) for j in jobs], mark, max_height=100)

    ws = wb.create_sheet("優先応募案件一覧")
    _table(ws, [("サービス名", 16), ("案件名", 42), ("ランク", 8), ("総合評価（推定）", 11), ("確信度%", 9), ("ステータス", 15), ("募集期限", 12), ("報酬", 24),
                ("推奨する理由", 50), ("活用できるスキル", 34), ("活用できる経験", 30), ("注意点", 40), ("受注後の準備", 40)],
           [(*base(j), j["rank"], j["score"], j["confidence"], j["status"], j["deadline"], money_range(j), "\n".join(j["a"]["reasons"]),
             "\n".join(s["name"] for s in j["a"]["skills"]), "\n".join(j["a"]["experiences"]), _risk(j), "\n".join(j["a"]["prep"]))
            for j in jobs if j["recommended"] and j["status"] in ("未確認", "応募候補", "下書き作成済み", "本人確認待ち")], mark)

    ws = wb.create_sheet("応募文下書き")

    rows = []
    for j in jobs:
        if j["draft"]:
            x = json.loads(j["draft_extra"])
            rows.append((*base(j), j["status"], j["draft"], "\n".join(f"・{c}" for c in x["confirm"]),
                         "\n".join(f"{f['label']}: {f['value']}" for f in x["form"]), "\n".join(f"□ {c}" for c in x["checklist"]), j["draft_at"]))
    _table(ws, [("サービス名", 16), ("案件名", 38), ("ステータス", 15), ("応募文（下書き）", 80), ("本人への確認事項", 46), ("入力項目", 46), ("応募前チェック", 40), ("更新日時", 19)], rows, mark)

    ws = wb.create_sheet("応募履歴")
    _table(ws, [("サービス名", 16), ("案件名", 42), ("ステータス", 15), ("応募日時", 19), ("契約金額", 12), ("応募時の文面", 80), ("ステータスの変化", 50), ("メモ", 30)],
           [(*base(j), j["status"], j["applied_at"], j["contract_amount"] if j["contract_amount"] is not None else "未入力", j["applied_text"] or "記録なし",
             "\n".join(f"{h['at'][:16]} {h['old']}→{h['new']}" for h in histories.get(j["id"], [])), j["memo"]) for j in jobs if j["applied_at"]], mark)

    later = "Phase 3で自動作成に対応予定の用紙です。手で書き込めますが、次回の出力ファイルには引き継がれません。"
    ws = wb.create_sheet("競合リサーチ一覧")
    _table(ws, [(h, 18) for h in ("サービス名", "出品タイトル", "キャッチコピー", "サービスURL", "販売価格", "販売実績", "評価", "レビュー数", "サービス内容", "納品形式",
                                  "納期", "オプション", "出品者の強み", "想定ターゲット", "サムネイルの特徴", "情報取得日時")], [], later)

    ws = wb.create_sheet("需要・価格相場分析")
    rows = []
    for cat, js in group(jobs, lambda j: j["a"]["category"]):
        fixed = [(j["reward_min"] if j["reward_max"] is None else j["reward_max"]) for j in js
                 if j["reward_type"] == "固定" and (j["reward_min"] is not None or j["reward_max"] is not None)]
        apps = [j["applicants"] for j in js if j["applicants"] is not None]
        rows.append((cat, len(js), f"{median(fixed):,.0f}円（{len(fixed)}件）" if fixed else None, f"{median(apps):g}人（{len(apps)}件）" if apps else None,
                     "件数が少なく参考程度" if len(js) < 10 else "仮説として扱う"))
    _table(ws, [("ジャンル（推定）", 26), ("取り込み件数", 13), ("固定報酬の上限の中央値", 26), ("応募者数の中央値", 22), ("読み方", 30)], rows,
           "取り込んだ案件だけの集計です。市場全体の需要や相場を示すものではありません。")

    ws = wb.create_sheet("新規出品候補")
    _table(ws, [(h, 20) for h in ("出品先", "サービス名", "ステータス", "想定顧客", "課題", "提供価値", "対応範囲", "対応できない範囲", "納品物", "初期価格", "通常価格",
                                  "高単価価格", "想定作業時間", "差別化", "準備")], [], later, LISTING_STATUSES)
    ws = wb.create_sheet("出品ページ下書き")
    _table(ws, [(h, 24) for h in ("出品タイトル", "キャッチコピー", "ステータス", "サービス説明文", "メリット", "提供の流れ", "購入前のお願い", "注意事項", "よくある質問", "価格設定",
                                  "有料オプション", "サムネイル構成案")], [], later, LISTING_STATUSES)
    ws = wb.create_sheet("既存出品改善案")
    _table(ws, [(h, 22) for h in ("出品タイトル", "ステータス", "改善項目", "改善前", "改善後", "変更日", "閲覧数", "お気に入り数", "問い合わせ数", "販売数", "結果")], [], later, LISTING_STATUSES)

    ws = wb.create_sheet("営業活動の振り返り")
    rows = []
    for label, key in (("サービス別", lambda j: services.get(j["service"]).name), ("ジャンル別", lambda j: j["a"]["category"])):
        for name, js in group(stats["applied_jobs"], key):
            r, w = sum(j["was_replied"] for j in js), sum(j["status"] in ("受注", "納品済み") for j in js)
            rows.append((label, name, len(js), r, f"{r / len(js):.0%}", w, f"{w / len(js):.0%}", "参考値（10件未満のため結論を出さない）" if len(js) < 10 else "仮説として扱う"))
    _table(ws, [("区分", 14), ("名前", 28), ("応募", 9), ("返信", 9), ("返信率", 10), ("受注", 9), ("受注率", 10), ("読み方", 42)], rows, "目標期間内に応募した案件の集計です。")

    ws = wb.create_sheet("プロフィール・設定")
    unset = "未設定"
    rows = [("スキル", s["name"], s["experience"]) for s in profile["skills"]]
    rows += [("経験", e, "") for e in profile["experiences"]] + [("資格", c, "") for c in profile["certifications"]]
    rows += [("実績", a, "") for a in profile["achievements"] or ["未登録"]] + [("ポートフォリオ", p["title"], p["url"]) for p in profile["portfolios"]]
    rows += [("稼働", "週あたり稼働時間", profile["weekly_hours"] or unset), ("稼働", "最低希望時給", profile["min_hourly"] or unset)]
    rows += [("配点", WEIGHT_LABELS[k], v) for k, v in settings["weights"].items()] + [("評価ランク", k, f"{v}点以上") for k, v in settings["ranks"].items()]
    rows += [("検索キーワード", k, "") for k in settings["keywords"]]
    _table(ws, [("区分", 18), ("項目", 46), ("内容", 40)], rows, "変更はアプリの設定画面で行います。")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    base_name = f"営業支援_{'サンプル_' if sample else ''}{stamp:%Y%m%d_%H%M%S}"
    path, n = out / f"{base_name}.xlsx", 1
    while path.exists():
        n += 1
        path = out / f"{base_name}_{n}.xlsx"
    wb.save(path)
    return path

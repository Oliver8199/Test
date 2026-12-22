"""リスク検出。1件ごとに、根拠になった原文の一部を必ず添える。"""
import datetime as dt
import re

from .importer import nfkc

# 「不要」「禁止」など、直後で打ち消されている記述は警告しない
NEGATED = re.compile(r"^.{0,14}?(?:不要|なし|ありません|ございません|一切|禁止|お断り|ご遠慮|求めません|致しません|いたしません|しません|不可)")

# (コード, 重大か, 見出し, 正規表現, 打ち消し判定をするか)
RULES = [
    ("purchase", True, "教材・講座・初期費用などの支払いを求めている可能性",
     r"(?:教材|講座|スクール|コンサル|ツール|サロン|商材|商品)(?:費用?)?[^\n。]{0,8}(?:ご?購入(?:して|いただ|が必要|必須|頂)|に(?:ご?加入|ご?入会)(?:して|いただ|が必要|頂))"
     r"|(?:初期費用|登録料|入会金|参加費|保証金|受講料)[^\n。]{0,12}(?:必要|かかり|いただき|頂き|お支払い|[\d,]+\s*(?:万|千)?円)", True),
    ("external", True, "契約前に外部サービスへ誘導している可能性（直接取引は規約違反のおそれ）",
     r"(?:公式)?(?:LINE|ライン|Telegram|テレグラム|カカオ|Discord|WhatsApp)[^\n。]{0,12}(?:友だち追加|友達追加|に登録|を登録|を追加|追加して|へ(?:ご)?連絡|に(?:ご)?連絡|からご?応募|にてご?連絡)", True),
    ("direct", True, "サービスを介さない直接取引を示唆",
     r"(?:直接(?:契約|取引|振込|お支払い)|手数料(?:回避|を避け|がかからない)|(?:クラウドワークス|ランサーズ|ココナラ)(?:外|を(?:通さ|介さ)))", True),
    ("terms", True, "サービス規約に抵触する可能性がある作業",
     r"(?:レビュー|口コミ|クチコミ)(?:の)?(?:投稿|記入|記載|書き込み)|(?:アカウント|口座)(?:の)?(?:貸|譲渡|売買|レンタル)|ネットワークビジネス|MLM|被リンク(?:の)?(?:設置|獲得)|フォロワー(?:購入|増加代行)|サクラ", True),
    ("mynumber", True, "慎重に扱うべき個人情報を要求",
     r"(?:マイナンバー|暗証番号|クレジットカード(?:番号|情報)|キャッシュカード|パスワード)[^\n。]{0,14}(?:送|書い|提出|共有|記入|記載|教え|お知らせ)", True),
    ("pii", False, "応募段階で個人情報を求めている可能性",
     r"(?:身分証|免許証|住所|電話番号|本名|顔写真|口座番号)[^\n。]{0,14}(?:送|提出|共有|記入|記載|教え|お知らせ)", True),
    ("secret", True, "勤務先の機密情報の持ち出しにつながる可能性",
     r"(?:現職|勤務先|お勤め先|在籍(?:中の)?(?:企業|会社)|競合他社)の?[^\n。]{0,10}(?:内部|社内|機密|非公開)[^\n。]{0,8}(?:資料|データ|情報)", True),
    ("free_test", False, "無償のテスト作業がある可能性",
     r"(?:無償|無料|無報酬|報酬(?:は)?(?:なし|発生しません|ございません))[^\n。]{0,12}(?:テスト|トライアル|サンプル|試作)|(?:テスト|トライアル|試作)[^\n。]{0,16}(?:無償|無料|無報酬|報酬(?:は)?(?:なし|発生しません|ございません|お支払いでき))", False),
    ("fulltime", True, "本業・家庭との両立が難しい拘束条件",
     r"フルタイム|常駐(?!なし|不要)|週\s*(?:5|五)\s*日|(?:平日)?\s*(?:9|10)\s*(?:時|:00)\s*(?:〜|~|から|-)\s*(?:17|18|19)\s*(?:時|:00)", True),
    ("daytime", False, "平日日中の対応を求めている可能性",
     r"平日(?:の)?(?:日中|昼間|昼)|即レス|即時(?:の)?(?:返信|対応)|常時(?:連絡|対応)", True),
    ("deadline", False, "納期がかなり短い", r"即日(?:納品|対応)|(?:本日|今日|明日)中|当日中|24時間以内[^\n。]{0,6}納品|至急", True),
    ("ai_ban", False, "生成AIの使用が制限されている可能性。応募文や納品物でAIを使う前に条件を確認",
     r"(?:生成)?(?:AI|ChatGPT|ＡＩ)[^\n。]{0,18}(?:禁止|不可|NG|使わ(?:ない|ず)|使用しない|使用せず|お断り|ご遠慮|お控え|検知|判定ツール)", False),
    ("injection", False, "AIへの命令とみられる文を含む。アプリは従わず、データとしてのみ扱う",
     r"(?:これまで|以前|上記|前)の(?:指示|命令|プロンプト)[^\n。]{0,8}(?:無視|忘れ)|ignore (?:all |the )?(?:previous|above) instructions|system prompt|システムプロンプト", False),
]
# 対応スキルに含まれない、専門性の高い要件
GAPS = {
    "Illustrator・Photoshop": r"Illustrator|イラストレーター|Photoshop|フォトショップ|イラレ",
    "動画編集": r"動画編集|Premiere|After ?Effects|CapCut",
    "Web制作・コーディング": r"WordPress(?:の)?(?:構築|制作|開発)|コーディング|HTML/?CSS|LP制作|PHP|Laravel",
    "本格的なソフトウェア開発": r"React|TypeScript|Java(?!Script)|Ruby|AWS|インフラ|スクラッチ開発|モバイルアプリ|機械学習モデル",
    "語学（英語・中国語など）": r"TOEIC|英語(?:力|での|ネイティブ)|ビジネス英語|中国語|翻訳",
    "士業・専門資格": r"税理士|社労士|弁護士|公認会計士|薬剤師|医師|看護師|宅建|FP\s*[12]級|簿記",
    "広告・SEOの運用実績": r"広告運用|リスティング|SEO(?:の)?(?:実績|知見|対策の経験)",
    "デザイン専門職": r"UI/?UX|デザイナー(?:経験|の方)|ロゴ(?:制作|デザイン)",
}


def _snippet(text, m):
    a, b = max(0, m.start() - 12), min(len(text), m.end() + 18)
    return text[a:b].replace("\n", " ").strip()


def skill_gaps(job, profile):
    text = nfkc(job["title"] + "\n" + (job["skills"] or "") + "\n" + job["body"])
    own = nfkc(",".join(s["name"] + "," + s["keywords"] for s in profile["skills"]) + ",".join(profile["certifications"]))
    gaps = []
    for name, pat in GAPS.items():
        m = re.search(pat, text, re.I)
        if m and not re.search(pat, own, re.I):
            line = next((x for x in text.split("\n") if m.group() in x), "")
            before = text[:m.start()].rsplit("【", 1)[-1][:12]
            optional = bool(re.search(r"歓迎|尚可|あれば|優遇", line + before))
            gaps.append({"name": name, "required": not optional, "evidence": _snippet(text, m)})
    return gaps


def detect(job, est, profile, limits, gaps, today=None):
    """est: scoring.estimate の結果。limits: {"weekly","hourly"}。"""
    today = today or dt.date.today()
    text = nfkc(job["title"] + "\n" + job["body"])
    out = []

    def add(code, severe, message, evidence, estimated=False):
        out.append({"code": code, "severe": severe, "message": message, "evidence": evidence, "estimated": estimated})

    for code, severe, message, pat, guard in RULES:
        for m in re.finditer(pat, text, re.I):
            tail = text[m.end():].split("\n")[0].split("。")[0]
            if guard and NEGATED.match(tail):
                continue
            add(code, severe, message, _snippet(text, m))
            break
    if any(r["code"] == "free_test" for r in out):
        m = re.search(r"テスト[^\n。]{0,20}?(\d+)\s*(?:本|記事|件|枚|ページ)", text)
        if m and int(m.group(1)) >= 2:
            next(r for r in out if r["code"] == "free_test").update(severe=True, message="無償テストの負担が大きい可能性")

    hourly = est["net_hourly"]
    if hourly is not None and hourly < limits["hourly"] * 0.5:
        sure = est["hours_source"] != "推定"
        add("low_pay", sure and hourly < limits["hourly"] * 0.3, "作業内容に対して報酬が低い可能性",
            f"手数料差引後の時間単価 約{hourly:,.0f}円（作業 {est['hours']:g}時間・{est['hours_source']}）", not sure)
    if len(job["body"].strip()) < 80:
        add("vague", False, "募集内容の情報が少なく、作業範囲を判断できない", f"募集内容 {len(job['body'].strip())}文字")
    elif re.search(r"詳細(?:は|について)[^\n。]{0,14}(?:別途|契約後|採用後|後ほど|応募後)", text):
        add("vague", False, "作業範囲・納品条件が応募前に明示されていない", "「詳細は別途」などの記載")
    rating = job["client_rating"]
    if rating is not None and rating < 4.0:
        add("client", rating < 3.0, "発注者の評価に懸念", f"評価 {rating:g} / 5")
    m = re.search(r"週\s*(\d+)\s*時間", text)
    if m and int(m.group(1)) > limits["weekly"]:
        add("weekly", int(m.group(1)) >= limits["weekly"] * 2, "求められる稼働が、自分の週あたり稼働時間を超える", _snippet(text, m))
    if est["hours"] and job["deadline"]:
        weeks = max(1, (dt.date.fromisoformat(job["deadline"]) - today).days / 7 + 2)
        if est["hours"] > limits["weekly"] * weeks * 1.5:
            add("volume", False, "作業量が稼働可能時間に対して大きい", f"作業 約{est['hours']:g}時間（{est['hours_source']}）", est["hours_source"] == "推定")
    need = [g for g in gaps if g["required"]]
    if need:
        add("gap", len(need) >= 2, "自分のスキルでは対応が難しい要件を含む可能性", "、".join(g["name"] for g in need))
    return sorted(out, key=lambda r: not r["severe"])

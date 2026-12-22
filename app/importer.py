"""本人がコピー・保存した案件情報（テキスト / HTML / CSV）を、案件データに変換する。

このモジュールは外部へ通信しない。読み取れなかった項目は None（画面では「不明」）のままにし、推測で埋めない。
"""
import csv
import datetime as dt
import io
import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit

from . import services


class ImportError_(ValueError):
    """利用者に見せる取り込みエラー。"""


NUM = r"[\d,]+(?:\.\d+)?"
MONEY = re.compile(rf"({NUM})\s*(千|万)?\s*円")
SEPARATOR = re.compile(r"^\s*={5,}\s*$", re.M)


def nfkc(s):
    return unicodedata.normalize("NFKC", s or "")


def to_int(s):
    m = re.search(r"\d[\d,]*", nfkc(str(s if s is not None else "")))
    return int(m.group().replace(",", "")) if m else None


def to_float(s):
    m = re.search(r"\d+(?:\.\d+)?", nfkc(str(s if s is not None else "")).replace(",", ""))
    return float(m.group()) if m else None


def safe_url(url):
    """http/https 以外（javascript: など）は捨てる。"""
    url = (url or "").strip()
    try:
        p = urlsplit(url)
    except ValueError:
        return None
    return url if p.scheme in ("http", "https") and p.hostname else None


def canonical_url(url):
    """計測用パラメータなどを除き、同じ案件のURLを同じ形にそろえる。"""
    url = safe_url(url)
    if not url:
        return None
    p = urlsplit(url)
    svc = services.from_url(url)
    query = "" if svc and svc.external_id(url) else p.query
    return urlunsplit((p.scheme, p.netloc.lower(), p.path.rstrip("/") or "/", query, ""))


def parse_money(text):
    """'5千円 〜 1万円' -> (5000, 10000)。'5千円未満' -> (None, 5000)。"""
    text = nfkc(text)
    found = []
    for m in MONEY.finditer(text):
        value = float(m.group(1).replace(",", "") or 0) * {"千": 1000, "万": 10000}.get(m.group(2), 1)
        found.append((int(value) if value == int(value) else value, text[m.end():m.end() + 6].strip()))
    if not found:
        return None, None
    if len(found) == 1:
        value, tail = found[0]
        if re.match(r"(未満|以下|まで)", tail):
            return None, value
        if re.match(r"(以上|~|〜)", tail):
            return value, None
        return value, value
    a, b = found[0][0], found[1][0]
    return (a, b) if a <= b else (a, a)


def parse_date(text, today=None):
    today = today or dt.date.today()
    text = nfkc(text)
    try:
        m = re.search(r"(20\d\d)\s*[年/.\-]\s*(\d{1,2})\s*[月/.\-]\s*(\d{1,2})", text)
        if m:
            return dt.date(*map(int, m.groups())).isoformat()
        m = re.search(r"(?<!\d)(\d{1,2})\s*[月/]\s*(\d{1,2})(?!\d)", text)
        if m:  # 年の記載がない: 今日に近い年とみなす（年末年始をまたぐ締切のため）
            month, day = map(int, m.groups())
            options = [dt.date(y, month, day) for y in (today.year - 1, today.year, today.year + 1)]
            return min(options, key=lambda d: abs((d - today).days)).isoformat()
    except ValueError:
        return None
    if re.search(r"本日(終了|締切|まで)", text):
        return today.isoformat()
    m = re.search(r"(?:残り|あと)\s*(\d+)\s*日", text)
    return (today + dt.timedelta(days=int(m.group(1)))).isoformat() if m else None


class _Text(HTMLParser):
    BLOCK = {"p", "div", "li", "br", "tr", "td", "th", "dt", "dd", "h1", "h2", "h3", "h4", "section",
             "article", "ul", "ol", "table", "dl", "header", "footer", "a", "button"}
    SKIP = {"script", "style", "noscript", "template", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.url, self.h1, self._h1, self.title, self._title = [], 0, None, "", False, "", False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "link" and a.get("rel") == "canonical":
            self.url = a.get("href") or self.url
        elif tag == "meta" and a.get("property") == "og:url":
            self.url = self.url or a.get("content")
        elif tag == "h1":
            self._h1 = not self.h1.strip()
        elif tag == "title":
            self._title = True
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "h1":
            self._h1 = False
        elif tag == "title":
            self._title = False
        if tag in self.BLOCK and tag != "br":
            self.out.append("\n")

    def handle_data(self, data):
        if self.skip:
            return
        if self._title:
            self.title += data
            return
        if self._h1:
            self.h1 += data
        self.out.append(data)


def html_to_text(html):
    p = _Text()
    p.feed(html)
    p.close()
    title = " ".join(p.h1.split()) or re.split(r"\s*[|｜]\s*", p.title.strip())[0]
    return "".join(p.out), p.url, title or None


def _lines(text):
    raw = re.split(r"[\n\t]", (text or "").replace("\r\n", "\n").replace("\r", "\n"))
    return [ln.strip(" \u3000\u00a0") for ln in raw]


def _find(lines, labels, look=3):
    """見出しの値を返す。'見出し：値' と、見出しの次の行に値がある形の両方に対応。"""
    for i, ln in enumerate(lines):
        n = nfkc(ln).strip("【】■●・ ")
        for lab in labels:
            if n == lab or n in (lab + ":", ):
                return " ".join([x for x in lines[i + 1:i + 12] if x][:look])
            m = re.match(rf"{re.escape(lab)}\s*[:】]\s*(.+)", n)
            if m:
                return m.group(1)
            m = re.match(rf"{re.escape(lab)}\s+(\S.*)", n)
            if m and re.search(r"\d|本日|残り|あと", m.group(1)) and len(n) < 60:
                return m.group(1)
    return None


def _is_marker(line, markers):
    n = nfkc(line).strip("【】■●・: ")
    return any(n == m or (n.startswith(m) and len(n) <= len(m) + 4) for m in map(nfkc, markers))


def _body(lines, svc):
    starts = svc.body_start or ("募集内容", "仕事の詳細", "依頼概要", "業務内容", "依頼内容")
    ends = svc.body_end + ("この募集内容に似ている仕事", "この仕事に似た仕事", "応募者一覧")
    whole = "\n".join(lines).strip()
    start = next((i for i, ln in enumerate(lines) if _is_marker(ln, starts)), None)
    if start is None:
        begin = 0
    else:
        begin = start + 1
        while begin < len(lines) and (not lines[begin] or _is_marker(lines[begin], starts)):
            begin += 1
    end = next((i for i in range(begin, len(lines)) if _is_marker(lines[i], ends)), len(lines))
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines[begin:end])).strip()
    return body if len(body) >= 30 else re.sub(r"\n{3,}", "\n\n", whole)


BUDGET = ["予算", "固定報酬制", "時間単価制", "報酬", "報酬額", "提示した予算", "募集予算", "契約金額(税込)", "契約金額", "想定報酬", "単価"]


def _title(lines, url_line=None):
    n = [nfkc(x) for x in lines]
    stop = next((i for i, x in enumerate(n) if any(x == b or x.startswith(b + ":") for b in BUDGET)), len(n))
    head = [x for x in lines[:stop] if 8 <= len(x) <= 120 and not x.startswith(("http", "・", "【業務内容"))]
    strong = [x for x in head if re.search(r"募集|ます|お願い|できる方|ください|したい|求む", x)]
    wanted = strong or [x for x in head if re.search(r"依頼|作成|制作|作業|代行|開発|リサーチ|仕事", x)]
    # 本文だけを貼り付けた場合は先頭行が、ページ全体なら予算欄より前の募集文らしい行が案件名になる
    if stop < len(n) and wanted:
        dup = [x for x in wanted if head.count(x) > 1]
        return (dup or wanted)[-1]
    return (head or [x for x in lines if x] or [""])[0][:120]


def parse_page(text, url=None, title=None, today=None):
    """案件ページ1件分のテキスト -> 案件dict（読み取れた事実のみ）。"""
    lines = _lines(text)
    if not url:
        first = next((x for x in lines if x), "")
        if safe_url(first):
            url = first
            lines = lines[lines.index(first) + 1:]
    if not any(lines):
        raise ImportError_("案件の本文が空です。案件ページの文章を貼り付けてください。")
    url = canonical_url(url)
    svc = services.from_url(url) or services.OTHER
    # 似た案件の一覧に書かれた予算や期限を拾わないよう、項目の読み取りは手前までに限る
    cut = next((i for i, x in enumerate(lines) if "似ている仕事" in x or "似た仕事" in x), len(lines))
    page = lines[:cut]
    body = _body(page, svc)
    joined = nfkc("\n".join(page))

    reward_text = _find(page, BUDGET) or ""
    lo, hi = parse_money(reward_text)
    if lo is None and hi is None:
        reward_text = next((nfkc(x) for x in page if MONEY.search(nfkc(x)) and re.search(r"報酬|予算|単価|時給|文字", nfkc(x))), "")
        lo, hi = parse_money(reward_text)
    kind = None
    if lo is not None or hi is not None:
        probe = reward_text
        if re.search(r"時給|時間単価|円\s*/\s*(?:1)?(?:時間|h)", probe) or "時間単価制" in joined:
            kind = "時間単価"
        elif re.search(r"文字単価|1?文字(?:あたり)?\s*[\d.]+円|円\s*/\s*(?:1)?文字", probe):
            kind = "文字単価"
        elif re.search(r"月額|月給|円\s*/\s*月", probe):
            kind = "月額"
        elif re.search(r"(?:1件|1記事|1本)", probe):
            kind = "件数単価"
        else:
            kind = "固定"

    deadline_text = _find(page, ["応募期限", "募集期限", "締切", "締切日", "募集終了日", "提案期限"], 4) or ""
    # ココナラは「募集期限 / 本日終了 /（12月22日まで）」「締切日 …/ 掲載日 …」の並び
    inline = re.search(r"締切日\s*([^\n]+)", joined)
    deadline = parse_date(inline.group(1), today) if inline else None
    deadline = deadline or parse_date(deadline_text.split("掲載日")[0], today)
    posted = re.search(r"掲載日\s*:?\s*([^\n]+)", joined)
    posted_at = parse_date(posted.group(1), today) if posted else parse_date(_find(page, ["掲載日", "募集開始日", "開始日"]) or "", today)

    hours = re.search(r"(?:想定|作業|所要)[^\n]{0,8}時間[^\n\d]{0,6}(\d+(?:\.\d+)?)\s*(?:時間|h)", nfkc(body))
    openings = _find(page, ["募集人数"])
    remote = ("可" if re.search(r"フルリモート|完全在宅|在宅(?:可|OK|勤務可|で(?:の作業|作業|可能|完結))|リモート(?:ワーク)?(?:可|OK)|オンライン完結", joined)
              else "不可" if re.search(r"常駐|出社必須|リモート不可", joined) else None)
    cont = ("あり" if re.search(r"継続(?:依頼|的に|して|案件|のお願い|発注)|長期(?:的|で|の)|リピート", joined)
            else "なし" if re.search(r"単発(?:の|案件|で)", joined) else None)
    rating = _find(page, ["総合評価", "クライアント評価", "依頼主の評価", "評価"])
    rating = to_float(rating) if rating else None
    history = _find(page, ["募集実績", "発注件数", "発注実績", "依頼実績", "プロジェクト完了率"], 2)
    # ココナラは数字が先、見出しが後に並ぶ
    m = re.search(r"\n\s*(\d[\d,]*)\s*\n+\s*発注件数", "\n" + joined)
    if m:
        history = f"発注 {m.group(1)}件"
    closed = any(nfkc(x) in ("募集終了", "募集は終了しました") for x in page) or \
        bool(re.search(r"(?:この|本)(?:仕事|案件|依頼|募集)の?(?:募集)?は終了", joined))
    return {
        "service": svc.key, "external_id": svc.external_id(url), "url": url,
        "title": (title or _title(lines)).strip(), "body": body[:20000],
        "skills": _clean(_find(page, ["求めるスキル", "必要スキル", "必要なスキル", "応募要件"], 1)),
        "reward_min": lo, "reward_max": hi, "reward_type": kind,
        "stated_hours": float(hours.group(1)) if hours else None,
        "posted_at": posted_at, "deadline": deadline,
        "applicants": _count(page, ["応募人数", "応募者数", "応募した人", "提案数", "提案人数", "応募数"]),
        "openings": to_int(openings) if openings else None,
        "client_rating": rating if rating is not None and 0 < rating <= 5 else None,
        "client_history": _clean(history), "remote": remote, "continuous": cont, "closed": int(closed),
    }


def _count(lines, labels):
    text = _find(lines, labels, 2)
    m = re.match(r"\s*(\d[\d,]*)", nfkc(text or ""))
    return int(m.group(1).replace(",", "")) if m else None


def _clean(s):
    s = (s or "").strip()[:200]
    return s if s and s not in ("ー", "-", "—") else None


def parse_text(text, url=None, today=None):
    """貼り付け。===== だけの行で区切れば複数件をまとめて取り込める。"""
    parts = [p for p in SEPARATOR.split(text or "") if p.strip()]
    if not parts:
        raise ImportError_("案件の本文が空です。案件ページの文章を貼り付けてください。")
    if url and not safe_url(url):
        raise ImportError_("URLは http:// または https:// で始まる形で入力してください。")
    return [parse_page(p, url if len(parts) == 1 else None, today=today) for p in parts]


CSV_COLUMNS = {
    "サービス名": "service", "案件ID": "external_id", "案件名": "title", "案件URL": "url", "募集内容": "body",
    "必要スキル": "skills", "報酬下限": "reward_min", "報酬上限": "reward_max", "報酬形態": "reward_type",
    "想定作業時間": "stated_hours", "募集開始日": "posted_at", "募集期限": "deadline", "応募者数": "applicants",
    "募集人数": "openings", "発注者評価": "client_rating", "発注者実績": "client_history",
    "リモート": "remote", "継続": "continuous",
}
MONEYS, INTS, FLOATS, DATES = ("reward_min", "reward_max"), ("applicants", "openings"), ("stated_hours", "client_rating"), ("posted_at", "deadline")


def normalize(values, today=None):
    """CSV・編集フォームの文字列を案件dictの型にそろえる。空欄と「不明」は None。"""
    job = {}
    for k in CSV_COLUMNS.values():
        v = values.get(k)
        v = v.strip() if isinstance(v, str) else v
        if v in ("", "不明", None):
            job[k] = None
        elif k in MONEYS:
            lo, hi = parse_money(str(v))
            value = hi if lo is None else lo
            job[k] = to_float(v) if value is None else value
        elif k in INTS:
            job[k] = to_int(v)
        elif k in FLOATS:
            job[k] = to_float(v)
        elif k in DATES:
            job[k] = parse_date(str(v), today)
        else:
            job[k] = v
    job["url"] = canonical_url(job["url"])
    svc = services.from_url(job["url"]) or services.from_name(job["service"]) or services.OTHER
    job["service"] = svc.key
    job["external_id"] = svc.external_id(job["url"]) or job["external_id"]
    job["body"] = (job["body"] or "")[:20000]
    job["title"] = (job["title"] or "")[:200]
    job["closed"] = int(bool(values.get("closed")))
    if not job["title"]:
        raise ImportError_("案件名が空です。")
    return job


def decode(data):
    for enc in ("utf-8-sig", "cp932", "euc_jp"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ImportError_("文字コードを判別できませんでした。UTF-8で保存し直してください。")


def parse_file(name, data, today=None):
    """アップロードされたファイル -> (案件リスト, エラーリスト)。1行の失敗で全体を止めない。"""
    text, ext = decode(data), name.lower().rsplit(".", 1)[-1]
    if ext in ("html", "htm"):
        body, url, title = html_to_text(text)
        return [parse_page(body, url, title, today)], []
    if ext == "txt":
        return parse_text(text, today=today), []
    if ext != "csv":
        raise ImportError_("対応しているのは .html .txt .csv です。")
    reader = csv.DictReader(io.StringIO(text))
    if "案件名" not in (reader.fieldnames or []):
        raise ImportError_("CSVに「案件名」列がありません。ひな形CSVをご利用ください。")
    jobs, errors = [], []
    for i, row in enumerate(reader, 2):
        try:
            jobs.append(normalize({f: row.get(h) for h, f in CSV_COLUMNS.items()}, today))
        except (ValueError, OverflowError) as e:
            errors.append(f"{i}行目: {e}")
    return jobs, errors

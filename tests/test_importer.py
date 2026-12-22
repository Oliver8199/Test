import datetime as dt

import pytest

from app import importer as I

D = dt.date(2026, 12, 22)
CW = """ChatGPTを使った社内マニュアル作成のお仕事
仕事の概要
固定報酬制
10,000円 〜 30,000円
掲載日
2026年12月20日
応募期限
2027年1月5日
応募状況
応募した人 4 人
契約した人 0 人
募集人数 2 人
仕事の詳細
社内でChatGPTを使うための初心者向けマニュアルを作成してください。20ページ程度です。よろしくお願いします。
クライアント情報
総合評価 4.8
募集実績 12 件"""
# 2026-12-22にココナラの公開募集ページで確認した項目の並びを再現（文章は架空）
COCONALA = """仕事を探す
文字起こし・データ入力代行
データ整理ができる方を募集します
データ整理ができる方を募集します
文字起こし・データ入力代行
予算
5千円
〜 1万円
納品希望日
ご相談
募集期限
あと9日
締切日 2026年12月31日
/
掲載日 2026年12月21日
応募状況
応募人数
6
契約人数
0
募集内容
募集内容
【業務内容】
・指定の形式に沿ってデータを整理してください。件数は300件ほどです。
・終わったら件数を報告してください。
続きを読む
求めるスキル
ー
応募者一覧
応募者の名前A
募集者情報
依頼者B
3
発注件数
この募集内容に似ている仕事
別の案件
予算 90万円
募集終了"""


def test_crowdworks_page():
    j = I.parse_text(CW, "https://crowdworks.jp/public/jobs/999?ref=x", D)[0]
    assert (j["service"], j["external_id"], j["url"]) == ("crowdworks", "999", "https://crowdworks.jp/public/jobs/999")
    assert j["title"].startswith("ChatGPTを使った社内マニュアル")
    assert (j["reward_min"], j["reward_max"], j["reward_type"]) == (10000, 30000, "固定")
    assert (j["applicants"], j["openings"], j["client_rating"]) == (4, 2, 4.8)
    assert (j["posted_at"], j["deadline"], j["closed"]) == ("2026-12-20", "2027-01-05", 0)
    assert "クライアント情報" not in j["body"] and "20ページ" in j["body"]


def test_coconala_page_ignores_other_jobs_and_applicants():
    j = I.parse_text(COCONALA, "https://coconala.com/requests/123", D)[0]
    assert j["title"] == "データ整理ができる方を募集します"
    assert (j["reward_min"], j["reward_max"], j["applicants"]) == (5000, 10000, 6)
    assert (j["deadline"], j["posted_at"], j["closed"]) == ("2026-12-31", "2026-12-21", 0)
    assert j["skills"] is None and j["client_history"] == "発注 3件"
    assert "名前A" not in j["body"] and "300件" in j["body"]


def test_missing_items_stay_unknown():
    j = I.parse_text("資料作成をお願いします\n内容は相談して決めたいです。よろしくお願いいたします。どなたでもどうぞ。")[0]
    for k in ("reward_min", "reward_max", "deadline", "applicants", "openings", "client_rating", "remote", "url"):
        assert j[k] is None


@pytest.mark.parametrize("text,want", [("5千円 〜 1万円", (5000, 10000)), ("5千円未満", (None, 5000)), ("1文字 1.5円", (1.5, 1.5)),
                                       ("３０，０００円", (30000, 30000)), ("30万円以上", (300000, None)), ("ご相談", (None, None))])
def test_money(text, want):
    assert I.parse_money(text) == want


@pytest.mark.parametrize("text,want", [("1月5日まで", "2027-01-05"), ("残り3日", "2026-12-25"), ("本日終了", "2026-12-22"), ("2026/13/45", None), ("未定", None)])
def test_date(text, want):
    assert I.parse_date(text, D) == want


def test_bulk_paste_html_and_csv():
    two = I.parse_text(f"https://crowdworks.jp/public/jobs/1\n{CW}\n=====\nhttps://crowdworks.jp/public/jobs/2\n{CW}", today=D)
    assert [j["external_id"] for j in two] == ["1", "2"]
    html = f"<html><head><link rel=canonical href='https://www.lancers.jp/work/detail/55'><script>bad()</script></head><body><h1>図解の作成</h1><p>予算</p><p>1万円</p>{'図解を作ってください。' * 5}</body></html>"
    j = I.parse_file("a.html", html.encode(), D)[0][0]
    assert (j["service"], j["external_id"], j["title"], j["reward_max"]) == ("lancers", "55", "図解の作成", 10000) and "bad()" not in j["body"]
    data = "案件名,サービス名,報酬上限,応募者数\n正常な行,副業クラウド,\"30,000\",不明\n,ココナラ,1,1\n".encode("cp932")
    jobs, errors = I.parse_file("a.csv", data, D)
    assert jobs[0]["service"] == "fukugyo_cloud" and jobs[0]["reward_max"] == 30000 and jobs[0]["applicants"] is None
    assert len(errors) == 1 and "3行目" in errors[0]


def test_dangerous_url_is_dropped():
    assert I.canonical_url("javascript:alert(1)") is None
    with pytest.raises(I.ImportError_):
        I.parse_text("本文", "javascript:alert(1)")

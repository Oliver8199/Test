"""保存・画面・Excel・安全性。"""
import re
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app import create_app, db, repo

from .conftest import make

ROOT = Path(__file__).resolve().parent.parent


def test_same_job_is_updated_not_duplicated(con):
    a, how = repo.add_job(con, make())
    assert how == "new"
    repo.set_status(con, a, "応募候補")
    b, how = repo.add_job(con, make(applicants=9, client_rating=None))
    row = repo.get(con, a)
    assert (a, how, row["applicants"], row["client_rating"], row["status"]) == (b, "updated", 9, 4.8, "応募候補")


def test_reposted_job_blocks_double_application(con):
    a, _ = repo.add_job(con, make())
    b, how = repo.add_job(con, make(service="lancers", external_id="7", url="https://www.lancers.jp/work/detail/7"))
    assert how == "similar" and a != b
    repo.set_status(con, a, "応募済み")
    with pytest.raises(repo.RuleError):
        repo.set_status(con, b, "応募済み")
    repo.set_status(con, b, "応募済み", force=True)
    assert repo.get(con, b)["status"] == "応募済み"


def test_home_recommends_only_one_of_similar_jobs(client, con):
    repo.add_job(con, make())
    repo.add_job(con, make(service="lancers", external_id="7", url="https://www.lancers.jp/work/detail/7"))
    page = client.get("/").get_data(as_text=True)
    assert "この1件から" in page
    repo.set_status(con, 1, "応募済み")
    assert "応募できる推奨案件がありません" in client.get("/").get_data(as_text=True)


def test_data_survives_restart(client, path, tmp_path):
    client.post("/jobs/new", data={k: v for k, v in make().items() if v is not None and k != "closed"})
    client.post("/jobs/1/draft?engine=template")
    client.post("/jobs/1/draft/save", data={"body": "私が直した応募文"})
    client.post("/jobs/1/status", data={"status": "応募済み"})
    client.post("/jobs/1/status", data={"status": "返信あり"})
    again = create_app(path, tmp_path / "exports").test_client()
    page = again.get("/jobs/1").get_data(as_text=True)
    assert "私が直した応募文" in page and "応募済み → 返信あり" in page
    con = db.connect(path)
    assert repo.get(con, 1)["applied_text"] == "私が直した応募文"
    assert con.execute("SELECT count(*) FROM draft_history").fetchone()[0] == 1
    assert list((path.parent / "backups").glob("*.db"))


def test_reply_then_rejection_still_counts_as_reply(con):
    a, _ = repo.add_job(con, make())
    for s in ("応募済み", "返信あり", "不採用"):
        repo.set_status(con, a, s)
    st = repo.stats(repo.list_jobs(con, 0), db.get_settings(con))
    assert (st["applied"], st["replied"], st["won"]) == (1, 1, 0)


def test_samples_are_separate_from_real_data(client, con):
    client.post("/samples/load")
    assert "サンプルデータです" in client.get("/").get_data(as_text=True)
    n = con.execute("SELECT count(*) FROM jobs WHERE is_sample=1").fetchone()[0]
    repo.add_job(con, make())
    assert len(repo.list_jobs(con, 0)) == 1 and n >= 10
    assert "【サンプル】" not in client.get("/jobs?show=all").get_data(as_text=True)
    client.post("/samples/clear")
    assert con.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1


def test_all_pages_open(client):
    client.post("/samples/load")
    for u in ("/", "/find", "/import", "/jobs", "/jobs?show=recommended&sort=deadline", "/jobs/1", "/jobs/1/edit", "/profile", "/settings", "/import/template.csv", "/jobs/1/prompt"):
        assert client.get(u).status_code == 200, u


def test_bad_input_does_not_stop_app(client):
    assert client.post("/import", data={"text": "  "}).status_code == 400
    import io
    r = client.post("/import", data={"files": [(io.BytesIO(b"\xff\xfe\x00\x81"), "x.html"), (io.BytesIO("案件名\n良い案件\n".encode()), "ok.csv"), (io.BytesIO(b"a"), "x.exe")]})
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and "良い案件" in page and "x.exe" in page
    assert client.get("/jobs/999").status_code == 404 and client.get("/").status_code == 200


def test_settings_validation(client, con):
    s = db.get_settings(con)
    data = {"keywords": "A\nB", "goal_count": 30, "draft_engine": "template", **{f"r_{k}": v for k, v in s["ranks"].items()}, **{f"w_{k}": v for k, v in s["weights"].items()}}
    assert client.post("/settings", data={**data, "w_fit": 99}).status_code == 400
    assert db.get_settings(con)["goal_count"] == 40
    client.post("/settings", data=data)
    assert db.get_settings(con)["goal_count"] == 30 and db.get_settings(con)["keywords"] == ["A", "B"]


def test_excel(client, con, tmp_path):
    repo.add_job(con, make(body="=HYPERLINK(\"http://evil\",\"x\")\n" + make()["body"]))
    client.post("/jobs/1/draft?engine=template")
    client.post("/jobs/1/status", data={"status": "応募済み"})
    assert client.post("/export").status_code == client.post("/export").status_code == 200
    files = list((tmp_path / "exports").glob("*.xlsx"))
    assert len(files) == 2  # 前回の出力を上書きしない
    wb = load_workbook(files[0])
    assert wb.sheetnames == ["営業ダッシュボード", "案件リサーチ一覧", "優先応募案件一覧", "応募文下書き", "応募履歴", "競合リサーチ一覧", "需要・価格相場分析",
                             "新規出品候補", "出品ページ下書き", "既存出品改善案", "営業活動の振り返り", "プロフィール・設定"]
    ws = wb["案件リサーチ一覧"]
    assert ws.auto_filter.ref and ws.freeze_panes and ws.data_validations.dataValidation
    assert ws["B2"].hyperlink.target == "https://crowdworks.jp/public/jobs/100" and ws["B2"].font.name == "Meiryo UI"
    assert ws["C2"].fill.fgColor.rgb.endswith(("F9D67A", "BFE3C6"))
    assert all(c.data_type != "f" for s in wb for row in s.iter_rows() for c in row)  # 案件文を数式として実行しない
    assert wb["応募履歴"]["C2"].value == "応募済み"


def test_page_text_is_escaped(client, con):
    repo.add_job(con, make(title="<script>alert(1)</script>の作成"))
    r = client.get("/jobs/1")
    assert "<script>alert(1)" not in r.get_data(as_text=True) and "default-src 'self'" in r.headers["Content-Security-Policy"]


def test_other_sites_cannot_operate_app(client):
    assert client.post("/samples/load", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/samples/load", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 403


def test_app_has_no_way_to_send_anything_out():
    """通信ライブラリを使わず、画面にも外部サイトへのフォームがないこと。外部とつながるのは ai.py のClaude Code呼び出しだけ。"""
    for f in (ROOT / "app").rglob("*.py"):
        src = f.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(?:import|from)\s+(?:requests|httpx|aiohttp|socket|smtplib|http\.client|urllib\.request|selenium|playwright)", src, re.M), f
        if f.name != "ai.py":
            assert "subprocess" not in src, f
    for f in (ROOT / "app").rglob("*.html"):
        assert not re.search(r"<form[^>]+action=\"https?:", f.read_text(encoding="utf-8")), f
    assert not re.search(r"https?://", (ROOT / "app/static/app.js").read_text(encoding="utf-8"))

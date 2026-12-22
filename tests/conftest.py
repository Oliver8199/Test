import datetime as dt

import pytest

from app import create_app, db

TODAY = dt.date.today()
BODY = """初心者向けのマニュアルをPowerPointで作成してください。社内でChatGPTを使うための手引きです。
分量は10ページ程度、納品形式はPowerPointです。構成案の確認後に本文をお願いします。
応募の際は以下をご記入ください。
・自己紹介
・稼働可能な時間
・好きな色"""


@pytest.fixture
def path(tmp_path):
    return tmp_path / "t.db"


@pytest.fixture
def app(path, tmp_path):
    return create_app(path, tmp_path / "exports")


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def con(app, path):
    c = db.connect(path)
    yield c
    c.close()


def make(**kw):
    job = {"service": "crowdworks", "external_id": "100", "url": "https://crowdworks.jp/public/jobs/100", "title": "ChatGPT活用マニュアルの作成",
           "body": BODY, "skills": None, "reward_min": 20000, "reward_max": 30000, "reward_type": "固定", "stated_hours": None, "user_hours": None,
           "posted_at": None, "deadline": (TODAY + dt.timedelta(days=7)).isoformat(), "applicants": 3, "openings": 1, "client_rating": 4.8,
           "client_history": "12件", "remote": "可", "continuous": "あり", "closed": 0}
    return {**job, **kw}

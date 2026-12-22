import json
import logging
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, g, jsonify, render_template, request

from . import db

ROOT = Path(__file__).resolve().parent.parent


def create_app(db_path=None, export_dir=None):
    app = Flask(__name__)
    app.config.update(DB=str(db_path or ROOT / "data" / "app.db"), EXPORTS=str(export_dir or ROOT / "exports"),
                      MAX_CONTENT_LENGTH=20 * 1024 * 1024, MAX_FORM_MEMORY_SIZE=5 * 1024 * 1024)
    app.secret_key = secrets.token_bytes(32)  # 画面の一時メッセージにのみ使う。起動ごとに変わってよい
    app.json.ensure_ascii = False
    db.backup(app.config["DB"])
    db.connect(app.config["DB"]).close()

    @app.before_request
    def only_this_computer():
        """別のWebサイトから、このアプリを操作・閲覧されることを防ぐ。"""
        host = (urlsplit("//" + request.host).hostname or "").lower()
        if host not in ("127.0.0.1", "localhost"):
            return "このパソコンからのみ利用できます。", 403
        if request.method != "GET":
            origin = request.headers.get("Origin")
            if (origin and origin != request.host_url.rstrip("/")) or request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                return "他のサイトからの操作は受け付けません。", 403

    @app.after_request
    def headers(resp):
        # 画面から外部へデータが送られないようにする（読み込み・送信先を自分自身に限定）
        resp.headers["Content-Security-Policy"] = "default-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        return resp

    @app.teardown_appcontext
    def close(_):
        con = g.pop("con", None)
        if con:
            con.close()

    def fail(message, code):
        if request.accept_mimetypes.best == "application/json":
            return jsonify(error=message), code
        return render_template("error.html", message=message), code

    @app.errorhandler(404)
    def missing(_):
        return fail("ページまたは案件が見つかりません。", 404)

    @app.errorhandler(413)
    def big(_):
        return fail("ファイルまたは文章が大きすぎます（20MBまで）。", 413)

    @app.errorhandler(sqlite3.Error)
    def database(e):
        logging.exception(e)
        return fail("データベースの読み書きに失敗しました。アプリを二重に起動していないか確認してください。", 500)

    @app.errorhandler(500)
    def broken(_):
        return fail("予期しないエラーが発生しました。入力内容は保存されていない可能性があります。黒い画面に出ている内容を控えてください。", 500)

    from .views import bp
    app.register_blueprint(bp)
    app.jinja_env.filters["loads"] = json.loads
    return app

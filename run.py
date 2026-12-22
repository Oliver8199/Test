"""起動: python run.py"""
import os
import threading
import webbrowser

from app import create_app

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5050"))
    app = create_app()
    url = f"http://127.0.0.1:{port}/"
    print(f"\n  営業支援アプリを起動しました: {url}\n  終了するには、この画面で Ctrl + C を押してください。\n")
    if os.environ.get("NO_BROWSER") != "1":
        threading.Timer(1.0, webbrowser.open, [url]).start()
    app.run("127.0.0.1", port, threaded=True)

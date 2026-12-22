from .base import Service


def fee(amount):
    """利用規約 第9条: 10万円以下20%、10万円超20万円以下10%、20万円超5%（各税別 → 税込換算）。"""
    a = min(amount, 100_000) * 0.20
    b = max(0, min(amount, 200_000) - 100_000) * 0.10
    c = max(0, amount - 200_000) * 0.05
    return (a + b + c) * 1.1


SERVICE = Service(
    key="crowdworks", name="クラウドワークス", kind="募集案件への応募型",
    hosts=("crowdworks.jp",), home="https://crowdworks.jp/public/jobs",
    search="https://crowdworks.jp/public/jobs/search?search%5Bkeywords%5D={q}",
    id_pattern=r"/public/jobs/(\d+)", fee=fee,
    fee_note="10万円以下の部分22%／10〜20万円11%／20万円超5.5%（税込）",
    policy="自動取得しない（公開APIを確認できず、robots.txtがClaude系クローラーを拒否）",
    body_start=("仕事の詳細", "お仕事の詳細"),
    body_end=("クライアント情報", "応募状況", "気になる！リスト", "この仕事に似た仕事"),
)

from .base import Service, flat_fee

SERVICE = Service(
    key="lancers", name="ランサーズ", kind="募集案件への応募型＋出品型",
    hosts=("lancers.jp",), home="https://www.lancers.jp/work/search",
    search="https://www.lancers.jp/work/search?open=1&keyword={q}",
    id_pattern=r"/work/detail/(\d+)", fee=flat_fee(0.165), fee_note="16.5%（税込）",
    policy="自動取得しない（機械アクセスに人間確認が表示される。回避は禁止事項）",
    body_start=("依頼概要", "依頼の詳細", "依頼内容"),
    body_end=("依頼主の情報", "提案一覧", "クライアント情報", "この仕事に似た仕事"),
)

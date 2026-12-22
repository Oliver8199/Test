from .base import Service, flat_fee

SERVICE = Service(
    key="coconala", name="ココナラ", kind="出品型＋公開募集への応募型",
    hosts=("coconala.com",), home="https://coconala.com/requests",
    search="https://coconala.com/requests?keyword={q}",
    id_pattern=r"/requests/(\d+)", fee=flat_fee(0.22), fee_note="22%（税込）",
    policy="自動取得しない（加盟店規約が、提供画面以外の手法でのアクセスを禁止）",
    body_start=("募集内容",),
    body_end=("続きを読む", "添付ファイル", "求めるスキル", "応募者一覧", "この募集内容に似ている仕事", "募集者情報"),
)

from .base import Service, flat_fee

SERVICE = Service(
    key="fukugyo_cloud", name="複業クラウド", kind="業務委託・副業マッチング型",
    hosts=("aw-anotherworks.com",), home="https://talent.aw-anotherworks.com/projects/",
    aliases=("副業クラウド",), id_pattern=r"/projects?/([\w-]+)", fee=flat_fee(0),
    fee_note="登録タレントは無料",
    policy="自動取得しない（利用規約4.2条(13)が、プログラム等の自動化された手段での取得を明示的に禁止）",
    body_start=("業務内容", "募集概要", "仕事内容"),
    body_end=("会社概要", "企業情報", "類似の募集"),
)

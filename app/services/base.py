import re
from dataclasses import dataclass
from urllib.parse import quote, urlsplit


def flat_fee(rate):
    return lambda amount: amount * rate


@dataclass(frozen=True)
class Service:
    key: str
    name: str
    kind: str                      # 応募型 / 出品型 / マッチング型
    hosts: tuple
    home: str                      # 案件を探す入口のページ
    policy: str                    # 自動取得についての結論（画面表示用）
    search: str = ""               # {q} に検索語が入る。空なら検索リンクなし
    id_pattern: str = ""           # URLパスから案件IDを取り出す正規表現
    aliases: tuple = ()
    fee: object = flat_fee(0)      # 報酬額 -> 手数料額
    fee_note: str = ""
    body_start: tuple = ()         # 本文の開始見出し（サービス固有）
    body_end: tuple = ()

    def matches(self, url):
        host = (urlsplit(url or "").hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in self.hosts)

    def external_id(self, url):
        m = re.search(self.id_pattern, urlsplit(url or "").path) if self.id_pattern else None
        return m.group(1) if m else None

    def search_url(self, keyword):
        return self.search.replace("{q}", quote(keyword)) if self.search else ""

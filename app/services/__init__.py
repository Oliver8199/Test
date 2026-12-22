"""対象サービスの登録簿。サービスを追加するときはモジュールを1つ作り、ここに並べる。"""
from . import coconala, crowdworks, fukugyo_cloud, lancers
from .base import Service

ALL = [crowdworks.SERVICE, coconala.SERVICE, fukugyo_cloud.SERVICE, lancers.SERVICE]
BY_KEY = {s.key: s for s in ALL}
OTHER = Service(key="other", name="その他", kind="", hosts=(), home="", policy="手動入力のみ")


def get(key):
    return BY_KEY.get(key, OTHER)


def from_url(url):
    return next((s for s in ALL if s.matches(url)), None)


def from_name(name):
    name = (name or "").strip()
    return next((s for s in ALL if name in (s.key, s.name) or name in s.aliases), None)

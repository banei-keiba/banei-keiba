"""間隔を守る HTTP クライアント。"""

import sys
import time

import requests

from banei.config import REQUEST_INTERVAL, USER_AGENT


class Fetcher:
    """前の応答から interval 秒以上空けて取得する。サーバー側の一時的な失敗だけ再試行する。"""

    def __init__(self, interval: float = REQUEST_INTERVAL, user_agent: str = USER_AGENT):
        self.interval = interval
        self.session = requests.Session()
        self.session.headers["User-Agent"] = user_agent
        self._last: float | None = None

    def get(self, url: str, params: dict | None = None) -> bytes:
        for attempt in range(3):
            if self._last is not None:
                time.sleep(max(0.0, self._last + self.interval - time.monotonic()))
            try:
                resp = self.session.get(url, params=params, timeout=60)
                resp.raise_for_status()
                return resp.content
            except requests.RequestException as e:
                # 4xx は拒否か指定の誤り。繰り返しても変わらず、相手の負担になるだけなので止める
                refused = e.response is not None and e.response.status_code < 500
                if refused or attempt == 2:
                    raise
                print(f"  リトライ {attempt + 1}/2: {e}", file=sys.stderr)
            finally:
                self._last = time.monotonic()
        raise AssertionError("unreachable")

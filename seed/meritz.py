"""메리츠 OpenAPI 연결 (seed-tab에서 검증된 코드를 가져옴). 공식 명세: github.com/meritz-securities/open-api-mcp catalog.json

- 성공 판정은 HTTP 상태가 아니라 API별 rsp_cd 로 한다(오류는 종류와 무관하게 HTTP 500).
- EGW00200(초당 호출 한도)은 잠시 뒤 재시도, EGW00121/EGW00123(토큰 무효·만료)은 한 번만 재발급.
- 토큰은 파일에 캐시해 재시작마다 새로 받지 않는다.
- 비밀값·토큰·전체 응답은 로그에 남기지 않는다.
"""
import json
import threading
import time
import http.client
import urllib.error
import urllib.parse
import urllib.request

HOST = "https://openapi.imeritz.com:9443"
RATE_LIMIT_CODES = {"EGW00200"}
TOKEN_CODES = {"EGW00121", "EGW00123"}


class MeritzError(Exception):
    def __init__(self, code, msg, path=""):
        super().__init__(f"{path} {code} {msg}".strip())
        self.code, self.msg, self.path = code, msg, path


class TransportError(Exception):
    pass


def urllib_http(method, url, headers, body, timeout=20):
    """(status, dict) 를 돌려준다. 500 응답도 본문을 읽는다."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:  # IncompleteRead 등 12-01
        raise TransportError(type(e).__name__) from None
    try:
        return status, json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        return status, {"rsp_cd": "NOJSON", "rsp_msg": f"HTTP {status} 비JSON 응답"}


class Meritz:
    def __init__(self, appkey, appsecret, mac, *, token_store=None, http=urllib_http,
                 min_interval=0.3, sleep=time.sleep, clock=time.time, host=HOST):
        if len(mac) != 12:
            raise ValueError("MAC 주소는 12자리")
        self.appkey, self.appsecret, self.mac = appkey, appsecret, mac
        self.token_store = token_store  # (load(), save(dict)) 또는 None
        self.http, self.min_interval, self.sleep, self.clock, self.host = http, min_interval, sleep, clock, host
        self._token = None
        self._last_call = 0.0
        self.by_path = {}        # API 경로별 호출 수(기록용)
        self._lock = threading.Lock()
        self.rate_limited = 0
        self.calls = 0
        self._tlock = threading.Lock()
        self.issues = 0          # 이 실행에서 토큰을 새로 받은 횟수(다른 곳에서 같은 키로 토큰을 받으면 늘 수 있음)

    # ---- 토큰 ----
    def _issue_token(self):
        body = urllib.parse.urlencode({
            "grant_type": "client_credentials", "client_id": self.appkey,
            "client_secret": self.appsecret, "scope": "login"}).encode()
        self._pace("/oauth2/token")
        status, data = self.http("POST", self.host + "/oauth2/token",
                                 {"content-type": "application/x-www-form-urlencoded"}, body)
        tok, exp = data.get("access_token"), data.get("expires_in")
        if not tok:
            raise MeritzError(data.get("rsp_cd") or data.get("error") or f"HTTP{status}",
                              str(data.get("rsp_msg") or data.get("error_description") or "토큰 발급 실패")[:80],
                              "/oauth2/token")
        now = self.clock()
        self.issues += 1
        self._token = {"access_token": tok, "issued_at": now, "expires_at": now + int(exp or 3600)}
        if self.token_store:
            self.token_store[1](self._token)
        return self._token

    def token(self, force=False):
        if not force:
            if self._token is None and self.token_store:
                cached = self.token_store[0]()
                if cached and cached.get("access_token"):
                    self._token = cached
            t = self._token or {}
            margin = min(300, (t.get("expires_at", 0) - t.get("issued_at", 0)) / 2)
            if t and t.get("expires_at", 0) - self.clock() > margin:
                return self._token["access_token"]
        return self._issue_token()["access_token"]

    # ---- 호출 ----
    def _pace(self, path=""):
        # 여러 스레드가 같이 불러도 전체 호출 간격을 지킨다.
        # 실측(2026-11-29): 설명서는 'API마다 초당 10건'이지만 실제로는 앱키 전체로 초당 약 10건에서 막힌다.
        with self._lock:
            now = self.clock()
            slot = max(now, self._last_call + self.min_interval)
            self._last_call = slot
            self.by_path[path] = self.by_path.get(path, 0) + 1
        if slot > now:
            self.sleep(slot - now)

    def request(self, method, path, params=None, body=None, *, ok=("0000",), retries=3):
        refreshed = 0
        mine = False  # 이 호출이 직접 토큰을 새로 받았는지
        attempt = 0
        while True:
            attempt += 1
            headers = {"content-type": "application/json; charset=utf-8",
                       "authorization": "Bearer " + (used := self.token()), "mac_address": self.mac}
            url = self.host + path
            if params:
                url += "?" + urllib.parse.urlencode(params)
            data_bytes = json.dumps(body).encode() if body is not None else None
            self._pace(path)
            with self._lock:
                self.calls += 1
            try:
                status, data = self.http(method, url, headers, data_bytes)
            except TransportError:
                if attempt <= retries:
                    self.sleep(2 * attempt)
                    continue
                raise
            code = str(data.get("rsp_cd", ""))
            if code in ok and status in (200, 201):
                return data
            if code in RATE_LIMIT_CODES and attempt <= retries:
                with self._lock:  # 전체 속도를 잠깐 늦춘다(스레드 하나만 쉬지 않게)
                    self._last_call = max(self._last_call, self.clock()) + 0.3 * attempt
                    self.rate_limited += 1
                continue
            if code in TOKEN_CODES and refreshed < 3:
                refreshed += 1
                with self._tlock:  # 여러 스레드가 동시에 만료를 만나도 토큰은 한 번만 새로 받는다(12-07 AMZN 사고)
                    if (self._token or {}).get("access_token") in (None, used):
                        if mine:
                            raise MeritzError(code, str(data.get("rsp_msg", ""))[:80], path)
                        self.token(force=True)
                        mine = True
                continue
            raise MeritzError(code or f"HTTP{status}", str(data.get("rsp_msg", ""))[:80], path)

    def get_pages(self, path, params, *, ok=("0000",), max_pages=50, stop=None):
        """연속조회(tr_cont) 를 따라가며 data 행을 모두 돌려준다.
        stop(page_rows) 가 참이면 다음 페이지를 받지 않는다(예: 요청 기간보다 과거로 넘어감)."""
        rows, p, n = [], dict(params), 0
        while True:
            n += 1
            data = self.request("GET", path, p, ok=ok)
            page = data.get("data") or []
            rows.extend(page)
            if str(data.get("tr_cont", "0")) != "1" or n >= max_pages or (stop and stop(page)):
                return rows
            p = dict(params, tr_cont="1", tr_cont_key=data.get("tr_cont_key", ""))

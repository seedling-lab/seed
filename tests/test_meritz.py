import json
import unittest

from seed.meritz import Meritz, MeritzError, TransportError


class FakeHttp:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


TOKEN = (200, {"access_token": "T1", "expires_in": 86400})


def client(script, store=None):
    clock = [1000.0]
    http = FakeHttp(script)
    c = Meritz("k", "s", "ABCDEF123456", http=http, sleep=lambda s: clock.__setitem__(0, clock[0] + s),
               clock=lambda: clock[0], token_store=store)
    return c, http


class MeritzTest(unittest.TestCase):
    def test_success_and_headers(self):
        c, h = client([TOKEN, (200, {"rsp_cd": "0000", "data": [1]})])
        self.assertEqual(c.request("GET", "/x", {"a": 1})["data"], [1])
        hdr = h.calls[1][2]
        self.assertEqual(hdr["mac_address"], "ABCDEF123456")
        self.assertEqual(hdr["authorization"], "Bearer T1")
        self.assertIn("?a=1", h.calls[1][1])

    def test_success_code_must_match(self):
        c, _ = client([TOKEN, (200, {"rsp_cd": "0000"})])
        with self.assertRaises(MeritzError):
            c.request("GET", "/x", ok=("5766",))

    def test_http500_error_raises_with_code(self):
        c, _ = client([TOKEN, (500, {"rsp_cd": "IGW50002", "rsp_msg": "bad"})])
        with self.assertRaises(MeritzError) as cm:
            c.request("GET", "/x")
        self.assertEqual(cm.exception.code, "IGW50002")

    def test_rate_limit_retry(self):
        c, h = client([TOKEN, (500, {"rsp_cd": "EGW00200"}), (200, {"rsp_cd": "0000"})])
        c.request("GET", "/x")
        self.assertEqual(len(h.calls), 3)

    def test_token_refresh_once(self):
        c, h = client([TOKEN, (500, {"rsp_cd": "EGW00123"}), (200, {"access_token": "T2", "expires_in": 100}),
                       (200, {"rsp_cd": "0000"})])
        c.request("GET", "/x")
        self.assertEqual(h.calls[3][2]["authorization"], "Bearer T2")

    def test_token_refresh_not_twice(self):
        c, _ = client([TOKEN, (500, {"rsp_cd": "EGW00123"}), (200, {"access_token": "T2", "expires_in": 999}),
                       (500, {"rsp_cd": "EGW00123"})])
        with self.assertRaises(MeritzError):
            c.request("GET", "/x")

    def test_token_cache_reused(self):
        saved = {}
        store = (lambda: saved.get("t"), lambda t: saved.__setitem__("t", t))
        c, h = client([TOKEN, (200, {"rsp_cd": "0000"})], store)
        c.request("GET", "/x")
        c2, h2 = client([(200, {"rsp_cd": "0000"})], store)
        c2.request("GET", "/y")
        self.assertEqual(len(h2.calls), 1)  # 새 토큰 발급 없음

    def test_transport_retry_then_raise(self):
        c, _ = client([TOKEN] + [TransportError("x")] * 4)
        with self.assertRaises(TransportError):
            c.request("GET", "/x")

    def test_pages(self):
        c, h = client([TOKEN, (200, {"rsp_cd": "0000", "data": [1], "tr_cont": "1", "tr_cont_key": "K "}),
                       (200, {"rsp_cd": "0000", "data": [2], "tr_cont": "0"})])
        self.assertEqual(c.get_pages("/x", {"a": "b"}), [1, 2])
        self.assertIn("tr_cont_key=K+", h.calls[2][1])

    def test_secrets_not_in_urls(self):
        c, h = client([TOKEN, (200, {"rsp_cd": "0000"})])
        c.request("GET", "/x")
        self.assertNotIn("s", h.calls[1][1].split("?")[-1].split("=")[0:1] if "?" in h.calls[1][1] else [])
        self.assertNotIn(b"client_secret", (h.calls[1][3] or b""))


if __name__ == "__main__":
    unittest.main()


def test_token_expiry_refreshes_once_for_threads():
    import threading
    from seed.meritz import Meritz

    state = {"valid": "A", "n": 0}

    def http(method, url, headers, body):
        if "/oauth2/token" in url:
            state["n"] += 1
            state["valid"] = f"T{state['n']}"
            return 200, {"access_token": state["valid"], "expires_in": 86400}
        if headers["authorization"] == "Bearer " + state["valid"]:
            return 200, {"rsp_cd": "0000", "data": []}
        return 200, {"rsp_cd": "EGW00123", "rsp_msg": "expired"}

    c = Meritz("k", "s", "123456789012", http=http, min_interval=0, sleep=lambda s: None)
    c.token()
    state["valid"] = "ZZ"  # 서버가 토큰을 무효로 만듦
    out = []

    def go():
        out.append(c.request("GET", "/x", {}))

    ts = [threading.Thread(target=go) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(out) == 5 and state["n"] == 2  # 처음 1번 + 만료 뒤 1번

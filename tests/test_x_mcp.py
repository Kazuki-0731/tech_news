import json
import tempfile
import time
import unittest
from pathlib import Path

from x_mcp import XPoster, _content_json, _expired, _find_key, _post_id, _read_payload


class _Response:
    def __init__(self, status, body, headers=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.status_code = status
        self.content = raw
        self.headers = {"Content-Type": "application/json"}
        self.headers.update(headers or {})

    def close(self):
        return None

    def json(self):
        return json.loads(self.content.decode() or "{}")


class _Session:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def post(self, url, json=None, data=None, headers=None, auth=None, timeout=None, stream=None):
        self.calls.append({"url": url, "json": json, "data": data, "headers": headers})
        if str(url).endswith("/likes"):
            return _Response(200, {"data": {"liked": True}})
        method = (json or {}).get("method")
        if url.endswith("/oauth2/token"):
            method = "refresh"
        status, body, extra = self.routes[method]
        return _Response(status, body, extra)


def _credentials(received_at, access="access-old", refresh="refresh-old"):
    return {
        "xapi:https://api.x.com/mcp": {
            "client_id": "client",
            "token_response": {
                "access_token": access,
                "refresh_token": refresh,
                "expires_in": 7200,
                "token_type": "bearer",
            },
            "token_received_at": received_at,
        }
    }


class XMcpTests(unittest.TestCase):
    def test_post_uses_saved_token_and_returns_id(self):
        routes = {
            "initialize": (200, {"result": {"protocolVersion": "2025-06-18"}}, {"Mcp-Session-Id": "s1"}),
            "notifications/initialized": (202, None, {}),
            "tools/call": (
                200,
                {"result": {"content": [{"type": "text", "text": json.dumps({"data": {"id": "2129878433006035116"}})}]}},
                {},
            ),
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mcp_credentials.json"
            path.write_text(json.dumps(_credentials(int(time.time()))))
            poster = XPoster(credentials_path=path, client_secret="secret", session=_Session(routes))
            self.assertEqual(poster.post("hello"), "2129878433006035116")
            call = next(
                item for item in poster._session.calls
                if (item.get("json") or {}).get("method") == "tools/call"
                and item["json"]["params"]["name"] == "create_posts"
            )
            self.assertEqual(call["json"]["params"]["arguments"]["text"], "hello")
            self.assertEqual(call["headers"]["Authorization"], "Bearer access-old")
            self.assertEqual(call["headers"]["Mcp-Session-Id"], "s1")
            like = next(item for item in poster._session.calls if str(item["url"]).endswith("/likes"))
            self.assertEqual(like["json"], {"tweet_id": "2129878433006035116"})

    def test_expired_token_is_refreshed_before_post(self):
        routes = {
            "refresh": (
                200,
                {"access_token": "access-new", "refresh_token": "refresh-new", "expires_in": 7200, "token_type": "bearer"},
                {},
            ),
            "initialize": (200, {"result": {}}, {}),
            "notifications/initialized": (202, None, {}),
            "tools/call": (
                200,
                {"result": {"content": [{"type": "text", "text": json.dumps({"data": {"id": "2129878433006035117"}})}]}},
                {},
            ),
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mcp_credentials.json"
            path.write_text(json.dumps(_credentials(int(time.time()) - 8000)))
            session = _Session(routes)
            poster = XPoster(credentials_path=path, client_secret="secret", session=session)
            self.assertEqual(poster.post("hello"), "2129878433006035117")
            self.assertEqual(session.calls[0]["url"], "https://api.x.com/2/oauth2/token")
            self.assertEqual(session.calls[-1]["headers"]["Authorization"], "Bearer access-new")
            saved = json.loads(path.read_text())
            stored = saved["xapi:https://api.x.com/mcp"]["token_response"]
            self.assertEqual(stored["access_token"], "access-new")
            self.assertEqual(stored["refresh_token"], "refresh-new")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_unauthorized_refreshes_once(self):
        calls = {"tools": 0}

        class Once:
            def post(self, url, json=None, data=None, headers=None, auth=None, timeout=None, stream=None):
                method = (json or {}).get("method")
                if url.endswith("/oauth2/token"):
                    return _Response(200, {"access_token": "access-new", "refresh_token": "refresh-new", "expires_in": 7200})
                if method == "tools/call":
                    calls["tools"] += 1
                    if calls["tools"] == 1:
                        return _Response(401, {"error": "unauthorized"})
                    body = {"result": {"content": [{"type": "text", "text": '{"data":{"id":"2129878433006035118"}}'}]}}
                    return _Response(200, body)
                if method == "notifications/initialized":
                    return _Response(202, None)
                return _Response(200, {"result": {}})

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mcp_credentials.json"
            path.write_text(json.dumps(_credentials(int(time.time()))))
            poster = XPoster(credentials_path=path, client_secret="secret", session=Once())
            self.assertEqual(poster.post("hello"), "2129878433006035118")

    def test_newline_in_post_body_still_returns_the_id(self):
        # content[0].text の引用符は 54 桁目。本文の空行で SSE が割れても ID は手前にある。
        prefix = '{"jsonrpc":"2.0","id":1,"result":{"content":[{"text":"'
        self.assertEqual(len(prefix), 54)
        body = (
            "event: message\n"
            "data: "
            + prefix
            + '{\\"data\\":{\\"id\\":\\"2130053371377909951\\",\\"text\\":\\"2026年12月のAndroid'
            + "\n"
            + "\n"
            + "summary\"}]}}\n"
            + "\n"
        )

        class Response:
            headers = {"Content-Type": "text/event-stream"}
            content = body.encode()

            def iter_lines(self, decode_unicode=False):
                for line in body.split("\n"):
                    yield line

            def close(self):
                return None

        self.assertEqual(_post_id(_read_payload(Response())), "2130053371377909951")

    def test_missing_credentials_are_unavailable(self):
        poster = XPoster(credentials_path="/tmp/does-not-exist-tech-news-mcp.json", client_secret="secret")
        self.assertFalse(poster.available())

    def test_expiry_clock(self):
        fresh = {"token_response": {"expires_in": 7200}, "token_received_at": int(time.time())}
        stale = {"token_response": {"expires_in": 7200}, "token_received_at": int(time.time()) - 8000}
        self.assertFalse(_expired(fresh))
        self.assertTrue(_expired(stale))
        self.assertEqual(_post_id({"content": [{"text": json.dumps({"data": {"id": "1"}})}]}), None)
        wrapped = {"content": [{"type": "text", "text": json.dumps({"data": {"id": "2129878433006035116", "username": "kz_developer"}})}]}
        self.assertEqual(_find_key(_content_json(wrapped), "username"), "kz_developer")
        self.assertEqual(_post_id(wrapped), "2129878433006035116")


if __name__ == "__main__":
    unittest.main()

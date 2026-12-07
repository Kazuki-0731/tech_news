"""X の hosted MCP へ、grok mcp login が保存したユーザー許可で投稿する。

有料の Developer API（OAuth 1.0a）は使わない。トークンはリポジトリの外、
~/.grok/mcp_credentials.json にあり、期限が近ければ refresh_token で更新する。
"""

import json
import os
import re
import time
from pathlib import Path

import requests

MCP_URL = "https://api.x.com/mcp"
TOKEN_URL = "https://api.x.com/2/oauth2/token"
PROTOCOL = "2025-06-18"
_REFRESH_SKEW_SEC = 120


class XAuthError(RuntimeError):
    pass


class XPoster:
    def __init__(self, credentials_path=None, client_secret=None, session=None):
        self.credentials_path = Path(
            credentials_path
            or os.environ.get("X_MCP_CREDENTIALS")
            or Path.home() / ".grok" / "mcp_credentials.json"
        )
        self._client_secret = client_secret
        self._session = session or requests.Session()
        self._mcp_session_id = None
        self._initialized = False

    def available(self):
        try:
            token = self._record().get("token_response", {}).get("access_token")
        except (OSError, json.JSONDecodeError, KeyError, TypeError):
            return False
        return bool(token)

    def post(self, text):
        result = self._tool("create_posts", {"text": text})
        post_id = _post_id(result)
        if not post_id:
            raise RuntimeError("X MCP create_posts returned no post id")
        try:
            self.like(post_id)
        except Exception as exc:
            print(f"X like failed: id={post_id} {exc}")
        return post_id

    def like(self, post_id):
        user_id = self._user_id()
        self._like(user_id, post_id)
        print(f"Liked on X: id={post_id}")

    def _user_id(self):
        result = self._tool("get_users_me", {})
        user_id = _snowflake(_find_key(_content_json(result), "id"))
        if not user_id:
            raise RuntimeError("X MCP get_users_me returned no user id")
        return user_id

    def _like(self, user_id, post_id, refreshed=False):
        token = self._access_token()
        try:
            response = self._session.post(
                f"https://api.x.com/2/users/{user_id}/likes",
                json={"tweet_id": str(post_id)},
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                timeout=(10, 30),
            )
        except requests.RequestException as exc:
            raise RuntimeError(f"X like failed: {exc.__class__.__name__}") from exc
        if response.status_code == 401 and not refreshed:
            self._refresh(force=True)
            return self._like(user_id, post_id, refreshed=True)
        if response.status_code >= 400:
            raise RuntimeError(_http_error(response, "X like"))

    def username(self):
        result = self._tool("get_users_me", {})
        name = _find_key(_content_json(result), "username")
        if not name:
            raise RuntimeError("X MCP get_users_me returned no username")
        return name

    def _tool(self, name, arguments):
        try:
            return self._tool_once(name, arguments)
        except XAuthError:
            self._refresh(force=True)
            self._initialized = False
            self._mcp_session_id = None
            return self._tool_once(name, arguments)

    def _tool_once(self, name, arguments):
        self._ensure_session()
        response = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if response.get("error"):
            raise RuntimeError(_rpc_error(response))
        result = response.get("result") or {}
        if result.get("isError"):
            raise RuntimeError(_tool_error(result))
        return result

    def _ensure_session(self):
        if self._initialized:
            return
        last_error = None
        for _ in range(3):
            try:
                self._rpc(
                    "initialize",
                    {
                        "protocolVersion": PROTOCOL,
                        "capabilities": {},
                        "clientInfo": {"name": "tech_news", "version": "1"},
                    },
                )
                self._rpc("notifications/initialized", notification=True)
                self._initialized = True
                return
            except _EmptyStream as exc:
                last_error = exc
                self._mcp_session_id = None
                time.sleep(0.2)
        raise RuntimeError(f"X MCP initialize failed: {last_error}")

    def _rpc(self, method, params=None, notification=False):
        token = self._access_token()
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notification:
            message["id"] = 1
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": PROTOCOL,
        }
        if self._mcp_session_id:
            headers["Mcp-Session-Id"] = self._mcp_session_id
        try:
            response = self._session.post(
                MCP_URL,
                json=message,
                headers=headers,
                timeout=(10, 30),
                stream=True,
            )
        except requests.RequestException as exc:
            raise RuntimeError(f"X MCP request failed: {exc.__class__.__name__}") from exc
        try:
            if response.status_code == 401:
                raise XAuthError("X MCP unauthorized")
            if response.status_code >= 400:
                raise RuntimeError(_http_error(response, "X MCP"))
            session_id = response.headers.get("Mcp-Session-Id")
            if session_id:
                self._mcp_session_id = session_id
            if notification:
                return None
            payload = _read_payload(response)
        finally:
            response.close()
        if payload is None:
            raise _EmptyStream("empty MCP response")
        return payload

    def _access_token(self):
        record = self._record()
        token = (record.get("token_response") or {}).get("access_token")
        if not token:
            raise XAuthError("X MCP access token is missing")
        if _expired(record):
            self._refresh()
            token = self._record()["token_response"]["access_token"]
        return token

    def _record(self):
        data = json.loads(self.credentials_path.read_text())
        return _select_record(data)

    def _refresh(self, force=False):
        secret = self._secret()
        if not secret:
            raise XAuthError("X_MCP_CLIENT_SECRET is not set")
        path = self.credentials_path
        lock_path = path.with_name(path.name + ".lock")
        lock_path.touch(exist_ok=True)
        with open(lock_path, "a") as lock:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                data = json.loads(path.read_text())
                key, record = _select_item(data)
                if not force and not _expired(record):
                    return
                refreshed = _refresh_token(self._session, record, secret)
                record["token_response"] = refreshed
                record["token_received_at"] = _now_like(record.get("token_received_at"))
                data[key] = record
                _write_private(path, data)
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def _secret(self):
        if self._client_secret:
            return self._client_secret
        env = os.environ.get("X_MCP_CLIENT_SECRET")
        if env:
            return env
        secret_path = Path.home() / ".grok" / "x-mcp.env"
        if not secret_path.is_file():
            return None
        for line in secret_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            if name.strip() == "X_MCP_CLIENT_SECRET":
                return value.strip().strip('"').strip("'")
        return None


def _select_record(data):
    _, record = _select_item(data)
    return record


def _select_item(data):
    if not isinstance(data, dict):
        raise KeyError("credentials")
    for key, record in data.items():
        if isinstance(record, dict) and "api.x.com/mcp" in key:
            return key, record
    raise KeyError("xapi credentials")


def _expired(record):
    token = (record.get("token_response") or {})
    received = record.get("token_received_at")
    expires_in = token.get("expires_in")
    if not isinstance(received, (int, float)) or not isinstance(expires_in, (int, float)):
        return True
    received_sec = received / 1000 if received > 10**12 else received
    return time.time() >= received_sec + expires_in - _REFRESH_SKEW_SEC


def _now_like(previous):
    if isinstance(previous, (int, float)) and previous > 10**12:
        return int(time.time() * 1000)
    return int(time.time())


def _refresh_token(session, record, secret):
    current = record.get("token_response") or {}
    refresh = current.get("refresh_token")
    client_id = record.get("client_id")
    if not refresh or not client_id:
        raise XAuthError("X MCP refresh token is missing")
    try:
        response = session.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id,
            },
            auth=(client_id, secret),
            timeout=(10, 30),
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"X token refresh failed: {exc.__class__.__name__}") from exc
    if response.status_code >= 400:
        raise XAuthError(f"X token refresh failed: HTTP {response.status_code}")
    body = response.json()
    access = body.get("access_token")
    if not access:
        raise XAuthError("X token refresh returned no access token")
    updated = dict(current)
    updated["access_token"] = access
    updated["token_type"] = body.get("token_type") or current.get("token_type") or "bearer"
    if body.get("expires_in") is not None:
        updated["expires_in"] = body["expires_in"]
    if body.get("refresh_token"):
        updated["refresh_token"] = body["refresh_token"]
    if body.get("scope"):
        updated["scope"] = body["scope"]
    return updated


def _write_private(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data))
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    os.chmod(path, 0o600)


# create_posts の content[0].text は 54 桁目から始まる。本文の生改行でここで JSON が切れる。
_QUOTED_ID = re.compile(r'(?:\\*"|")id(?:\\*"|")\s*:\s*(?:\\*")(\d{15,})')


def _read_payload(response):
    content_type = response.headers.get("Content-Type", "")
    if "text/event-stream" in content_type:
        return _first_sse_json(response)
    raw = response.content
    if not raw or not raw.strip():
        return None
    return _parse_mcp_body(raw.decode("utf-8", "replace"))


def _first_sse_json(response):
    """最初の完全な JSON イベントを返す。

    投稿本文の改行が JSON 文字列の中に生で入ると、SSE の空行でイベントが途切れる。
    その場合でも本文より前にある投稿 ID を拾い、投稿成功として扱う。
    """
    data_lines = []
    raw_lines = []
    for line in response.iter_lines(decode_unicode=True):
        if line is None:
            continue
        raw_lines.append(line)
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
            continue
        if line == "" and data_lines:
            payload = "\n".join(data_lines)
            if payload and payload != "[DONE]":
                try:
                    return json.loads(payload)
                except json.JSONDecodeError:
                    continue
            data_lines = []
    blob = "\n".join(raw_lines)
    if not blob.strip():
        return None
    return _parse_mcp_body(blob)


def _parse_mcp_body(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        post_id = _id_in_broken_json(text)
        if not post_id:
            raise
        return _id_result(post_id)


def _id_in_broken_json(text):
    match = _QUOTED_ID.search(text or "")
    if not match:
        return None
    return _snowflake(match.group(1))


def _id_result(post_id):
    return {"content": [{"type": "text", "text": json.dumps({"data": {"id": post_id}})}]}


def _post_id(result):
    parsed = _content_json(result)
    data = parsed.get("data") if isinstance(parsed, dict) else None
    if isinstance(data, dict):
        snowflake = _snowflake(data.get("id"))
        if snowflake:
            return snowflake
    return _snowflake(_find_key(parsed, "id"))


def _content_json(result):
    content = result.get("content") if isinstance(result, dict) else None
    texts = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                texts.append(item["text"])
    for text in texts:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            continue
    return result


def _find_key(value, key):
    if isinstance(value, dict):
        if key in value and value[key] not in (None, ""):
            return value[key]
        for child in value.values():
            found = _find_key(child, key)
            if found not in (None, ""):
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_key(child, key)
            if found not in (None, ""):
                return found
    return None


def _snowflake(value):
    if value is None:
        return None
    text = str(value)
    if text.isdigit() and len(text) >= 15:
        return text
    return None


def _rpc_error(response):
    error = response.get("error") or {}
    message = error.get("message") if isinstance(error, dict) else str(error)
    return f"X MCP error: {message}"[:200]


def _tool_error(result):
    text = ""
    content = result.get("content")
    if isinstance(content, list) and content:
        text = content[0].get("text") or ""
    return f"X MCP tool error: {text}"[:200]


def _http_error(response, what):
    detail = ""
    try:
        body = json.loads(response.content.decode() or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        body = None
    if isinstance(body, dict):
        detail = body.get("detail") or body.get("title") or ""
        if not detail and isinstance(body.get("error"), str):
            detail = body["error"]
    suffix = f": {detail}" if detail else ""
    return f"{what} HTTP {response.status_code}{suffix}"[:200]


class _EmptyStream(RuntimeError):
    pass

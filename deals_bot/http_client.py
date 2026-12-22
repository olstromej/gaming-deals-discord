"""Small HTTP client with retries for public store requests and Discord."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from deals_bot.errors import HttpError

USER_AGENT = "gaming-deals-discord/1.0 (+https://github.com/olstromej/gaming-deals-discord)"
PLAYSTATION_STORE_HOSTS = {"web.np.playstation.com", "store.playstation.com"}


@dataclass
class HttpResponse:
    status: int
    body: bytes
    headers: object


def safe_url(url: str) -> str:
    """Drop query strings, and drop Discord webhook tokens from errors."""

    parts = urllib.parse.urlsplit(url)
    host = parts.netloc.lower()
    if "discord.com" in host or "discordapp.com" in host:
        return f"{parts.scheme}://{parts.netloc}/api/webhooks/[redacted]"
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def _header(headers: object, name: str) -> str | None:
    if headers is None or not hasattr(headers, "get"):
        return None
    value = headers.get(name)
    if value is None:
        value = headers.get(name.lower())
    if value is None:
        return None
    return str(value)


def _retry_delay(attempt: int, payload: bytes, headers: object) -> float:
    retry_after = _header(headers, "Retry-After")
    if retry_after:
        try:
            return min(60.0, float(retry_after))
        except ValueError:
            pass
    try:
        data = json.loads(payload.decode("utf-8") or "{}")
        if isinstance(data, dict) and "retry_after" in data:
            return min(60.0, float(data["retry_after"]))
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        pass
    return min(30.0, float(2**attempt))


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc.lower()


def _retry_playstation_forbidden(url: str, status: int) -> bool:
    """PlayStation Store GraphQL sometimes returns a transient 403 Access Denied."""

    return status == 403 and _host(url) in PLAYSTATION_STORE_HOSTS


def _short_backoff(attempt: int) -> float:
    return min(2.0, 0.5 * float(2**attempt))


class HttpClient:
    """GET and POST JSON. Retries 429 and 5xx, PlayStation Store 403s, and honors Retry-After."""

    def __init__(self, opener=None, sleep=time.sleep, max_attempts: int = 4):
        self._opener = opener or urllib.request.urlopen
        self._sleep = sleep
        self._max_attempts = max_attempts

    def pause(self, seconds: float) -> None:
        if seconds and seconds > 0:
            self._sleep(seconds)

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 45,
    ) -> HttpResponse:
        merged = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/html;q=0.8, */*;q=0.5",
        }
        if headers:
            merged.update(headers)
        last_error = "unknown error"
        for attempt in range(self._max_attempts):
            req = urllib.request.Request(url, data=body, headers=merged, method=method)
            try:
                with self._opener(req, timeout=timeout) as resp:
                    payload = resp.read()
                    status = int(getattr(resp, "status", 200))
                    return HttpResponse(status, payload, getattr(resp, "headers", {}))
            except urllib.error.HTTPError as exc:
                payload = exc.read() if getattr(exc, "fp", None) else b""
                status = int(exc.code)
                retryable = (
                    status == 429
                    or 500 <= status < 600
                    or _retry_playstation_forbidden(url, status)
                )
                if retryable:
                    last_error = f"HTTP {status}"
                    if attempt + 1 < self._max_attempts:
                        if _retry_playstation_forbidden(url, status):
                            self.pause(_short_backoff(attempt))
                        else:
                            self.pause(_retry_delay(attempt, payload, exc.headers))
                        continue
                detail = payload[:180].decode("utf-8", "replace")
                raise HttpError(f"HTTP {status} from {safe_url(url)}: {detail}") from exc
            except urllib.error.URLError as exc:
                last_error = str(getattr(exc, "reason", exc))
                if attempt + 1 < self._max_attempts:
                    self.pause(min(30.0, float(2**attempt)))
                    continue
        raise HttpError(
            f"Request failed after {self._max_attempts} attempts ({last_error}): {safe_url(url)}"
        )

    def get_json(self, url: str, headers: dict[str, str] | None = None) -> object:
        response = self.request("GET", url, headers=headers)
        if response.status != 200:
            raise HttpError(f"HTTP {response.status} from {safe_url(url)}")
        try:
            return json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HttpError(f"Expected JSON from {safe_url(url)}") from exc

    def get_bytes(self, url: str, headers: dict[str, str] | None = None) -> bytes:
        response = self.request("GET", url, headers=headers)
        if response.status != 200:
            raise HttpError(f"HTTP {response.status} from {safe_url(url)}")
        return response.body

    def post_json_data(
        self,
        url: str,
        payload: dict,
        headers: dict[str, str] | None = None,
    ) -> object:
        response = self.post_json(url, payload, headers=headers)
        try:
            return json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HttpError(f"Expected JSON from {safe_url(url)}") from exc

    def post_json(
        self,
        url: str,
        payload: dict,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        merged = {"Content-Type": "application/json"}
        if headers:
            merged.update(headers)
        body = json.dumps(payload).encode("utf-8")
        response = self.request("POST", url, headers=merged, body=body)
        if response.status < 200 or response.status >= 300:
            detail = response.body[:180].decode("utf-8", "replace")
            raise HttpError(f"HTTP {response.status} from {safe_url(url)}: {detail}")
        return response

    def patch_json(
        self,
        url: str,
        payload: dict,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        merged = {"Content-Type": "application/json"}
        if headers:
            merged.update(headers)
        body = json.dumps(payload).encode("utf-8")
        response = self.request("PATCH", url, headers=merged, body=body)
        if response.status < 200 or response.status >= 300:
            detail = response.body[:180].decode("utf-8", "replace")
            raise HttpError(f"HTTP {response.status} from {safe_url(url)}: {detail}")
        return response

    def delete(self, url: str, headers: dict[str, str] | None = None) -> HttpResponse:
        response = self.request("DELETE", url, headers=headers)
        if response.status < 200 or response.status >= 300:
            detail = response.body[:180].decode("utf-8", "replace")
            raise HttpError(f"HTTP {response.status} from {safe_url(url)}: {detail}")
        return response

"""GitHub REST client: token from environment/git credential store, usage accounting, backoff."""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from . import db


class GitHubError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def find_token() -> str | None:
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(name)
        if value:
            return value.strip()
    try:
        out = subprocess.run(
            ["gh", "auth", "token"], capture_output=True, text=True, timeout=10
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        out = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            capture_output=True, text=True, timeout=10,
        )
        if out.returncode == 0:
            for line in out.stdout.splitlines():
                if line.startswith("password="):
                    return line.split("=", 1)[1].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


class GitHubClient:
    def __init__(self, conn, limits, *, token: str | None = None):
        self.conn = conn
        self.limits = limits
        self.token = token if token is not None else find_token()
        self.requests_made = 0

    def _request(self, url: str, params: dict | None = None) -> dict:
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        resource = "search" if "/search/" in url else "core"
        attempt = 0
        while True:
            attempt += 1
            req = urllib.request.Request(url)
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("X-GitHub-Api-Version", "2022-11-28")
            req.add_header("User-Agent", "arch-mimicry-pilot")
            if self.token:
                req.add_header("Authorization", f"Bearer {self.token}")
            status = 0
            limit_value = remaining = None
            body = b""
            error = None
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    status = resp.status
                    body = resp.read()
                    limit_value = _int_header(resp, "X-RateLimit-Limit")
                    remaining = _int_header(resp, "X-RateLimit-Remaining")
                    reset = _int_header(resp, "X-RateLimit-Reset")
                    retry_after = _int_header(resp, "Retry-After")
            except urllib.error.HTTPError as exc:
                status = exc.code
                body = exc.read()
                limit_value = _int_header(exc, "X-RateLimit-Limit")
                remaining = _int_header(exc, "X-RateLimit-Remaining")
                reset = _int_header(exc, "X-RateLimit-Reset")
                retry_after = _int_header(exc, "Retry-After")
                error = exc.reason
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                self.requests_made += 1
                db.record_api_usage(
                    self.conn, resource=resource, endpoint=_endpoint(url),
                    status=0, limit_value=None, remaining=None, error=str(exc),
                )
                raise GitHubError(f"network error: {exc}") from exc
            self.requests_made += 1
            db.record_api_usage(
                self.conn, resource=resource, endpoint=_endpoint(url), status=status,
                limit_value=limit_value, remaining=remaining, error=error,
            )
            if status == 200:
                self.conn.commit()
                return json.loads(body.decode("utf-8"))
            limited = status in (403, 429) and (
                remaining == 0 or retry_after is not None or b"rate limit" in body.lower()
            )
            if limited and attempt <= 2:
                wait = _wait_seconds(reset, retry_after)
                if wait is not None and wait <= self.limits.api_wait_max_seconds:
                    time.sleep(max(1, wait))
                    continue
            message = body.decode("utf-8", errors="replace")[:500]
            self.conn.commit()
            raise GitHubError(f"HTTP {status}: {message}", status=status)

    def search_repositories(self, query: str, page: int, per_page: int) -> dict:
        return self._request(
            "https://api.github.com/search/repositories",
            {"q": query, "page": page, "per_page": per_page, "sort": "updated", "order": "desc"},
        )


def _int_header(obj, name: str) -> int | None:
    value = obj.headers.get(name)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _wait_seconds(reset: int | None, retry_after: int | None) -> int | None:
    if retry_after is not None:
        return retry_after
    if reset is not None:
        return max(1, reset - int(time.time()) + 1)
    return None


def _endpoint(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    return parsed.path

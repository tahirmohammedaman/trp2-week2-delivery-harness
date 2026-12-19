"""The harness's GitHub identity: a GitHub App installed on the products organisation.

Product repositories, issues and commits are made only through this App (installation
token), so they carry the App's bot identity, not a person's. Tokens are short-lived and
never written to disk or to git config.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
import time
from pathlib import Path

import httpx
import jwt

from ..config import settings

log = logging.getLogger("github")
API = "https://api.github.com"


class GitHubApp:
    def __init__(self):
        self.org = settings.github_org
        self.enabled = bool(settings.github_org and settings.github_app_id and settings.github_installation_id
                            and settings.github_key_path and Path(settings.github_key_path).expanduser().exists())
        self._token: str | None = None
        self._token_exp = 0.0
        self.slug: str | None = None
        self.bot_id: int | None = None

    def _jwt(self) -> str:
        key = Path(settings.github_key_path).expanduser().read_text()
        now = int(time.time())
        return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": settings.github_app_id}, key, algorithm="RS256")

    async def token(self) -> str:
        if self._token and time.time() < self._token_exp - 120:
            return self._token
        async with httpx.AsyncClient(timeout=20) as c:
            h = {"Authorization": f"Bearer {self._jwt()}", "Accept": "application/vnd.github+json"}
            r = await c.post(f"{API}/app/installations/{settings.github_installation_id}/access_tokens", headers=h)
            r.raise_for_status()
            self._token = r.json()["token"]
            self._token_exp = time.time() + 3300
            if not self.slug:
                a = await c.get(f"{API}/app", headers=h)
                a.raise_for_status()
                self.slug = a.json()["slug"]
                u = await c.get(f"{API}/users/{self.slug}[bot]")
                if u.status_code == 200:
                    self.bot_id = u.json()["id"]
        return self._token

    async def _api(self, method: str, path: str, **kw) -> httpx.Response:
        tok = await self.token()
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {tok}",
                                                                   "Accept": "application/vnd.github+json"}, **kw)
            return r

    @property
    def author(self) -> tuple[str, str]:
        name = f"{self.slug}[bot]" if self.slug else "delivery-harness[bot]"
        email = f"{self.bot_id}+{name}@users.noreply.github.com" if self.bot_id else "delivery-harness@users.noreply.github.com"
        return name, email

    async def ensure_repo(self, name: str, description: str) -> str:
        r = await self._api("GET", f"/repos/{self.org}/{name}")
        if r.status_code == 200:
            return r.json()["html_url"]
        r = await self._api("POST", f"/orgs/{self.org}/repos",
                            json={"name": name, "description": description[:300], "private": True, "has_issues": True,
                                  "auto_init": False})
        if r.status_code >= 300:
            raise RuntimeError(f"create repo failed: {r.status_code} {r.text[:300]}")
        return r.json()["html_url"]

    async def create_issue(self, repo: str, title: str, body: str, labels: list[str] | None = None) -> dict:
        r = await self._api("POST", f"/repos/{self.org}/{repo}/issues",
                            json={"title": title[:250], "body": body[:60000], "labels": labels or []})
        if r.status_code >= 300:
            raise RuntimeError(f"create issue failed: {r.status_code} {r.text[:300]}")
        j = r.json()
        return {"number": j["number"], "url": j["html_url"]}

    async def comment(self, repo: str, number: int, body: str) -> None:
        await self._api("POST", f"/repos/{self.org}/{repo}/issues/{number}/comments", json={"body": body[:60000]})

    async def close_issue(self, repo: str, number: int) -> None:
        await self._api("PATCH", f"/repos/{self.org}/{repo}/issues/{number}", json={"state": "closed"})

    async def push(self, local: Path, repo: str, branch: str = "main") -> None:
        tok = await self.token()
        url = f"https://x-access-token:{tok}@github.com/{self.org}/{repo}.git"
        await _git(local, "push", url, f"HEAD:{branch}", secret=tok)


async def _git(repo: Path, *args: str, secret: str | None = None, env: dict | None = None) -> str:
    def run():
        p = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, env=env)
        if p.returncode != 0:
            msg = (p.stderr or p.stdout)
            if secret:
                msg = msg.replace(secret, "***")
            raise RuntimeError(f"git {args[0]} failed: {msg[-500:]}")
        return p.stdout.strip()
    return await asyncio.to_thread(run)


async def commit_all(repo: Path, message: str, author: tuple[str, str]) -> str:
    import os
    env = dict(os.environ)
    env.update({"GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1],
                "GIT_COMMITTER_NAME": author[0], "GIT_COMMITTER_EMAIL": author[1]})
    if not (repo / ".git").exists():
        # never let git walk up to an enclosing repository (e.g. the harness's own) and commit there
        await init_repo(repo)
    env["GIT_CEILING_DIRECTORIES"] = str(repo.resolve().parent)
    await _git(repo, "add", "-A", env=env)
    status = await _git(repo, "status", "--porcelain", env=env)
    if status:
        await _git(repo, "commit", "-q", "-m", message, env=env)
    return await _git(repo, "rev-parse", "HEAD", env=env)


async def init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if not (path / ".git").exists():
        await _git(path, "init", "-q", "-b", "main")


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:60] or "product"


def repo_name_for(client_name: str, product_slug: str | None) -> str:
    """Stable per client: the first run picks the name, later runs reuse it (var/repos.json)."""
    path = settings.var_dir / "repos.json"
    m = json.loads(path.read_text()) if path.exists() else {}
    key = slug(client_name)
    if key not in m:
        m[key] = f"{key}-{slug(product_slug or 'app')}"[:90]
        path.write_text(json.dumps(m, indent=1))
    return m[key]

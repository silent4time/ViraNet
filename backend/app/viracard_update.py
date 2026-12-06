"""Check for ViraCard updates from GitHub (silent4time/ViraCard-plugin-wp).

Uses the existing github_token from settings if set.
Returns latest version info and changelog excerpt.
"""
import json, os, httpx
from . import db

REPO = "silent4time/ViraCard-plugin-wp"
API = f"https://api.github.com/repos/{REPO}"


def check_update() -> dict:
    token = str(db.get("github_token") or "").strip()
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with httpx.Client(timeout=15.0, headers=headers) as c:
            # Latest release or just the main branch info
            r = c.get(f"{API}/releases/latest")
            if r.status_code == 200:
                rel = r.json()
                return {
                    "ok": True,
                    "version": rel.get("tag_name") or rel.get("name") or "unknown",
                    "published": rel.get("published_at") or "",
                    "body": (rel.get("body") or "")[:1500],
                    "html_url": rel.get("html_url") or f"https://github.com/{REPO}/releases",
                }
            # Fallback: latest commit on main
            r2 = c.get(f"{API}/commits/main")
            if r2.status_code == 200:
                com = r2.json()
                msg = (com.get("commit", {}).get("message") or "")[:800]
                return {
                    "ok": True,
                    "version": com.get("sha", "")[:7],
                    "published": com.get("commit", {}).get("author", {}).get("date") or "",
                    "body": msg,
                    "html_url": com.get("html_url") or f"https://github.com/{REPO}",
                }
            return {"ok": False, "error": f"HTTP {r.status_code}"} 
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}

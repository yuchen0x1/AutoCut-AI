"""Read-only update discovery and local plugin strategy declarations."""

from __future__ import annotations

import httpx
import re
from typing import Any


APP_VERSION = "0.1.0"
REPOSITORY_OWNER = "yuchen0x1"
REPOSITORY_NAME = "AutoCut-AI"


class UpdateError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _version_key(value: str) -> tuple:
    return tuple(int(part) for part in re.findall(r"\d+", value)[:3]) or (0,)


def normalize_tag(tag: str) -> str:
    value = str(tag).strip().lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.]+)?", value):
        raise UpdateError("INVALID_RELEASE_TAG", f"Release tag is not semantic version format: {tag}")
    return value


def parse_release(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict) or not isinstance(payload.get("tag_name"), str):
        raise UpdateError("INVALID_RELEASE_RESPONSE", "GitHub returned an unexpected release document.")
    if payload.get("draft"):
        raise UpdateError("DRAFT_RELEASE", "Draft releases are not user updates.")
    version = normalize_tag(payload["tag_name"])
    assets = []
    for item in payload.get("assets") or []:
        if not isinstance(item, dict):
            continue
        assets.append({
            "name": item.get("name"),
            "size": item.get("size"),
            "url": item.get("browser_download_url"),
        })
    return {
        "version": version,
        "tag": payload["tag_name"],
        "release_url": payload.get("html_url"),
        "published_at": payload.get("published_at"),
        "assets": assets,
        "notes": payload.get("body") or "",
    }


def check_for_update(
    *,
    repository: str | None = None,
    current_version: str = APP_VERSION,
    timeout: float = 8.0,
) -> dict[str, Any]:
    full_repository = repository or f"{REPOSITORY_OWNER}/{REPOSITORY_NAME}"
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", full_repository):
        raise UpdateError("INVALID_REPOSITORY", "Repository must be owner/name.")
    try:
        response = httpx.get(
            f"https://api.github.com/repos/{full_repository}/releases/latest",
            timeout=timeout,
            headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
        )
    except httpx.HTTPError as exc:
        raise UpdateError("UPDATE_NETWORK_FAILED", f"Could not query GitHub releases: {exc}") from exc
    if response.status_code == 404:
        raise UpdateError("RELEASE_NOT_FOUND", "No published release is available yet.")
    if response.status_code == 403:
        raise UpdateError("GITHUB_RATE_LIMITED", "GitHub API rate limit was reached; try again later.")
    if response.status_code != 200:
        raise UpdateError("UPDATE_QUERY_FAILED", f"GitHub release query failed with HTTP {response.status_code}.")
    try:
        payload = response.json()
    except ValueError as exc:
        raise UpdateError("INVALID_RELEASE_RESPONSE", "GitHub release response is not JSON.") from exc
    latest = parse_release(payload)
    latest["current_version"] = current_version
    latest["update_available"] = _version_key(latest["version"]) > _version_key(normalize_tag(current_version))
    return latest

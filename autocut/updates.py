"""Read-only update discovery and local plugin strategy declarations."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from . import __version__ as APP_VERSION


REPOSITORY_OWNER = "yuchen0x1"
REPOSITORY_NAME = "AutoCut-AI"
_VERSION_PATTERN = re.compile(
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
)


class UpdateError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _version_key(value: str) -> tuple:
    version = normalize_tag(value)
    match = _VERSION_PATTERN.fullmatch(version)
    assert match is not None
    prerelease = match[4]
    identifiers = tuple((0, int(part)) if part.isdigit() else (1, part)
                        for part in prerelease.split(".")) if prerelease else ()
    return (int(match[1]), int(match[2]), int(match[3]), prerelease is None, identifiers)


def normalize_tag(tag: str) -> str:
    value = tag.strip().removeprefix("v") if isinstance(tag, str) else ""
    if not _VERSION_PATTERN.fullmatch(value):
        raise UpdateError("INVALID_RELEASE_TAG", f"Release tag is not semantic version format: {tag}")
    return value


def _repository_name(repository: str | None) -> str:
    value = repository if repository is not None else f"{REPOSITORY_OWNER}/{REPOSITORY_NAME}"
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value)
            or any(part in {".", ".."} for part in value.split("/"))):
        raise UpdateError("INVALID_REPOSITORY", "Repository must be owner/name.")
    return value


def _release_url(value: Any, expected_path: str) -> str:
    try:
        if not isinstance(value, str) or any(ord(character) < 32 for character in value) or "\\" in value:
            raise ValueError("Invalid URL text")
        parsed = urlsplit(value)
        path = unquote(parsed.path, errors="strict")
        # GitHub repository names are case-insensitive; tags and asset names are not.
        actual_parts, expected_parts = path.split("/"), expected_path.split("/")
        if (parsed.scheme != "https" or parsed.netloc.lower() != "github.com"
                or parsed.query or parsed.fragment or len(actual_parts) != len(expected_parts)
                or [part.lower() for part in actual_parts[:3]] != [part.lower() for part in expected_parts[:3]]
                or actual_parts[3:] != expected_parts[3:]):
            raise ValueError("URL does not match this repository and release tag")
    except (ValueError, UnicodeError) as exc:
        raise UpdateError("UNTRUSTED_RELEASE_URL", "Release links must point to this GitHub repository and tag.") from exc
    return value


def parse_release(payload: dict[str, Any], *, repository: str | None = None) -> dict[str, Any]:
    full_repository = _repository_name(repository)
    if not isinstance(payload, dict) or not isinstance(payload.get("tag_name"), str):
        raise UpdateError("INVALID_RELEASE_RESPONSE", "GitHub returned an unexpected release document.")
    if payload.get("draft"):
        raise UpdateError("DRAFT_RELEASE", "Draft releases are not user updates.")
    version = normalize_tag(payload["tag_name"])
    if payload.get("prerelease") or _VERSION_PATTERN.fullmatch(version)[4]:
        raise UpdateError("PRERELEASE_RELEASE", "Prereleases are not stable user updates.")
    release_url = _release_url(payload.get("html_url"), f"/{full_repository}/releases/tag/{payload['tag_name']}")
    raw_assets = payload.get("assets")
    if raw_assets is None:
        raw_assets = []
    if not isinstance(raw_assets, list):
        raise UpdateError("INVALID_RELEASE_RESPONSE", "Release assets must be an array.")
    assets = []
    for item in raw_assets:
        if (not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]
                or item["name"] in {".", ".."} or any(character in item["name"] for character in "/\\")
                or any(ord(character) < 32 for character in item["name"])
                or type(item.get("size")) is not int or item["size"] < 0):
            raise UpdateError("INVALID_RELEASE_RESPONSE", "GitHub returned an invalid release asset.")
        url = _release_url(item.get("browser_download_url"),
                           f"/{full_repository}/releases/download/{payload['tag_name']}/{item['name']}")
        assets.append({
            "name": item["name"],
            "size": item["size"],
            "url": url,
        })
    return {
        "version": version,
        "tag": payload["tag_name"],
        "release_url": release_url,
        "published_at": payload.get("published_at"),
        "assets": assets,
        "notes": payload.get("body") or "",
    }


def check_for_update(
    *,
    repository: str | None = None,
    current_version: str | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    full_repository = _repository_name(repository)
    current_version = normalize_tag(APP_VERSION if current_version is None else current_version)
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
    latest = parse_release(payload, repository=full_repository)
    latest["current_version"] = current_version
    latest["update_available"] = _version_key(latest["version"]) > _version_key(current_version)
    return latest

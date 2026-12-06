import os
import re
import requests


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}"
        )
    return value


def github_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def find_open_pr_for_commit(
    repository: str,
    commit_sha: str,
    token: str,
    target_branch: str,
) -> int:

    headers = github_headers(token)

    # First attempt: Find PR associated with commit SHA
    url = (
        f"https://api.github.com/repos/"
        f"{repository}/commits/{commit_sha}/pulls"
    )

    response = requests.get(
        url,
        headers=headers,
        timeout=30,
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"GitHub commit PR lookup failed. "
            f"HTTP {response.status_code}"
        )

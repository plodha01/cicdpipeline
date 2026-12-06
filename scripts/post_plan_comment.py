"""Post a Terraform plan or pipeline test note to a GitHub pull request."""

import os
import re
import requests

API = "https://api.github.com"


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def find_open_pr(repository: str, sha: str, target: str, token: str) -> int:
    # First, try to identify the PR using the commit SHA.
    response = requests.get(
        f"{API}/repos/{repository}/commits/{sha}/pulls",
        headers=headers(token),
        timeout=30,
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"Commit-to-PR lookup failed (HTTP {response.status_code})"
        )

    matches = [
        p for p in response.json()
        if p.get("state") == "open"
        and p.get("base", {}).get("ref") == target
    ]

    if len(matches) == 1:
        return int(matches[0]["number"])

    if len(matches) > 1:
        raise RuntimeError(
            "Multiple open PRs match this commit and target branch"
        )

    # Fallback: Search open PRs targeting the configured branch.
    print(
        "No matching PR for commit; checking open PRs on target branch...",
        flush=True,
    )

    response = requests.get(
        f"{API}/repos/{repository}/pulls",
        headers=headers(token),
        params={
            "state": "open",
            "base": target,
            "per_page": 100,
        },
        timeout=30,
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"Open PR lookup failed (HTTP {response.status_code})"
        )

    prs = response.json()

    head_matches = [
        p for p in prs
        if p.get("head", {}).get("sha") == sha
    ]

    if len(head_matches) == 1:
        return int(head_matches[0]["number"])

    # Fallback intended only for the current single-PR test.
    if len(prs) == 1:
        print(
            "Using sole open PR on target branch (lab fallback).",
            flush=True,
        )
        return int(prs[0]["number"])

    raise RuntimeError(
        f"Cannot identify PR safely: {len(prs)} open PRs target {target}. "
        "Pass explicit PR metadata for multi-PR use."
    )


def read_plan(path: str = "plan.txt") -> str:
    with open(
        path,
        "r",
        encoding="utf-8",
        errors="replace",
    ) as file:
        return file.read()


def summary(text: str) -> str:
    match = re.search(
        r"Plan:\s+(\d+)\s+to add,\s+"
        r"(\d+)\s+to change,\s+"
        r"(\d+)\s+to destroy",
        text,
    )

    if not match:
        return "No Terraform plan summary detected (possibly a test message)."

    add, change, destroy = match.groups()

    return (
        f"Add: {add}, "
        f"Change: {change}, "
        f"Destroy: {destroy}"
    )


def chunks(text: str, size: int = 50000) -> list[str]:
    if not text:
        return ["No plan output available."]

    parts = []

    while text:
        if len(text) <= size:
            parts.append(text)
            break

        cut = text.rfind("\n", 0, size)

        if cut <= 0:
            cut = size

        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")

    return parts


def post_comment(
    repository: str,
    number: int,
    body: str,
    token: str,
) -> None:
    response = requests.post(
        f"{API}/repos/{repository}/issues/{number}/comments",
        headers=headers(token),
        json={"body": body},
        timeout=30,
    )

    if response.status_code not in (200, 201):
        raise RuntimeError(
            f"GitHub comment failed (HTTP {response.status_code}). "
            "Check fine-grained PAT repository access and "
            "Issues/Pull requests write permission."
        )


def main() -> None:
    repository = required_env("GITHUB_REPOSITORY")
    sha = required_env("COMMIT_SHA")
    target = required_env("TARGET_BRANCH")
    environment = required_env("DEPLOY_ENV")
    token = required_env("GITHUB_TOKEN")

    plan_exit = int(os.environ.get("PLAN_EXIT", "1"))

    print("Finding GitHub pull request...", flush=True)

    number = find_open_pr(
        repository,
        sha,
        target,
        token,
    )

    print(f"Found PR #{number}", flush=True)

    text = read_plan()
    pieces = chunks(text)

    status = "SUCCEEDED" if plan_exit == 0 else "FAILED"

    for index, piece in enumerate(pieces, start=1):
        safe_piece = piece.replace("```", "` ` `")

        body = (
            f"### Terraform PR Plan: {environment}\n\n"
            f"**Status:** {status}\n\n"
            f"**Commit:** `{sha}`\n\n"
            f"**{summary(text)}**\n\n"
            f"**Part {index}/{len(pieces)}**\n\n"
            f"```text\n{safe_piece}\n```"
        )

        post_comment(
            repository,
            number,
            body,
            token,
        )

    print(
        f"Terraform plan comment posted successfully to PR #{number}",
        flush=True,
    )


if __name__ == "__main__":
    main()

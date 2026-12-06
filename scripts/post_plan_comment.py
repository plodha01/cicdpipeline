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

    if response.status_code == 200:
        for pr in response.json():
            if (
                pr.get("state") == "open"
                and pr.get("base", {}).get("ref") == target_branch
            ):
                return int(pr["number"])
    else:
        raise RuntimeError(
            f"GitHub commit PR lookup failed. HTTP {response.status_code}"
        )

    # Second attempt: Find open PRs targeting the branch
    print("Commit lookup did not identify PR. Trying branch lookup...")

    url = f"https://api.github.com/repos/{repository}/pulls"

    response = requests.get(
        url,
        headers=headers,
        params={
            "state": "open",
            "base": target_branch,
            "per_page": 100,
        },
        timeout=30,
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"Failed to list open PRs. HTTP {response.status_code}"
        )

    prs = response.json()

    if len(prs) == 1:
        pr_number = int(prs[0]["number"])
        print(f"Identified PR #{pr_number} using branch lookup")
        return pr_number

    raise RuntimeError(
        "Unable to identify PR uniquely. "
        f"Found {len(prs)} open PRs targeting {target_branch}."
    )


def extract_summary(plan_text: str) -> str:

    match = re.search(
        r"Plan:\s+(\d+)\s+to add,\s+"
        r"(\d+)\s+to change,\s+"
        r"(\d+)\s+to destroy",
        plan_text,
    )

    if not match:
        return "No Terraform plan summary detected."

    add_count, change_count, destroy_count = match.groups()

    return (
        f"Summary: add={add_count}, "
        f"change={change_count}, "
        f"destroy={destroy_count}"
    )


def read_plan(path: str) -> str:

    if not os.path.exists(path):
        raise RuntimeError(f"Plan file not found: {path}")

    with open(
        path,
        "r",
        encoding="utf-8",
        errors="replace",
    ) as handle:
        return handle.read()


def split_for_github_comment(
    text: str,
    limit: int = 55000,
) -> listchunks = []
    remaining = text

    while len(remaining) > limit:

        idx = remaining.rfind("\n", 0, limit)

        if idx <= 0:
            idx = limit

        chunks.append(remaining[:idx])
        remaining = remaining[idx:].lstrip()

    if remaining:
        chunks.append(remaining)

    return chunks or ["No plan output available."]


def post_comment(
    repository: str,
    pr_number: int,
    body: str,
    token: str,
) -> None:

    url = (
        f"https://api.github.com/repos/"
        f"{repository}/issues/{pr_number}/comments"
    )

    response = requests.post(
        url,
        headers=github_headers(token),
        json={"body": body},
        timeout=30,
    )

    if response.status_code not in (200, 201):
        raise RuntimeError(
            f"Failed to post GitHub PR comment. "
            f"HTTP {response.status_code}"
        )


def main() -> None:

    repository = required_env("GITHUB_REPOSITORY")
    commit_sha = required_env("COMMIT_SHA")
    token = required_env("GITHUB_TOKEN")
    target_branch = required_env("TARGET_BRANCH")
    deploy_env = required_env("DEPLOY_ENV")

    plan_exit = int(os.getenv("PLAN_EXIT", "1"))

    print("Finding GitHub pull request...")

    pr_number = find_open_pr_for_commit(
        repository,
        commit_sha,
        token,
        target_branch,
    )

    print(f"Found PR #{pr_number}")

    plan_text = read_plan("plan.txt")
    summary = extract_summary(plan_text)

    status = "SUCCEEDED" if plan_exit == 0 else "FAILED"

    intro = (
        f"### Terraform Plan: {deploy_env}\n\n"
        f"**Status:** {status}\n\n"
        f"**Commit:** `{commit_sha}`\n\n"
        f"**{summary}**\n\n"
    )

    chunks = split_for_github_comment(plan_text)

    for index, chunk in enumerate(chunks, start=1):

        body = (
            f"{intro}"
            f"**Part {index}/{len(chunks)}**\n\n"
            f"```text\n{chunk}\n```"
        )

        post_comment(
            repository,
            pr_number,
            body,
            token,
        )

    print(
        f"Terraform plan comment posted successfully "
        f"to PR #{pr_number}"
    )


if __name__ == "__main__":
    main()

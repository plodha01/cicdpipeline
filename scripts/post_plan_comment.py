import os
import re
import sys
import requests


API = "https://api.github.com"
STATUS_CONTEXT = "terraform-pr-plan"


def required_env(name):
    value = os.getenv(name, "").strip()

    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}"
        )

    return value


def github_headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def github_get(url, token, params=None):
    response = requests.get(
        url,
        headers=github_headers(token),
        params=params,
        timeout=30,
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"GitHub GET failed: HTTP {response.status_code}"
        )

    return response.json()


def find_open_pr(repository, commit_sha, target_branch, token):

    print("Finding GitHub pull request...", flush=True)

    url = (
        f"{API}/repos/{repository}/commits/"
        f"{commit_sha}/pulls"
    )

    prs = github_get(url, token)

    matches = [
        pr for pr in prs
        if pr.get("state") == "open"
        and pr.get("base", {}).get("ref") == target_branch
    ]

    if len(matches) == 1:
        return matches[0]

    if len(matches) > 1:
        raise RuntimeError(
            "Multiple PRs matched the source commit."
        )

    print(
        "Commit lookup failed. Trying branch lookup...",
        flush=True,
    )

    url = f"{API}/repos/{repository}/pulls"

    prs = github_get(
        url,
        token,
        params={
            "state": "open",
            "base": target_branch,
            "per_page": 100,
        },
    )

    # Prefer exact head commit match.
    matches = [
        pr for pr in prs
        if pr.get("head", {}).get("sha") == commit_sha
    ]

    if len(matches) == 1:
        return matches[0]

    # Lab-only fallback.
    if len(prs) == 1:
        print(
            "Using the only open PR targeting the branch.",
            flush=True,
        )
        return prs[0]

    raise RuntimeError(
        "Unable to identify the correct PR uniquely."
    )


def get_pr_head(repository, pr_number, token):

    url = f"{API}/repos/{repository}/pulls/{pr_number}"

    pr = github_get(url, token)

    if pr.get("state") != "open":
        raise RuntimeError("Pull request is no longer open.")

    return pr["head"]["sha"]


def publish_status(
    repository,
    sha,
    state,
    description,
    token,
):

    url = (
        f"{API}/repos/{repository}/statuses/{sha}"
    )

    payload = {
        "state": state,
        "context": STATUS_CONTEXT,
        "description": description[:140],
    }

    response = requests.post(
        url,
        headers=github_headers(token),
        json=payload,
        timeout=30,
    )

    if response.status_code != 201:
        raise RuntimeError(
            "Failed to publish GitHub commit status. "
            f"HTTP {response.status_code}"
        )

    print(
        f"GitHub status published: {state}",
        flush=True,
    )


def read_plan():

    if not os.path.exists("plan.txt"):
        return "Terraform plan output not found."

    with open(
        "plan.txt",
        "r",
        encoding="utf-8",
        errors="replace",
    ) as file:
        return file.read()


def extract_summary(text):

    match = re.search(
        r"Plan:\s+(\d+)\s+to add,\s+"
        r"(\d+)\s+to change,\s+"
        r"(\d+)\s+to destroy",
        text,
    )

    if not match:
        if "No changes." in text:
            return "No infrastructure changes."

        return "No Terraform plan summary detected."

    add, change, destroy = match.groups()

    return (
        f"Add: {add}, "
        f"Change: {change}, "
        f"Destroy: {destroy}"
    )


def split_comment(text, limit=50000):

    if not text:
        return ["No plan output available."]

    parts = []

    while text:

        if len(text) <= limit:
            parts.append(text)
            break

        index = text.rfind("\n", 0, limit)

        if index <= 0:
            index = limit

        parts.append(text[:index])

        text = text[index:].lstrip("\n")

    return parts


def post_pr_comment(
    repository,
    pr_number,
    body,
    token,
):

    url = (
        f"{API}/repos/{repository}/issues/"
        f"{pr_number}/comments"
    )

    response = requests.post(
        url,
        headers=github_headers(token),
        json={"body": body},
        timeout=30,
    )

    if response.status_code not in (200, 201):
        raise RuntimeError(
            "Failed to post GitHub PR comment. "
            f"HTTP {response.status_code}"
        )

    print(
        f"Comment posted to PR #{pr_number}",
        flush=True,
    )


def main():

    if len(sys.argv) != 3 or sys.argv[1] != "--phase":
        raise RuntimeError(
            "Usage: post_plan_comment.py "
            "--phase pending|final"
        )

    phase = sys.argv[2]

    if phase not in ("pending", "final"):
        raise RuntimeError(
            "Invalid phase. Use pending or final."
        )

    repository = required_env("GITHUB_REPOSITORY")
    commit_sha = required_env("COMMIT_SHA")
    target_branch = required_env("TARGET_BRANCH")
    deploy_env = required_env("DEPLOY_ENV")
    token = required_env("GITHUB_TOKEN")

    pr = find_open_pr(
        repository,
        commit_sha,
        target_branch,
        token,
    )

    pr_number = int(pr["number"])

    print(
        f"Found PR #{pr_number}",
        flush=True,
    )

    # Always publish status against the actual PR head SHA.
    head_sha = get_pr_head(
        repository,
        pr_number,
        token,
    )

    if phase == "pending":

        publish_status(
            repository,
            head_sha,
            "pending",
            "Terraform plan is running",
            token,
        )

        return

    plan_exit = int(os.getenv("PLAN_EXIT", "1"))

    plan_text = read_plan()

    summary = extract_summary(plan_text)

    status = (
        "SUCCEEDED"
        if plan_exit == 0
        else "FAILED"
    )

    chunks = split_comment(plan_text)

    for index, chunk in enumerate(chunks, start=1):

        safe_chunk = chunk.replace(
            "```",
            "` ` `",
        )

        body = (
            f"### Terraform PR Plan: {deploy_env}\n\n"
            f"**Status:** {status}\n\n"
            f"**Commit:** `{head_sha}`\n\n"
            f"**{summary}**\n\n"
            f"**Part {index}/{len(chunks)}**\n\n"
            f"```text\n{safe_chunk}\n```"
        )

        post_pr_comment(
            repository,
            pr_number,
            body,
            token,
        )

    # Prevent an older execution from approving a newer PR commit.
    latest_head_sha = get_pr_head(
        repository,
        pr_number,
        token,
    )

    if latest_head_sha != head_sha:
        raise RuntimeError(
            "PR head changed during execution. "
            "Refusing to publish a stale success status."
        )

    if plan_exit == 0:

        publish_status(
            repository,
            head_sha,
            "success",
            "Terraform plan completed successfully",
            token,
        )

    else:

        publish_status(
            repository,
            head_sha,
            "failure",
            "Terraform plan failed",
            token,
        )

        raise RuntimeError(
            "Terraform plan failed."
        )

    print(
        "Terraform PR validation completed successfully.",
        flush=True,
    )


if __name__ == "__main__":
    main()

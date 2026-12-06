# Ref: docs/adr/0001-arquitectura-orquestador-lotes-mas-cli-determinista.md
"""Deterministic pre-task / post-merge gates and end-of-batch summary generator."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from project_manager.inspector import (
    InspectorError,
    collect_git_workspace_status,
    resolve_repo,
    run_cmd,
)
from project_manager.models import (
    BatchSummaryItem,
    BatchSummaryReport,
    GateCheckResult,
    GateStage,
    GitWorkspaceStatus,
    LandResult,
)

_ISSUE_CLOSE_RE = re.compile(
    r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?)\s+#(\d+)",
    re.IGNORECASE,
)
_BRANCH_ISSUE_RE = re.compile(r"(?:^|[/-])issue-(\d+)(?:$|[/-])", re.IGNORECASE)
_N1_MAX_NON_TEST_DOC_FILES = 5
_N1_MAX_NON_TEST_DOC_LINES = 200
_VERIFICATION_HEADING_RE = re.compile(
    r"^#{2,3}\s+Verificaci[oó]n\b.*$",
    re.IGNORECASE | re.MULTILINE,
)
_NEXT_HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_NO_TEST_REASON_RE = re.compile(r"(?im)^\s*(?:[-*]\s*)?`?No-Test-Reason:\s*\S+")
_FEAT_OR_FIX_TITLE_RE = re.compile(
    r"^\s*(?:feat|fix)(?:\([^)]+\))?!?:",
    re.IGNORECASE,
)
_COMMENT_APPROVE_RE = re.compile(r"^\s*##\s+PR Review:\s*`?APPROVE`?", re.IGNORECASE)
_COMMENT_REQUEST_CHANGES_RE = re.compile(
    r"^\s*##\s+PR Review:\s*`?REQUEST_CHANGES`?",
    re.IGNORECASE,
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


class GateError(RuntimeError):
    """Raised when a gate or batch summary command cannot be evaluated."""


def _evaluate_workspace_invariants(git_status: GitWorkspaceStatus) -> tuple[dict[str, bool], list[str]]:
    """Evaluate local `dev` branch, clean working tree, and `origin/dev` sync invariants."""
    checks = {
        "on_dev_branch": git_status.branch == "dev",
        "working_tree_clean": git_status.is_clean,
        "synced_with_origin_dev": git_status.synced_with_origin_dev,
    }
    errors: list[str] = []
    if not checks["on_dev_branch"]:
        errors.append(f"Expected current branch to be 'dev', found '{git_status.branch}'.")
    if not checks["working_tree_clean"]:
        dirty_preview = ", ".join(git_status.dirty_files[:5])
        errors.append(f"Working tree is not clean ({dirty_preview}).")
    if not checks["synced_with_origin_dev"]:
        errors.append(
            f"Local 'dev' ({git_status.head_sha[:7]}) is not synced with "
            f"'origin/dev' ({git_status.origin_dev_sha[:7]})."
        )
    return checks, errors


def run_pre_task_gate(repo_or_path: str, fetch: bool = True) -> GateCheckResult:
    """Validate that the local workspace is clean on `dev` and synced with `origin/dev`."""
    try:
        repo, local_path = resolve_repo(repo_or_path)
    except InspectorError as exc:
        raise GateError(str(exc)) from exc

    if local_path is None:
        raise GateError("pre-task gate requires a local repository path.")

    try:
        git_status = collect_git_workspace_status(local_path, fetch=fetch)
    except InspectorError as exc:
        raise GateError(str(exc)) from exc

    checks, errors = _evaluate_workspace_invariants(git_status)
    return GateCheckResult(
        repo=repo,
        stage=GateStage.PRE_TASK,
        passed=all(checks.values()),
        checks=checks,
        errors=errors,
        details={
            "branch": git_status.branch,
            "head_sha": git_status.head_sha,
            "origin_dev_sha": git_status.origin_dev_sha,
            "dirty_files": git_status.dirty_files,
        },
    )


def _fetch_issue_and_pr_state(repo: str, issue_number: int, pr_number: int) -> tuple[str, str, str]:
    """Fetch upper-cased issue state, PR state, and PR base branch from GitHub."""
    issue_res = run_cmd(
        ["gh", "issue", "view", str(issue_number), "--repo", repo, "--json", "number,state,title,url"]
    )
    pr_res = run_cmd(
        ["gh", "pr", "view", str(pr_number), "--repo", repo, "--json", "number,state,baseRefName,mergedAt,url"]
    )
    issue_data = json.loads(issue_res.stdout)
    pr_data = json.loads(pr_res.stdout)
    issue_state = (issue_data.get("state") or "").upper()
    pr_state = (pr_data.get("state") or "").upper()
    pr_base = pr_data.get("baseRefName") or ""
    return issue_state, pr_state, pr_base


def run_post_merge_gate(
    repo_or_path: str,
    issue_number: int,
    pr_number: int,
    fetch: bool = True,
) -> GateCheckResult:
    """Validate that PR was merged to `dev`, Issue is CLOSED, and local workspace is synced on `dev`."""
    try:
        repo, local_path = resolve_repo(repo_or_path)
    except InspectorError as exc:
        raise GateError(str(exc)) from exc

    if local_path is None:
        raise GateError("post-merge gate requires a local repository path.")

    try:
        git_status = collect_git_workspace_status(local_path, fetch=fetch)
        issue_state, pr_state, pr_base = _fetch_issue_and_pr_state(repo, issue_number, pr_number)
    except InspectorError as exc:
        raise GateError(str(exc)) from exc

    checks, errors = _evaluate_workspace_invariants(git_status)
    checks["issue_closed"] = issue_state == "CLOSED"
    checks["pr_merged_to_dev"] = pr_state == "MERGED" and pr_base == "dev"

    if not checks["issue_closed"]:
        errors.append(f"Issue #{issue_number} is not CLOSED (current state: '{issue_state}').")
    if not checks["pr_merged_to_dev"]:
        errors.append(
            f"PR #{pr_number} is not MERGED into 'dev' (state: '{pr_state}', base: '{pr_base}')."
        )

    return GateCheckResult(
        repo=repo,
        stage=GateStage.POST_MERGE,
        passed=all(checks.values()),
        checks=checks,
        errors=errors,
        details={
            "branch": git_status.branch,
            "head_sha": git_status.head_sha,
            "origin_dev_sha": git_status.origin_dev_sha,
            "issue_number": issue_number,
            "issue_state": issue_state,
            "pr_number": pr_number,
            "pr_state": pr_state,
            "pr_base": pr_base,
        },
    )


def _pr_matches_issue(pr_data: dict[str, Any], issue_number: int) -> bool:
    """Return True if a PR references the given issue number via branch name, title, or body."""
    head_ref = pr_data.get("headRefName") or ""
    for match in _BRANCH_ISSUE_RE.finditer(head_ref):
        if int(match.group(1)) == issue_number:
            return True

    for text in (pr_data.get("body") or "", pr_data.get("title") or ""):
        for match in _ISSUE_CLOSE_RE.finditer(text):
            if int(match.group(1)) == issue_number:
                return True
    return False


def _format_batch_markdown(
    repo: str,
    items: list[BatchSummaryItem],
    all_completed: bool,
    ready_for_release_eval: bool,
    git_status: GitWorkspaceStatus | None,
) -> str:
    """Format a Markdown executive report for the completed batch."""
    lines = [
        f"## Batch Execution Summary — `{repo}`",
        "",
        "| Issue | Título | Estado Issue | PR Asociado | Estado PR | Completado |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for item in items:
        pr_cell = f"#{item.pr_number}" if item.pr_number is not None else "—"
        pr_state_cell = item.pr_state or "—"
        done_cell = "YES" if item.completed else "NO"
        lines.append(
            f"| #{item.issue_number} | {item.issue_title} | `{item.issue_state}` | "
            f"{pr_cell} | `{pr_state_cell}` | **{done_cell}** |"
        )

    lines.append("")
    if git_status is not None:
        lines.append(
            f"- **Workspace Git:** branch `{git_status.branch}`, "
            f"clean=`{git_status.is_clean}`, "
            f"synced_with_origin_dev=`{git_status.synced_with_origin_dev}`"
        )
    lines.append(f"- **Batch Completed:** `{all_completed}`")
    lines.append(f"- **Ready for Release Evaluation (`dev -> main`):** `{ready_for_release_eval}`")
    return "\n".join(lines)


def _collect_summary_item(
    repo: str,
    issue_number: int,
    raw_prs: list[dict[str, Any]],
) -> BatchSummaryItem:
    """Collect a single `BatchSummaryItem` matching an issue to its latest PR."""
    issue_res = run_cmd(
        ["gh", "issue", "view", str(issue_number), "--repo", repo, "--json", "number,title,state,url"]
    )
    issue_data = json.loads(issue_res.stdout)
    issue_state = (issue_data.get("state") or "").upper()

    matching_prs = [pr for pr in raw_prs if _pr_matches_issue(pr, issue_number)]
    matching_prs.sort(
        key=lambda pr: (
            1 if (pr.get("baseRefName") or "") == "dev" else 0,
            1 if (pr.get("state") or "").upper() == "MERGED" else 0,
            int(pr.get("number", 0)),
        ),
        reverse=True,
    )
    matched_pr = matching_prs[0] if matching_prs else None
    pr_number = int(matched_pr["number"]) if matched_pr else None
    pr_state = (matched_pr.get("state") or "").upper() if matched_pr else None
    pr_url = matched_pr.get("url") if matched_pr else None

    return BatchSummaryItem(
        issue_number=int(issue_data["number"]),
        issue_title=issue_data.get("title", "") or "",
        issue_state=issue_state,
        issue_url=issue_data.get("url", "") or "",
        pr_number=pr_number,
        pr_state=pr_state,
        pr_url=pr_url,
        completed=bool(issue_state == "CLOSED" and pr_state == "MERGED"),
    )


def build_batch_summary(
    repo_or_path: str,
    issue_numbers: list[int],
    fetch: bool = True,
) -> BatchSummaryReport:
    """Build the final batch execution summary across all target issues and linked PRs."""
    if not issue_numbers:
        raise GateError("batch-summary requires at least one issue number (--issues).")

    try:
        repo, local_path = resolve_repo(repo_or_path)
        git_status = collect_git_workspace_status(local_path, fetch=fetch) if local_path else None
        prs_res = run_cmd(
            [
                "gh",
                "pr",
                "list",
                "--repo",
                repo,
                "--state",
                "all",
                "--limit",
                "100",
                "--json",
                "number,title,body,state,baseRefName,headRefName,url",
            ],
            check=False,
        )
        raw_prs: list[dict[str, Any]] = (
            json.loads(prs_res.stdout)
            if prs_res.returncode == 0 and prs_res.stdout.strip()
            else []
        )
        items = [_collect_summary_item(repo, num, raw_prs) for num in issue_numbers]
    except InspectorError as exc:
        raise GateError(str(exc)) from exc

    all_completed = all(item.completed for item in items)
    git_ready = (
        bool(
            git_status.branch == "dev"
            and git_status.is_clean
            and git_status.synced_with_origin_dev
        )
        if git_status is not None
        else True
    )
    ready_for_release_eval = bool(all_completed and git_ready)
    markdown = _format_batch_markdown(
        repo=repo,
        items=items,
        all_completed=all_completed,
        ready_for_release_eval=ready_for_release_eval,
        git_status=git_status,
    )

    return BatchSummaryReport(
        repo=repo,
        local_path=str(local_path) if local_path else None,
        git_status=git_status,
        all_completed=all_completed,
        ready_for_release_eval=ready_for_release_eval,
        items=items,
        markdown_summary=markdown,
    )


def _resolve_ephemeral_branch(
    head_ref_name: str | None,
    local_path: Any,
) -> str | None:
    candidates: list[str] = []
    if head_ref_name and head_ref_name.strip():
        candidates.append(head_ref_name.strip())

    head_res = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=local_path, check=False)
    if head_res.returncode == 0:
        current = head_res.stdout.strip()
        if current:
            candidates.append(current)

    for branch in candidates:
        if branch not in {"dev", "main", "HEAD"}:
            return branch
    return None


def _normalize_rel_path(raw_path: str) -> str:
    return raw_path.replace("\\", "/").lstrip("./")


def _is_test_path(path: str) -> bool:
    norm = _normalize_rel_path(path).lower()
    name = norm.rsplit("/", 1)[-1]
    return (
        norm.startswith(("tests/", "test/"))
        or "/tests/" in norm
        or "/test/" in norm
        or name.startswith("test_")
        or name.endswith(
            (
                "_test.py",
                ".test.ts",
                ".test.tsx",
                ".test.js",
                ".test.jsx",
                ".spec.ts",
                ".spec.js",
                "_spec.lua",
            )
        )
    )


def _is_docs_path(path: str) -> bool:
    norm = _normalize_rel_path(path).lower()
    name = norm.rsplit("/", 1)[-1]
    return (
        norm.startswith("docs/")
        or "/docs/" in norm
        or norm.endswith((".md", ".markdown", ".rst", ".txt", ".adoc"))
        or name in {"license", ".gitignore"}
    )


def _has_nonempty_verification_section(body: str) -> bool:
    match = _VERIFICATION_HEADING_RE.search(body)
    if not match:
        return False
    after = body[match.end() :]
    next_heading = _NEXT_HEADING_RE.search(after)
    section = after[: next_heading.start()] if next_heading else after
    cleaned = _HTML_COMMENT_RE.sub("", section).strip()
    return bool(cleaned)


def _is_feat_or_fix_pr(title: str, head_ref: str) -> bool:
    if title.strip():
        return bool(_FEAT_OR_FIX_TITLE_RE.match(title))
    return head_ref.strip().lower().startswith(("feat/", "fix/"))


def _has_approved_review(pr_data: dict[str, Any]) -> bool:
    if str(pr_data.get("reviewDecision") or "").strip().upper() == "APPROVED":
        return True

    latest_reviews = pr_data.get("latestReviews")
    if isinstance(latest_reviews, list):
        for rev in latest_reviews:
            if isinstance(rev, dict) and str(rev.get("state") or "").strip().upper() == "APPROVED":
                return True

    # GitHub blocks self-approval on own PRs, so pr-review publish falls back to COMMENTED.
    approved = False
    reviews = pr_data.get("reviews")
    if isinstance(reviews, list):
        for rev in reviews:
            if not isinstance(rev, dict):
                continue
            state = str(rev.get("state") or "").strip().upper()
            body = str(rev.get("body") or "")
            if state == "APPROVED" or (
                state == "COMMENTED" and _COMMENT_APPROVE_RE.match(body)
            ):
                approved = True
            elif state == "CHANGES_REQUESTED" or (
                state == "COMMENTED" and _COMMENT_REQUEST_CHANGES_RE.match(body)
            ):
                approved = False
    return approved


def _fetch_pr_metadata(
    repo: str,
    pr_number: int,
    local_path: Any,
    steps: dict[str, bool],
    errors: list[str],
) -> dict[str, Any] | None:
    cmd = [
        "gh",
        "pr",
        "view",
        str(pr_number),
        "--repo",
        repo,
        "--json",
        "headRefName,title,body,files,reviews,latestReviews,reviewDecision",
    ]
    res = run_cmd(cmd, cwd=local_path, check=False)
    raw = res.stdout.strip()
    if res.returncode != 0 or not raw:
        detail = res.stderr.strip() or f"exit code {res.returncode}"
        steps["pr_policy_verified"] = False
        errors.append(f"Step 'pr_policy_verified' failed ({' '.join(cmd)}): {detail}")
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        steps["pr_policy_verified"] = False
        errors.append(f"Step 'pr_policy_verified' failed ({' '.join(cmd)}): invalid JSON ({exc}).")
        return None
    if not isinstance(data, dict):
        steps["pr_policy_verified"] = False
        errors.append(
            f"Step 'pr_policy_verified' failed ({' '.join(cmd)}): expected JSON object, got {type(data).__name__}."
        )
        return None
    return data


def _verify_pr_policy(
    pr_number: int,
    pr_data: dict[str, Any],
    local_path: Any,
    steps: dict[str, bool],
    errors: list[str],
) -> bool:
    body = str(pr_data.get("body") or "")
    title = str(pr_data.get("title") or "")
    head_ref = str(pr_data.get("headRefName") or "")
    files_raw = pr_data.get("files")
    files = files_raw if isinstance(files_raw, list) else []

    policy_errors: list[str] = []

    if not _has_nonempty_verification_section(body):
        policy_errors.append(
            f"PR #{pr_number} is missing a non-empty '### Verificación' (or '## Verificación') section in its body."
        )

    non_test_doc_files: list[dict[str, Any]] = []
    touched_tests: list[str] = []
    for entry in files:
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        if not path:
            continue
        if _is_test_path(path):
            touched_tests.append(path)
        elif not _is_docs_path(path):
            non_test_doc_files.append(entry)

    has_tests_dir = (Path(local_path) / "tests").is_dir()
    if (
        _is_feat_or_fix_pr(title, head_ref)
        and has_tests_dir
        and non_test_doc_files
        and not touched_tests
        and not _NO_TEST_REASON_RE.search(body)
    ):
        preview = ", ".join(str(item.get("path") or "") for item in non_test_doc_files[:3])
        policy_errors.append(
            f"PR #{pr_number} modifies source files ({preview}) in a repository with 'tests/' "
            "without touching any test file or declaring 'No-Test-Reason: <motivo>' in the PR body. "
            "Add test coverage or run pr-reviewer first."
        )

    changed_file_count = len(non_test_doc_files)
    changed_lines = sum(
        int(item.get("additions") or 0) + int(item.get("deletions") or 0)
        for item in non_test_doc_files
    )
    if (
        changed_file_count > _N1_MAX_NON_TEST_DOC_FILES
        or changed_lines > _N1_MAX_NON_TEST_DOC_LINES
    ) and not _has_approved_review(pr_data):
        policy_errors.append(
            f"PR #{pr_number} exceeds N1 fast-path threshold ({changed_file_count} files, "
            f"{changed_lines} lines changed excluding tests/docs; limit is "
            f"{_N1_MAX_NON_TEST_DOC_FILES} files / {_N1_MAX_NON_TEST_DOC_LINES} lines) "
            "and has no APPROVED review. Run pr-reviewer first."
        )

    if policy_errors:
        steps["pr_policy_verified"] = False
        errors.extend(policy_errors)
        return False

    steps["pr_policy_verified"] = True
    return True


def _run_land_step(
    cmd: list[str],
    local_path: Any,
    step_name: str,
    steps: dict[str, bool],
    errors: list[str],
) -> bool:
    """Execute a `land` subprocess step, recording pass/fail status and any error."""
    res = run_cmd(cmd, cwd=local_path, check=False)
    if res.returncode == 0:
        steps[step_name] = True
        return True
    detail = res.stderr.strip() or res.stdout.strip() or f"exit code {res.returncode}"
    steps[step_name] = False
    errors.append(f"Step '{step_name}' failed ({' '.join(cmd)}): {detail}")
    return False


def _failed_land_result(
    repo: str,
    local_path: Any,
    issue_number: int,
    pr_number: int,
    steps: dict[str, bool],
    errors: list[str],
) -> LandResult:
    """Build a failed `LandResult` preserving recorded steps and errors."""
    return LandResult(
        repo=repo,
        local_path=str(local_path),
        issue_number=issue_number,
        pr_number=pr_number,
        passed=False,
        steps=steps,
        errors=errors,
    )


def _cleanup_local_branch(
    ephemeral_branch: str | None,
    local_path: Any,
    steps: dict[str, bool],
    errors: list[str],
) -> str | None:
    """Delete local ephemeral branch if present and record `cleaned_local_branch` step."""
    if not ephemeral_branch:
        steps["cleaned_local_branch"] = True
        return None

    ref_check = run_cmd(
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{ephemeral_branch}"],
        cwd=local_path,
        check=False,
    )
    if ref_check.returncode != 0:
        steps["cleaned_local_branch"] = True
        return None

    if _run_land_step(
        ["git", "branch", "-D", ephemeral_branch],
        local_path,
        "cleaned_local_branch",
        steps,
        errors,
    ):
        return ephemeral_branch
    return None


def _handle_empty_pr_checks(
    pr_number: int,
    local_path: Any,
    cmd: list[str],
    steps: dict[str, bool],
    errors: list[str],
) -> bool:
    check_workflow = Path(local_path) / ".github" / "workflows" / "check.yml"
    if check_workflow.is_file():
        steps["ci_checks_passed"] = False
        errors.append(
            f"Step 'ci_checks_passed' failed ({' '.join(cmd)}): "
            f"PR #{pr_number} returned no CI checks, but {check_workflow} exists. "
            "Wait for GitHub Actions to register the check run and retry."
        )
        return False
    steps["ci_checks_passed"] = True
    return True


def _check_pr_checks_once(
    repo: str,
    pr_number: int,
    local_path: Any,
    steps: dict[str, bool],
    errors: list[str],
) -> str:
    """Evaluate PR checks once and return `'passed'`, `'pending'`, or `'failed'`."""
    cmd = ["gh", "pr", "checks", str(pr_number), "--repo", repo, "--json", "name,state,bucket"]
    res = run_cmd(cmd, cwd=local_path, check=False)
    raw = res.stdout.strip()

    if not raw:
        if res.returncode != 0:
            detail = res.stderr.strip() or f"exit code {res.returncode}"
            steps["ci_checks_passed"] = False
            errors.append(f"Step 'ci_checks_passed' failed ({' '.join(cmd)}): {detail}")
            return "failed"
        return "passed" if _handle_empty_pr_checks(pr_number, local_path, cmd, steps, errors) else "pending"

    try:
        checks_data = json.loads(raw)
    except json.JSONDecodeError as exc:
        steps["ci_checks_passed"] = False
        errors.append(f"Step 'ci_checks_passed' failed ({' '.join(cmd)}): invalid JSON ({exc}).")
        return "failed"

    if not isinstance(checks_data, list):
        steps["ci_checks_passed"] = False
        errors.append(
            f"Step 'ci_checks_passed' failed ({' '.join(cmd)}): expected JSON list, got {type(checks_data).__name__}."
        )
        return "failed"

    if not checks_data:
        return "passed" if _handle_empty_pr_checks(pr_number, local_path, cmd, steps, errors) else "pending"

    non_passing: list[str] = []
    has_hard_failure = False
    for item in checks_data:
        if not isinstance(item, dict):
            steps["ci_checks_passed"] = False
            errors.append(
                f"Step 'ci_checks_passed' failed ({' '.join(cmd)}): invalid check entry {item!r}."
            )
            return "failed"
        bucket = str(item.get("bucket") or "").strip().lower()
        if bucket not in {"pass", "skipping"}:
            name = str(item.get("name") or "<unnamed>")
            state = str(item.get("state") or "UNKNOWN")
            non_passing.append(f"{name} (bucket={bucket or 'unknown'}, state={state})")
            if bucket != "pending":
                has_hard_failure = True

    if non_passing:
        steps["ci_checks_passed"] = False
        errors.append(f"PR #{pr_number} has non-passing CI checks: {', '.join(non_passing)}.")
        return "failed" if has_hard_failure else "pending"

    steps["ci_checks_passed"] = True
    return "passed"


def _verify_pr_checks(
    repo: str,
    pr_number: int,
    local_path: Any,
    steps: dict[str, bool],
    errors: list[str],
    *,
    wait: bool = False,
    wait_timeout: int = 90,
    wait_interval: float = 5.0,
) -> bool:
    """Verify PR checks pass, optionally polling until pending/unregistered checks finish."""
    if not wait:
        return _check_pr_checks_once(repo, pr_number, local_path, steps, errors) == "passed"

    deadline = time.monotonic() + wait_timeout
    while True:
        attempt_errors: list[str] = []
        status = _check_pr_checks_once(repo, pr_number, local_path, steps, attempt_errors)
        if status == "passed":
            return True
        if status == "failed":
            errors.extend(attempt_errors)
            return False

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            errors.extend(attempt_errors)
            errors.append(f"Timed out after {wait_timeout}s waiting for PR #{pr_number} CI checks.")
            return False
        time.sleep(min(wait_interval, remaining))


def land_pr(
    repo_or_path: str,
    issue_number: int,
    pr_number: int,
    fetch: bool = False,
    wait: bool = False,
    wait_timeout: int = 90,
    wait_interval: float = 5.0,
) -> LandResult:
    """Verify CI checks, squash-merge PR, close issue, sync local `dev`, clean branch, and verify."""
    if wait_timeout < 0:
        raise GateError(f"Invalid wait_timeout={wait_timeout}; expected >= 0.")
    if wait_interval < 0:
        raise GateError(f"Invalid wait_interval={wait_interval}; expected >= 0.")

    try:
        repo, local_path = resolve_repo(repo_or_path)
    except InspectorError as exc:
        raise GateError(str(exc)) from exc

    if local_path is None:
        raise GateError("land requires a local repository path.")

    steps: dict[str, bool] = {}
    errors: list[str] = []

    pr_data = _fetch_pr_metadata(repo, pr_number, local_path, steps, errors)
    if pr_data is None:
        return _failed_land_result(repo, local_path, issue_number, pr_number, steps, errors)

    head_ref_name = str(pr_data.get("headRefName") or "").strip() or None
    ephemeral_branch = _resolve_ephemeral_branch(head_ref_name, local_path)

    if not _verify_pr_policy(pr_number, pr_data, local_path, steps, errors):
        return _failed_land_result(repo, local_path, issue_number, pr_number, steps, errors)

    if not _verify_pr_checks(
        repo,
        pr_number,
        local_path,
        steps,
        errors,
        wait=wait,
        wait_timeout=wait_timeout,
        wait_interval=wait_interval,
    ):
        return _failed_land_result(repo, local_path, issue_number, pr_number, steps, errors)

    if not _run_land_step(
        ["gh", "pr", "merge", str(pr_number), "--repo", repo, "--squash", "--delete-branch"],
        local_path,
        "pr_merged",
        steps,
        errors,
    ):
        return _failed_land_result(repo, local_path, issue_number, pr_number, steps, errors)

    _run_land_step(
        ["gh", "issue", "close", str(issue_number), "--repo", repo, "--reason", "completed"],
        local_path,
        "issue_closed",
        steps,
        errors,
    )

    if not _run_land_step(["git", "switch", "dev"], local_path, "switched_to_dev", steps, errors):
        return _failed_land_result(repo, local_path, issue_number, pr_number, steps, errors)

    if not _run_land_step(
        ["git", "pull", "--prune", "--ff-only"],
        local_path,
        "pulled_dev",
        steps,
        errors,
    ):
        return _failed_land_result(repo, local_path, issue_number, pr_number, steps, errors)

    deleted_local_branch = _cleanup_local_branch(ephemeral_branch, local_path, steps, errors)

    post_merge_gate = run_post_merge_gate(
        str(local_path),
        issue_number=issue_number,
        pr_number=pr_number,
        fetch=fetch,
    )
    steps["post_merge_verified"] = post_merge_gate.passed
    if not post_merge_gate.passed:
        errors.extend(post_merge_gate.errors)

    passed = all(steps.values()) and post_merge_gate.passed and not errors
    return LandResult(
        repo=repo,
        local_path=str(local_path),
        issue_number=issue_number,
        pr_number=pr_number,
        passed=passed,
        steps=steps,
        deleted_local_branch=deleted_local_branch,
        post_merge_gate=post_merge_gate,
        errors=errors,
    )

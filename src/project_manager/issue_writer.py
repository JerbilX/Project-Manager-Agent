# Ref: docs/adr/0001-arquitectura-orquestador-lotes-mas-cli-determinista.md
# Ref: docs/adr/0002-contrato-batch-spec-y-materializacion-topologica-create-batch.md
"""Shared GitHub Issue header formatting and `gh issue create` helpers."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Sequence

from project_manager.inspector import (
    FENCE_RE,
    InspectorError,
    parse_ceremony_header,
    parse_model_header,
    run_cmd,
)
from project_manager.models import CeremonyLevel, ModelProfile

_ISSUE_URL_NUM_RE = re.compile(r"/issues/(\d+)(?:\b|$)")
_FALLBACK_NUM_RE = re.compile(r"#?(\d+)\b")


def _insert_relative_to_header(
    body: str,
    line_to_insert: str,
    *,
    insert_after_ceremony: bool,
) -> str | None:
    """Insert `line_to_insert` adjacent to the first non-fenced metadata header line."""
    out_lines: list[str] = []
    inserted = False
    in_fence = False
    for line in body.splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
        if not inserted and not in_fence:
            if insert_after_ceremony and parse_ceremony_header(line) is not None:
                out_lines.append(line)
                out_lines.append(line_to_insert)
                inserted = True
                continue
            if not insert_after_ceremony and parse_model_header(line) is not None:
                out_lines.append(line_to_insert)
                out_lines.append(line)
                inserted = True
                continue
        out_lines.append(line)
    return "\n".join(out_lines) if inserted else None


def ensure_issue_metadata_header(
    body: str,
    ceremony: CeremonyLevel,
    model_profile: ModelProfile,
    recommended_model: str,
) -> str:
    """Ensure both `**Ceremony:**` and `**Model:**` headers appear outside code fences."""
    has_ceremony = parse_ceremony_header(body) is not None
    has_model = parse_model_header(body) is not None
    if has_ceremony and has_model:
        return body

    ceremony_line = f"**Ceremony:** {ceremony.value}"
    model_line = f"**Model:** {model_profile.value} ({recommended_model})"

    if has_ceremony and not has_model:
        updated = _insert_relative_to_header(body, model_line, insert_after_ceremony=True)
        if updated is not None:
            return updated

    if has_model and not has_ceremony:
        updated = _insert_relative_to_header(body, ceremony_line, insert_after_ceremony=False)
        if updated is not None:
            return updated

    header = f"{ceremony_line}\n{model_line}"
    return f"{header}\n\n{body}" if body else header


def parse_created_issue_output(output: str, context_id: str) -> tuple[int, str]:
    """Extract `(issue_number, issue_url)` from `gh issue create` stdout."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    last_line = lines[-1] if lines else output.strip()

    url_match = _ISSUE_URL_NUM_RE.search(output)
    if url_match:
        return int(url_match.group(1)), last_line

    fallback_match = _FALLBACK_NUM_RE.search(last_line)
    if fallback_match:
        return int(fallback_match.group(1)), last_line

    raise InspectorError(
        f"Could not parse created issue number from gh output for '{context_id}': {output.strip()}"
    )


def create_github_issue(
    repo: str,
    title: str,
    body: str,
    labels: Sequence[str],
    context_id: str,
    *,
    milestone: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = run_cmd,
) -> tuple[int, str]:
    """Create a GitHub issue via `gh issue create` and return `(issue_number, issue_url)`."""
    cmd = ["gh", "issue", "create", "--repo", repo, "--title", title, "--body", body]
    for label in labels:
        cmd.extend(["--label", label])
    if milestone is not None:
        cmd.extend(["--milestone", milestone])

    proc = runner(cmd)
    return parse_created_issue_output(proc.stdout, context_id)

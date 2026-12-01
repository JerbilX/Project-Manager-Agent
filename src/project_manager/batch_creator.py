# Ref: docs/adr/0001-arquitectura-orquestador-lotes-mas-cli-determinista.md
# Ref: docs/adr/0002-contrato-batch-spec-y-materializacion-topologica-create-batch.md
"""Epic / Idea Mode (`create-batch`): validate `batch_spec.json` and materialize DAG issues."""

from __future__ import annotations

import heapq
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from project_manager.inspector import (
    InspectorError,
    classify_issue,
    parse_ceremony_header,
    parse_model_header,
    plan_batch_execution,
    resolve_issue_model,
    resolve_repo,
    run_cmd,
)
from project_manager.models import (
    BatchCreateItem,
    BatchCreateReport,
    BatchIssue,
    CeremonyLevel,
    ModelProfile,
)

_CONVENTIONAL_TITLE_RE = re.compile(
    r"^(?:feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
    r"(?:\([A-Za-z0-9_./-]+\))?!?: \S.*$"
)
_REQUIRED_N2_HEADINGS: tuple[str, ...] = (
    "### Contexto / Problema",
    "### Objetivos Técnicos",
    "### Criterios de Aceptación",
)
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_ISSUE_URL_NUM_RE = re.compile(r"/issues/(\d+)(?:\b|$)")
_FALLBACK_NUM_RE = re.compile(r"#?(\d+)\b")


class BatchCreateError(RuntimeError):
    """Raised when a `batch_spec.json` payload is invalid or GitHub issue creation fails."""


@dataclass(slots=True)
class _ValidatedSpecItem:
    """Internal validated representation of a single item in `batch_spec.json`."""

    spec_index: int
    key: str
    title: str
    ceremony: CeremonyLevel
    body: str
    labels: list[str]
    depends_on_keys: list[str]


def _require_non_empty_str(value: Any, field_name: str, context: str) -> str:
    """Validate that `value` is a non-empty string after stripping."""
    if not isinstance(value, str) or not value.strip():
        raise BatchCreateError(f"Invalid or missing '{field_name}' in {context}: expected non-empty string.")
    return value.strip()


def _validate_str_list(
    value: Any,
    field_name: str,
    context: str,
    *,
    reject_blank_entries: bool,
) -> list[str]:
    """Validate an optional list of strings, deduplicating while preserving order."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise BatchCreateError(f"Invalid '{field_name}' in {context}: expected a list of strings.")

    result: list[str] = []
    seen: set[str] = set()
    for entry in value:
        if not isinstance(entry, str):
            raise BatchCreateError(f"Invalid '{field_name}' entry in {context}: expected string.")
        cleaned = entry.strip()
        if not cleaned:
            if reject_blank_entries:
                raise BatchCreateError(f"Invalid empty entry in '{field_name}' for {context}.")
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _validate_conventional_title(raw_title: Any, key: str) -> str:
    """Validate a single-line Conventional Commits issue title."""
    title = _require_non_empty_str(raw_title, "title", f"item '{key}'")
    if "\n" in title or "\r" in title or not _CONVENTIONAL_TITLE_RE.match(title):
        raise BatchCreateError(
            f"Invalid Conventional Commits title in item '{key}': '{title}' "
            "(expected '<type>[optional (scope)][!]: <description>')."
        )
    return title


def _validate_ceremony(raw_ceremony: Any, key: str) -> CeremonyLevel:
    """Validate that `ceremony` is `'N1'` or `'N2'`."""
    if not isinstance(raw_ceremony, str):
        raise BatchCreateError(f"Invalid 'ceremony' in item '{key}': expected 'N1' or 'N2'.")
    normalized = raw_ceremony.strip().upper()
    if normalized not in {CeremonyLevel.N1.value, CeremonyLevel.N2.value}:
        raise BatchCreateError(
            f"Invalid 'ceremony' '{raw_ceremony}' in item '{key}': expected 'N1' or 'N2'."
        )
    return CeremonyLevel(normalized)


def _validate_n2_headings(body: str, key: str) -> None:
    """Require exact `issue-driven-workflow` N2 section headings outside code fences."""
    non_fenced_lines: set[str] = set()
    in_fence = False
    for line in body.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            non_fenced_lines.add(line.strip())

    missing = [heading for heading in _REQUIRED_N2_HEADINGS if heading not in non_fenced_lines]
    if missing:
        joined = ", ".join(f"'{h}'" for h in missing)
        raise BatchCreateError(
            f"N2 item '{key}' is missing required markdown section(s): {joined}."
        )


def _parse_spec_item(raw_item: Any, idx: int, seen_keys: set[str]) -> _ValidatedSpecItem:
    """Validate a single raw dictionary item from `batch_spec.json`."""
    if not isinstance(raw_item, dict):
        raise BatchCreateError(f"Batch spec item at index {idx} must be a JSON object.")

    key = _require_non_empty_str(raw_item.get("key"), "key", f"index {idx}")
    if key in seen_keys:
        raise BatchCreateError(f"Duplicate issue key '{key}' in batch spec.")
    seen_keys.add(key)

    title = _validate_conventional_title(raw_item.get("title"), key)
    ceremony = _validate_ceremony(raw_item.get("ceremony"), key)
    body = _require_non_empty_str(raw_item.get("body"), "body", f"item '{key}'")

    explicit_body_ceremony = parse_ceremony_header(body)
    if explicit_body_ceremony is not None and explicit_body_ceremony != ceremony:
        raise BatchCreateError(
            f"Conflicting ceremony in item '{key}': spec declares '{ceremony.value}' "
            f"but body header declares '{explicit_body_ceremony.value}'."
        )

    if ceremony == CeremonyLevel.N2:
        _validate_n2_headings(body, key)

    labels = _validate_str_list(
        raw_item.get("labels"),
        "labels",
        f"item '{key}'",
        reject_blank_entries=False,
    )
    depends_on_keys = _validate_str_list(
        raw_item.get("depends_on_keys"),
        "depends_on_keys",
        f"item '{key}'",
        reject_blank_entries=True,
    )

    return _ValidatedSpecItem(
        spec_index=idx,
        key=key,
        title=title,
        ceremony=ceremony,
        body=body,
        labels=labels,
        depends_on_keys=depends_on_keys,
    )


def _find_cycle_keys(deps_graph: dict[str, list[str]]) -> list[str]:
    """Extract keys participating in strongly connected dependency cycles."""
    index = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    cycle_keys: list[str] = []

    def strongconnect(node: str) -> None:
        nonlocal index
        indices[node] = index
        lowlink[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)

        for dep in deps_graph.get(node, []):
            if dep not in indices:
                strongconnect(dep)
                lowlink[node] = min(lowlink[node], lowlink[dep])
            elif dep in on_stack:
                lowlink[node] = min(lowlink[node], indices[dep])

        if lowlink[node] == indices[node]:
            scc: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                scc.append(member)
                if member == node:
                    break
            if len(scc) > 1 or (len(scc) == 1 and scc[0] in deps_graph.get(scc[0], [])):
                cycle_keys.extend(reversed(scc))

    for key in deps_graph:
        if key not in indices:
            strongconnect(key)
    return cycle_keys


def _topological_sort_spec_items(items: list[_ValidatedSpecItem]) -> list[_ValidatedSpecItem]:
    """Validate `depends_on_keys` DAG invariants and sort items topologically (Kahn's algorithm)."""
    by_key = {item.key: item for item in items}
    in_degree: dict[str, int] = {}
    dependents: dict[str, list[str]] = {}
    deps_graph: dict[str, list[str]] = {}

    for item in items:
        for dep_key in item.depends_on_keys:
            if dep_key == item.key:
                raise BatchCreateError(
                    f"Self-dependency detected in item '{item.key}' ('depends_on_keys' contains '{dep_key}')."
                )
            if dep_key not in by_key:
                raise BatchCreateError(
                    f"Item '{item.key}' depends on unknown key '{dep_key}'."
                )
        deps_graph[item.key] = list(item.depends_on_keys)
        in_degree[item.key] = len(item.depends_on_keys)
        for dep_key in item.depends_on_keys:
            dependents.setdefault(dep_key, []).append(item.key)

    heap: list[tuple[int, str]] = [
        (item.spec_index, item.key) for item in items if in_degree[item.key] == 0
    ]
    heapq.heapify(heap)

    ordered: list[_ValidatedSpecItem] = []
    while heap:
        _, current_key = heapq.heappop(heap)
        ordered.append(by_key[current_key])
        for child_key in dependents.get(current_key, []):
            in_degree[child_key] -= 1
            if in_degree[child_key] == 0:
                heapq.heappush(heap, (by_key[child_key].spec_index, child_key))

    if len(ordered) != len(items):
        cycle_nodes = _find_cycle_keys(deps_graph)
        seen: set[str] = set()
        unique_cycle = [k for k in cycle_nodes if not (k in seen or seen.add(k))]  # type: ignore[func-returns-value]
        raise BatchCreateError(
            f"Dependency cycle detected in batch spec involving keys: {', '.join(unique_cycle)}."
        )

    return ordered


def load_and_validate_batch_spec(spec_path: str | Path) -> tuple[str, list[_ValidatedSpecItem]]:
    """Load, validate, and topologically order a `batch_spec.json` file."""
    path = Path(spec_path).expanduser()
    if not path.is_file():
        raise BatchCreateError(f"Batch spec file not found: {spec_path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BatchCreateError(f"Could not read batch spec '{spec_path}': {exc}") from exc

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise BatchCreateError(f"Invalid JSON in batch spec '{spec_path}': {exc}") from exc

    epic = ""
    if isinstance(payload, dict):
        raw_epic = payload.get("epic", payload.get("summary", ""))
        if raw_epic is not None and not isinstance(raw_epic, str):
            raise BatchCreateError("Invalid 'epic' field in batch spec: expected string.")
        epic = (raw_epic or "").strip()
        raw_issues = payload.get("issues")
        if not isinstance(raw_issues, list):
            raise BatchCreateError("Batch spec object must contain an 'issues' list.")
    elif isinstance(payload, list):
        raw_issues = payload
    else:
        raise BatchCreateError("Batch spec root must be a JSON object with 'issues' or a JSON list.")

    if not raw_issues:
        raise BatchCreateError("Batch spec must contain at least one issue item.")

    seen_keys: set[str] = set()
    parsed_items = [_parse_spec_item(raw_item, idx, seen_keys) for idx, raw_item in enumerate(raw_issues)]
    ordered_items = _topological_sort_spec_items(parsed_items)
    return epic, ordered_items


def _ensure_metadata_headers(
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
        out_lines: list[str] = []
        inserted = False
        in_fence = False
        for line in body.splitlines():
            if _FENCE_RE.match(line):
                in_fence = not in_fence
            out_lines.append(line)
            if not inserted and not in_fence and parse_ceremony_header(line) is not None:
                out_lines.append(model_line)
                inserted = True
        if inserted:
            return "\n".join(out_lines)

    if has_model and not has_ceremony:
        out_lines = []
        inserted = False
        in_fence = False
        for line in body.splitlines():
            if _FENCE_RE.match(line):
                in_fence = not in_fence
            if not inserted and not in_fence and parse_model_header(line) is not None:
                out_lines.append(ceremony_line)
                inserted = True
            out_lines.append(line)
        if inserted:
            return "\n".join(out_lines)

    return f"{ceremony_line}\n{model_line}\n\n{body}"


def _render_issue_body(enriched_body: str, dep_tokens: list[str]) -> str:
    """Prepend `Depends on #<token>` headers for dependent issues without duplicating lines."""
    dep_lines = [
        f"Depends on #{token}"
        for token in dep_tokens
        if f"Depends on #{token}" not in enriched_body
    ]
    if not dep_lines:
        return enriched_body
    dep_header = "\n".join(dep_lines)
    return f"{dep_header}\n\n{enriched_body}"


def _parse_created_issue_output(output: str, key: str) -> tuple[int, str]:
    """Extract `(issue_number, issue_url)` from `gh issue create` stdout."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    last_line = lines[-1] if lines else output.strip()

    url_match = _ISSUE_URL_NUM_RE.search(output)
    if url_match:
        return int(url_match.group(1)), last_line

    fallback_match = _FALLBACK_NUM_RE.search(last_line)
    if fallback_match:
        return int(fallback_match.group(1)), last_line

    raise BatchCreateError(
        f"Could not parse created issue number from gh output for '{key}': {output.strip()}"
    )


def _create_github_issue(
    repo: str,
    title: str,
    rendered_body: str,
    labels: list[str],
    key: str,
) -> tuple[int, str]:
    """Create a GitHub issue via `gh issue create` and return `(issue_number, issue_url)`."""
    cmd = ["gh", "issue", "create", "--repo", repo, "--title", title, "--body", rendered_body]
    for label in labels:
        cmd.extend(["--label", label])

    try:
        proc = run_cmd(cmd)
    except InspectorError as exc:
        raise BatchCreateError(f"Failed to create GitHub issue for '{key}': {exc}") from exc

    return _parse_created_issue_output(proc.stdout, key)


def _detect_key_file_collisions(items: list[BatchCreateItem]) -> dict[str, list[str]]:
    """Return file paths referenced by 2 or more spec items mapped to their keys."""
    file_to_keys: dict[str, list[str]] = {}
    for item in items:
        for path in item.referenced_files:
            bucket = file_to_keys.setdefault(path, [])
            if item.key not in bucket:
                bucket.append(item.key)
    return {path: keys for path, keys in sorted(file_to_keys.items()) if len(keys) >= 2}


def _to_batch_issue(item: BatchCreateItem, issue_num: int) -> BatchIssue:
    """Convert a created `BatchCreateItem` into a `BatchIssue` for execution planning."""
    return BatchIssue(
        number=issue_num,
        title=item.title,
        body=item.rendered_body,
        state="OPEN",
        url=item.issue_url,
        labels=item.labels,
        suggested_ceremony=item.ceremony,
        requires_adr_review=item.requires_adr_review,
        model_profile=item.model_profile,
        recommended_model=item.recommended_model,
        referenced_files=item.referenced_files,
        depends_on_issues=item.depends_on_issues,
    )


def _materialize_item(
    repo: str,
    spec: _ValidatedSpecItem,
    confirm: bool,
    key_to_issue_number: dict[str, int],
) -> tuple[BatchCreateItem, BatchIssue | None]:
    """Build preview or create GitHub issue for a single topologically ordered spec item."""
    _, requires_adr, referenced_files, external_deps = classify_issue(
        0, spec.title, spec.body, spec.labels
    )
    model_profile, recommended_model = resolve_issue_model(
        spec.body, spec.ceremony, requires_adr
    )
    enriched_body = _ensure_metadata_headers(
        spec.body, spec.ceremony, model_profile, recommended_model
    )

    if not confirm:
        rendered_body = _render_issue_body(enriched_body, [f"<{dep}>" for dep in spec.depends_on_keys])
        item = BatchCreateItem(
            key=spec.key,
            title=spec.title,
            ceremony=spec.ceremony,
            body=spec.body,
            rendered_body=rendered_body,
            labels=spec.labels,
            depends_on_keys=spec.depends_on_keys,
            depends_on_issues=external_deps,
            requires_adr_review=requires_adr,
            model_profile=model_profile,
            recommended_model=recommended_model,
            referenced_files=referenced_files,
            status="dry-run",
        )
        return item, None

    resolved_deps = [key_to_issue_number[dep] for dep in spec.depends_on_keys]
    rendered_body = _render_issue_body(enriched_body, [str(num) for num in resolved_deps])
    issue_num, issue_url = _create_github_issue(repo, spec.title, rendered_body, spec.labels, spec.key)
    key_to_issue_number[spec.key] = issue_num
    combined_deps = resolved_deps + [
        ext for ext in external_deps if ext != issue_num and ext not in resolved_deps
    ]

    item = BatchCreateItem(
        key=spec.key,
        title=spec.title,
        ceremony=spec.ceremony,
        body=spec.body,
        rendered_body=rendered_body,
        labels=spec.labels,
        depends_on_keys=spec.depends_on_keys,
        depends_on_issues=combined_deps,
        requires_adr_review=requires_adr,
        model_profile=model_profile,
        recommended_model=recommended_model,
        referenced_files=referenced_files,
        status="created",
        issue_number=issue_num,
        issue_url=issue_url,
    )
    return item, _to_batch_issue(item, issue_num)


def create_batch_from_spec(
    repo_or_path: str,
    spec_path: str | Path,
    confirm: bool = False,
) -> BatchCreateReport:
    """Validate an Epic `batch_spec.json` and preview (`--dry-run`) or materialize (`--confirm`)."""
    epic, ordered_specs = load_and_validate_batch_spec(spec_path)
    try:
        repo, _ = resolve_repo(repo_or_path)
    except InspectorError as exc:
        raise BatchCreateError(str(exc)) from exc

    items: list[BatchCreateItem] = []
    created_batch_issues: list[BatchIssue] = []
    key_to_issue_number: dict[str, int] = {}

    for spec in ordered_specs:
        item, batch_issue = _materialize_item(repo, spec, confirm, key_to_issue_number)
        items.append(item)
        if batch_issue is not None:
            created_batch_issues.append(batch_issue)

    plan = plan_batch_execution(created_batch_issues) if created_batch_issues else None
    created_numbers = [
        item.issue_number for item in items if item.issue_number is not None
    ]

    return BatchCreateReport(
        repo=repo,
        spec_path=str(Path(spec_path)),
        dry_run=not confirm,
        epic=epic,
        total_issues=len(items),
        topological_order=[item.key for item in items],
        adr_review_keys=[item.key for item in items if item.requires_adr_review],
        file_collision_keys=_detect_key_file_collisions(items),
        items=items,
        key_to_issue_number=key_to_issue_number,
        created_issue_numbers=created_numbers,
        recommended_order=plan.recommended_order if plan else [],
        adr_review_issues=plan.adr_review_issues if plan else [],
        file_collisions=plan.file_collisions if plan else {},
    )

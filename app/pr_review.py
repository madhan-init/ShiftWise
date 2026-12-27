from __future__ import annotations

import re
from dataclasses import dataclass, field

HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
PROP_KEY_RE = re.compile(r"\b([a-z][a-z0-9-]*(?:\.[a-z0-9-]+)+)\b")
IMPORT_RE = re.compile(r"\b((?:javax|jakarta|org\.springframework)\.[A-Za-z0-9_.*]+)")


@dataclass
class PRFileChange:
    """Represents changed lines extracted from a single file in a unified git diff."""

    file: str
    added_lines: list[tuple[int, str]] = field(default_factory=list)
    removed_lines: list[str] = field(default_factory=list)


def parse_pr_diff(diff_text: str) -> list[PRFileChange]:
    """Parse unified git diff text into per-file added/removed lines with target line numbers."""
    changes: list[PRFileChange] = []
    current: PRFileChange | None = None
    new_line_no = 0

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            parts = raw_line.split()
            b_path = parts[3][2:] if len(parts) >= 4 and parts[3].startswith("b/") else parts[-1]
            current = PRFileChange(file=b_path)
            changes.append(current)
            new_line_no = 0
            continue

        if raw_line.startswith("+++ "):
            target = raw_line[4:].strip()
            if target != "/dev/null":
                clean_path = target[2:] if target.startswith("b/") else target
                if current is None or (current.file != clean_path and current.added_lines == [] and current.removed_lines == []):
                    if current is None:
                        current = PRFileChange(file=clean_path)
                        changes.append(current)
                    else:
                        current.file = clean_path
            continue

        if raw_line.startswith("--- ") or raw_line.startswith("index "):
            continue

        hunk_match = HUNK_HEADER_RE.match(raw_line)
        if hunk_match:
            new_line_no = int(hunk_match.group(1))
            if current is None:
                current = PRFileChange(file="patch")
                changes.append(current)
            continue

        if current is None:
            continue

        if raw_line.startswith("+"):
            current.added_lines.append((new_line_no, raw_line[1:]))
            new_line_no += 1
        elif raw_line.startswith("-"):
            current.removed_lines.append(raw_line[1:])
        elif raw_line.startswith(" "):
            new_line_no += 1

    return changes


def build_diff_search_query(changes: list[PRFileChange], raw_diff: str) -> str:
    """Build a focused retrieval query from changed filenames, property keys, and imports."""
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            tokens.append(cleaned)

    for ch in changes:
        _add(ch.file)
        for _ln, line in ch.added_lines:
            for match in PROP_KEY_RE.findall(line):
                _add(match)
            for imp in IMPORT_RE.findall(line):
                _add(imp)

    if tokens:
        return " ".join(tokens[:25])
    return raw_diff[:400].strip()

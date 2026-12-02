from __future__ import annotations

import argparse
import base64
import json
import mimetypes
from pathlib import Path


def markdown_cell(source: str, attachments: dict | None = None) -> dict:
    cell = {
        "cell_type": "markdown",
        "metadata": {},
        "source": source.splitlines(keepends=True),
    }
    if attachments:
        cell["attachments"] = attachments
    return cell


def code_cell(source: str, scenario_id: str) -> dict:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {
            "tags": ["failure-source", scenario_id],
        },
        "outputs": [],
        "source": source.splitlines(keepends=True),
    }


def find_source(workspace: Path, result: dict) -> Path | None:
    direct = Path(result.get("path", ""))
    if direct.is_file():
        return direct

    matches = list((workspace / "src").rglob(result["file"]))
    return matches[0] if matches else None


def source_excerpt(path: Path | None, target_line: int) -> str:
    if path is None:
        return "# Source file unavailable\n"

    lines = path.read_text(encoding="utf-8").splitlines()
    start = max(0, target_line - 5)
    end = min(len(lines), target_line + 5)
    excerpt = lines[start:end]
    return "\n".join(excerpt) + "\n"


def find_screenshot(screenshots: Path, scenario_id: str) -> Path | None:
    for extension in (".png", ".jpg", ".jpeg", ".webp"):
        candidate = screenshots / f"{scenario_id}{extension}"
        if candidate.is_file():
            return candidate
    return None


def image_cell(screenshot: Path | None, scenario_id: str) -> dict:
    if screenshot is None:
        return markdown_cell(
            "> **Screenshot pending.** Reproduce this failure in the VS Code "
            f"UI and save the image as `{scenario_id}.png` in the screenshots "
            "directory, then regenerate the notebook.\n"
        )

    mime_type = mimetypes.guess_type(screenshot.name)[0] or "image/png"
    encoded = base64.b64encode(screenshot.read_bytes()).decode("ascii")
    return markdown_cell(
        f"![Failure screenshot](attachment:{screenshot.name})\n",
        {screenshot.name: {mime_type: encoded}},
    )


def failure_cells(
    result: dict,
    workspace: Path,
    screenshots: Path,
) -> list[dict]:
    evidence = result.get("evidence") or []
    observed = "\n".join(f"- `{item}`" for item in evidence[:20])
    if not observed:
        observed = "- No provider evidence was returned."

    error = result.get("error")
    if error:
        observed += f"\n\n**Error:**\n\n```text\n{error}\n```"

    metadata = (
        f"## {result['id']}: {result['scenario']}\n\n"
        f"- **Status:** `{result['status']}`\n"
        f"- **Provider:** `{result.get('kind', 'unknown')}`\n"
        f"- **Target:** {result.get('target', '')}\n"
        f"- **Expected:** {result.get('expect', '')}\n"
        f"- **Verification:** {result.get('verify', '')}\n"
        f"- **Observed provider evidence:**\n{observed}\n"
    )
    source_path = find_source(workspace, result)
    excerpt = source_excerpt(source_path, int(result.get("target_line", 1)))
    screenshot = find_screenshot(screenshots, result["id"])

    return [
        markdown_cell(metadata),
        code_cell(excerpt, result["id"]),
        image_cell(screenshot, result["id"]),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a portable notebook for Pylance scenario failures."
    )
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--screenshots", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--id",
        action="append",
        dest="scenario_ids",
        help="Include only this scenario ID. May be repeated.",
    )
    args = parser.parse_args()

    payload = json.loads(args.results.read_text(encoding="utf-8"))
    selected_ids = set(args.scenario_ids or [])
    failures = [
        result
        for result in payload["results"]
        if result["status"] in {"fail", "error"}
        and (not selected_ids or result["id"] in selected_ids)
    ]

    cells = [
        markdown_cell(
            "# Pylance Codespaces Failure Notebook\n\n"
            f"- **Run started:** {payload.get('started_at')}\n"
            f"- **Run completed:** {payload.get('completed_at')}\n"
            f"- **VS Code:** {payload.get('vscode_version')}\n"
            f"- **Pylance:** {payload.get('extension_version')}\n"
            f"- **Included failures:** {len(failures)}\n"
        )
    ]
    for result in failures:
        cells.extend(
            failure_cells(result, args.workspace, args.screenshots)
        )

    notebook = {
        "cells": cells,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {
                "name": "python",
                "version": "3",
            },
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(notebook, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

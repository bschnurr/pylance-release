from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


DIRECTIVE_RE = re.compile(
    r"^\s*#\s*"
    r"(ENV|DEPS|HOST|TIER|VERIFY-MODE|SCENARIO|TARGET|TRIGGER|"
    r"EXPECT(?:-PRECONDITION)?|VERIFY|RECOVER):\s*(.*)$"
)
BACKTICK_RE = re.compile(r"`([^`]+)`")
METADATA_KEYS = {"env", "deps", "host", "tier", "verify_mode"}
DEFAULT_HOST = "visualstudio"
DEFAULT_TIER = "full"
DEFAULT_VERIFY_MODE = "accessible"
CACHE_VERSION = 2


@dataclass
class Scenario:
    id: str
    file: str
    path: str
    scenario_line: int
    scenario: str
    target: str = ""
    trigger: str = ""
    expect: str = ""
    expect_precondition: str = ""
    verify: str = ""
    recover: str = ""
    env: str = ""
    deps: str = ""
    host: str = DEFAULT_HOST
    tier: str = DEFAULT_TIER
    verify_mode: str = DEFAULT_VERIFY_MODE
    target_line: int = 0
    target_source: str = ""
    target_resolution: str = "unresolved"


def _normalize_key(value: str) -> str:
    return value.lower().replace("-", "_")


def _whole_token_match(candidate: str, text: str) -> bool:
    if re.fullmatch(r"\w+", candidate):
        return bool(re.search(rf"(?<!\w){re.escape(candidate)}(?!\w)", text))
    return candidate in text


def _candidate_targets(target: str) -> list[str]:
    values: list[str] = []
    for candidate in BACKTICK_RE.findall(target):
        for normalized in (
            candidate,
            candidate.strip(),
            candidate.replace("\\`", "`"),
        ):
            if normalized and normalized not in values:
                values.append(normalized)
    return values


def _resolve_target(
    lines: list[str], scenario_line: int, target: str
) -> tuple[int, str, str]:
    start = scenario_line
    candidates = _candidate_targets(target)
    matches: list[tuple[int, str]] = []

    for index in range(start, min(len(lines), start + 100)):
        text = lines[index]
        directive = DIRECTIVE_RE.match(text)
        if directive and directive.group(1) == "SCENARIO":
            break
        if directive:
            continue
        if any(_whole_token_match(candidate, text) for candidate in candidates):
            matches.append((index + 1, text.rstrip("\r\n")))

    if matches:
        line, source = matches[0]
        resolution = "exact" if len(matches) == 1 else f"first-of-{len(matches)}"
        return line, source, resolution

    for index in range(start, min(len(lines), start + 30)):
        text = lines[index]
        directive = DIRECTIVE_RE.match(text)
        if directive and directive.group(1) == "SCENARIO":
            break
        stripped = text.strip()
        if stripped and not stripped.startswith("#"):
            return index + 1, text.rstrip("\r\n"), "fallback-next-code"

    return scenario_line, "", "unresolved"


def parse_file(path: Path) -> list[Scenario]:
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    raw_scenarios: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    file_defaults: dict[str, str] = {}

    for index, line in enumerate(lines):
        match = DIRECTIVE_RE.match(line)
        if not match:
            continue

        raw_key, value = match.groups()
        key = _normalize_key(raw_key)
        if key == "scenario":
            if current is not None:
                raw_scenarios.append(current)
            current = {
                "file": path.name,
                "path": str(path),
                "scenario_line": index + 1,
                "scenario": value,
                **file_defaults,
            }
            continue

        if current is None:
            if key in METADATA_KEYS:
                file_defaults[key] = value
            continue

        current[key] = value

    if current is not None:
        raw_scenarios.append(current)

    scenarios: list[Scenario] = []
    for sequence, raw in enumerate(raw_scenarios, start=1):
        target_line, target_source, resolution = _resolve_target(
            lines,
            int(raw["scenario_line"]),
            str(raw.get("target", "")),
        )
        scenarios.append(
            Scenario(
                id=f"{path.name}-{sequence:03d}",
                file=path.name,
                path=str(path),
                scenario_line=int(raw["scenario_line"]),
                scenario=str(raw["scenario"]),
                target=str(raw.get("target", "")),
                trigger=str(raw.get("trigger", "")),
                expect=str(raw.get("expect", "")),
                expect_precondition=str(raw.get("expect_precondition", "")),
                verify=str(raw.get("verify", "")),
                recover=str(raw.get("recover", "")),
                env=str(raw.get("env", "")),
                deps=str(raw.get("deps", "")),
                host=str(raw.get("host", DEFAULT_HOST)).lower(),
                tier=str(raw.get("tier", DEFAULT_TIER)).lower(),
                verify_mode=str(
                    raw.get("verify_mode", DEFAULT_VERIFY_MODE)
                ).lower(),
                target_line=target_line,
                target_source=target_source,
                target_resolution=resolution,
            )
        )
    return scenarios


def source_hash(src: Path) -> str:
    digest = hashlib.sha256()
    digest.update(f"cache-version:{CACHE_VERSION}\n".encode())
    for path in sorted(src.glob("*.py"), key=lambda value: value.name.lower()):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def default_cache_dir() -> Path:
    return Path.home() / ".pylance-visual-studio-ui-runner" / "cache"


def load_manifest(
    workspace: Path,
    cache_dir: Path | None = None,
    force: bool = False,
) -> tuple[list[Scenario], bool, Path]:
    src = workspace / "src"
    if not src.is_dir():
        raise FileNotFoundError(f"Scenario source directory not found: {src}")

    digest = source_hash(src)
    cache_root = cache_dir or default_cache_dir()
    cache_root.mkdir(parents=True, exist_ok=True)
    cache_path = cache_root / f"{digest}.json"

    if cache_path.exists() and not force:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        scenarios = [Scenario(**item) for item in payload["scenarios"]]
        return scenarios, True, cache_path

    scenarios: list[Scenario] = []
    for path in sorted(src.glob("*.py"), key=lambda value: value.name.lower()):
        scenarios.extend(parse_file(path))

    payload = {
        "cache_version": CACHE_VERSION,
        "source_hash": digest,
        "workspace": str(workspace),
        "scenarios": [asdict(item) for item in scenarios],
    }
    cache_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return scenarios, False, cache_path


def load_profiles(path: Path) -> dict[str, list[str]]:
    return json.loads(path.read_text(encoding="utf-8"))


def select_scenarios(
    scenarios: Iterable[Scenario],
    profile: str,
    profiles: dict[str, list[str]],
    include_interactive: bool = False,
    explicit_ids: set[str] | None = None,
) -> list[Scenario]:
    values = list(scenarios)
    available_ids = {item.id for item in values}
    if explicit_ids:
        missing = explicit_ids - available_ids
        if missing:
            raise ValueError(
                "Unknown scenario IDs: " + ", ".join(sorted(missing))
            )
        selected = [item for item in values if item.id in explicit_ids]
    elif profile == "full":
        selected = values
    else:
        profile_ids = set(profiles[profile])
        missing = profile_ids - available_ids
        if missing:
            raise ValueError(
                f"Profile {profile!r} contains unknown scenario IDs: "
                + ", ".join(sorted(missing))
            )
        selected = [item for item in values if item.id in profile_ids]

    if not include_interactive and profile != "interactive":
        selected = [
            item for item in selected if item.file != "interactive_window.py"
        ]
    return selected


def manifest_diagnostics(scenarios: Iterable[Scenario]) -> dict[str, list[str]]:
    values = list(scenarios)
    return {
        "unresolved": [
            item.id for item in values if item.target_resolution == "unresolved"
        ],
        "fallback": [
            item.id
            for item in values
            if item.target_resolution == "fallback-next-code"
        ],
        "ambiguous": [
            item.id
            for item in values
            if item.target_resolution.startswith("first-of-")
        ],
        "missing_trigger": [item.id for item in values if not item.trigger],
    }

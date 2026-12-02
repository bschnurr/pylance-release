from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import pythoncom
import win32con
import win32gui
import win32process
import win32ui
from PIL import Image
from pywinauto import Desktop, mouse

from scenarios import (
    Scenario,
    load_manifest,
    load_profiles,
    manifest_diagnostics,
    select_scenarios,
)


RUNNER_DIR = Path(__file__).resolve().parent
PROFILES_PATH = RUNNER_DIR / "profiles.json"
POWERSHELL = Path(
    os.environ.get(
        "SystemRoot",
        r"C:\Windows",
    )
) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
BACKTICK_RE = re.compile(r"`([^`]+)`")


class DteServer:
    def __init__(self, process_id: int, dte_version: str) -> None:
        self.process = subprocess.Popen(
            [
                str(POWERSHELL),
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(RUNNER_DIR / "dte_server.ps1"),
                "-ProcessId",
                str(process_id),
                "-DteVersion",
                dte_version,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )

    def request(self, **request: object) -> dict:
        if self.process.stdin is None or self.process.stdout is None:
            raise RuntimeError("DTE server pipes are unavailable.")
        self.process.stdin.write(json.dumps(request, ensure_ascii=True) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            error = (
                self.process.stderr.read()
                if self.process.stderr is not None
                else ""
            )
            raise RuntimeError(f"DTE server stopped unexpectedly: {error}")
        return json.loads(line)

    def close(self) -> None:
        if self.process.poll() is None:
            try:
                self.request(action="stop")
            except Exception:
                self.process.terminate()
        self.process.wait(timeout=10)


def find_visual_studio(
    process_id: int | None,
    title_contains: str,
) -> tuple[int, int, str]:
    candidates: list[tuple[int, int, str]] = []

    def visit(handle: int, _: object) -> bool:
        if not win32gui.IsWindowVisible(handle):
            return True
        title = win32gui.GetWindowText(handle)
        if "Microsoft Visual Studio" not in title:
            return True
        _, pid = win32process.GetWindowThreadProcessId(handle)
        if process_id is not None and pid != process_id:
            return True
        if title_contains and title_contains.lower() not in title.lower():
            return True
        candidates.append((pid, handle, title))
        return True

    win32gui.EnumWindows(visit, None)
    if not candidates:
        criteria = f"PID {process_id}" if process_id else repr(title_contains)
        raise RuntimeError(f"No matching Visual Studio window found for {criteria}.")
    if len(candidates) > 1:
        formatted = "\n".join(
            f"  PID {pid}: {title}" for pid, _, title in candidates
        )
        raise RuntimeError(
            "Multiple Visual Studio windows matched. Pass --vs-pid.\n" + formatted
        )
    return candidates[0]


def default_output_dir() -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return (
        Path.home()
        / ".pylance-visual-studio-ui-runner"
        / "runs"
        / stamp
    )


def target_column(item: Scenario) -> int:
    source = item.target_source
    candidates = BACKTICK_RE.findall(item.target)
    candidate = next((value for value in candidates if value in source), "")
    lower_target = item.target.lower()
    lower_trigger = item.trigger.lower()

    if "empty brackets" in lower_target and "[]" in source:
        return source.index("[]") + 2
    if "empty string" in lower_target and '""' in source:
        return source.index('""') + 2
    if "between" in lower_target and "(" in source:
        return source.index("(") + 2
    if "trailing space" in lower_target:
        return len(source) + 1
    if (
        "immediately after" in lower_target
        or "immediately after" in lower_trigger
    ) and candidate:
        return source.index(candidate) + len(candidate) + 1
    if candidate:
        offset = source.index(candidate)
        if "suggest" in lower_trigger or "completion" in lower_trigger:
            return offset + len(candidate) + 1
        return offset + 1
    return max(1, len(source) - len(source.lstrip()) + 1)


def classify_trigger(item: Scenario) -> tuple[str, str | None]:
    trigger = item.trigger.lower()
    host = {
        value.strip()
        for value in re.split(r"[,|]", item.host)
        if value.strip()
    }
    if host and "visualstudio" not in host and "all" not in host:
        return "unsupported-host", None

    if (
        "code search" in trigger
        and "current document" in trigger
    ):
        return "visual", "Edit.GoToAll"

    vscode_only = (
        "vs code" in trigger
        or "reload window" in trigger
        or "developer:" in trigger
        or "workspace trust" in trigger
        or "multiroot workspace" in trigger
        or "source action" in trigger
        or "autoformatstrings" in trigger
        or "python.analysis.fixall" in trigger
        or "python.analysis.nodeexecutable" in trigger
    )
    if vscode_only:
        return "unsupported-host", None
    if "trigger suggestion" in trigger or "trigger completions" in trigger:
        return "popup", "Edit.ListMembers"
    if "code-action affordance" in trigger or "code-action entry" in trigger:
        return "popup", "View.QuickActions"
    if trigger == "hover" or trigger.startswith("hover "):
        return "popup", "Edit.QuickInfo"
    if (
        "quick fix" in trigger
        or "code action" in trigger
        or "generate function" in trigger
        or "generate class" in trigger
    ):
        return "popup", "View.QuickActions"
    if "go to type definition" in trigger:
        return "navigation", "Edit.GoToTypeDefinition"
    if "go to declaration" in trigger:
        return "navigation", "Edit.GoToDeclaration"
    if "go to definition" in trigger:
        return "navigation", "Edit.GoToDefinition"
    if "implementation" in trigger:
        return "tool-window", "Edit.GoToImplementation"
    if "find all references" in trigger:
        return "tool-window", "Edit.FindAllReferences"
    if "show call hierarchy" in trigger:
        return "tool-window", "View.CallHierarchy"
    if "show type hierarchy" in trigger:
        return "unsupported-host", None
    if "rename symbol" in trigger:
        return "mutation-dialog", "Refactor.Rename"
    if "parameter hint" in trigger or "signature help" in trigger:
        return "popup", "Edit.ParameterInfo"
    if "expand selection" in trigger:
        return "visual", "Edit.ExpandSelection"
    if "symbol highlight" in trigger:
        return "visual", None
    if "fold the range" in trigger:
        return "visual", "Edit.ToggleOutliningExpansion"
    if "go to symbol in editor" in trigger:
        return "popup", "Edit.GoToSymbol"
    if "go to symbol in workspace" in trigger:
        return "unsupported-host", None
    if "outline" in trigger:
        return "visual", None
    if "interactive window" in trigger or "run this cell" in trigger:
        if "run this cell" in trigger:
            return "tool-window", "Python.ExecuteInInteractive"
        return "interactive", None
    if "press enter" in trigger:
        return "mutation", "Edit.BreakLine"
    if "type `:`" in trigger:
        return "mutation-insert", ":"
    if "type `{`" in trigger:
        return "mutation-insert", "{"
    if "problems view" in trigger:
        return "tool-window", "View.ErrorList"
    if trigger.startswith("inspect ") or "wait for inlay hints" in trigger:
        return "visual", None
    if "notepad" in trigger or "symlink" in trigger or "drag and drop" in trigger:
        return "host-mutation", None
    if "rename the file" in trigger or "rename the folder" in trigger:
        return "host-mutation", None
    return "unmapped", None


def expected_terms(item: Scenario) -> list[str]:
    trigger = item.trigger.lower()
    if (
        "parameter hint" in trigger
        or "signature help" in trigger
        or "code-action affordance" in trigger
        or "code-action entry" in trigger
    ):
        return []

    values: list[str] = []
    for candidate in BACKTICK_RE.findall(f"{item.expect} {item.verify}"):
        candidate = candidate.strip()
        if 2 <= len(candidate) <= 100 and candidate not in values:
            values.append(candidate)
    return values


def visible_process_windows(process_id: int) -> list:
    windows = []
    for window in Desktop(backend="uia").windows(process=process_id):
        try:
            rectangle = window.rectangle()
            if (
                window.is_visible()
                and rectangle.width() > 0
                and rectangle.height() > 0
            ):
                windows.append(window)
        except Exception:
            continue
    return windows


def accessible_text(
    process_id: int,
    main_handle: int,
    popup_only: bool = False,
) -> tuple[str, str]:
    main_text: list[str] = []
    popup_text: list[str] = []
    for window in visible_process_windows(process_id):
        if popup_only and window.handle == main_handle:
            continue
        target = main_text if window.handle == main_handle else popup_text
        try:
            if window.window_text():
                target.append(window.window_text())
            for control in window.descendants():
                value = control.window_text()
                if (
                    value
                    and len(value) <= 1000
                    and control.element_info.automation_id != "WpfTextView"
                ):
                    target.append(value)
        except Exception:
            continue
    return "\n".join(main_text + popup_text), "\n".join(popup_text)


def poll_evidence(
    process_id: int,
    main_handle: int,
    terms: list[str],
    timeout: float,
    popup_only: bool = False,
) -> tuple[str, str]:
    deadline = time.monotonic() + timeout
    observed = ""
    while time.monotonic() < deadline:
        all_text, popup_text = accessible_text(
            process_id,
            main_handle,
            popup_only=popup_only,
        )
        observed = popup_text if popup_only else all_text
        if not terms and popup_text:
            return "", observed
        for term in terms:
            if re.search(
                rf"(?<!\w){re.escape(term)}(?!\w)",
                observed,
                re.IGNORECASE,
            ):
                return term, observed
        time.sleep(0.1)
    return "", observed


def dismiss_transient_ui(process_id: int, main_handle: int) -> None:
    for window in visible_process_windows(process_id):
        if window.handle == main_handle:
            continue
        try:
            win32gui.PostMessage(
                window.handle,
                win32con.WM_KEYDOWN,
                win32con.VK_ESCAPE,
                0,
            )
            win32gui.PostMessage(
                window.handle,
                win32con.WM_KEYUP,
                win32con.VK_ESCAPE,
                0,
            )
        except win32gui.error:
            continue
    time.sleep(0.15)


def focus_editor(main_handle: int) -> bool:
    try:
        main = Desktop(backend="uia").window(handle=main_handle)
        editors = [
            control
            for control in main.descendants(control_type="Edit")
            if control.element_info.automation_id == "WpfTextView"
            and control.rectangle().top < 900
        ]
        if not editors:
            return False
        editor = min(editors, key=lambda control: control.rectangle().top)
        rectangle = editor.rectangle()
        mouse.click(
            coords=(
                rectangle.left + min(500, rectangle.width() // 2),
                rectangle.top + min(300, rectangle.height() // 2),
            )
        )
        return True
    except Exception:
        return False


def print_window(handle: int) -> tuple[Image.Image, tuple[int, int, int, int]] | None:
    try:
        left, top, right, bottom = win32gui.GetWindowRect(handle)
    except win32gui.error:
        return None
    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        return None

    window_dc = win32gui.GetWindowDC(handle)
    source_dc = win32ui.CreateDCFromHandle(window_dc)
    memory_dc = source_dc.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(source_dc, width, height)
    memory_dc.SelectObject(bitmap)
    try:
        if not ctypes.windll.user32.PrintWindow(
            handle,
            memory_dc.GetSafeHdc(),
            2,
        ):
            return None
        info = bitmap.GetInfo()
        bits = bitmap.GetBitmapBits(True)
        image = Image.frombuffer(
            "RGB",
            (info["bmWidth"], info["bmHeight"]),
            bits,
            "raw",
            "BGRX",
            0,
            1,
        ).copy()
        return image, (left, top, right, bottom)
    finally:
        win32gui.DeleteObject(bitmap.GetHandle())
        memory_dc.DeleteDC()
        source_dc.DeleteDC()
        win32gui.ReleaseDC(handle, window_dc)


def capture_screenshot(
    process_id: int,
    main_handle: int,
    path: Path,
) -> bool:
    main_capture = print_window(main_handle)
    if main_capture is None:
        return False
    image, main_rectangle = main_capture
    main_left, main_top, _, _ = main_rectangle

    for window in visible_process_windows(process_id):
        if window.handle == main_handle:
            continue
        capture = print_window(window.handle)
        if capture is None:
            continue
        popup, rectangle = capture
        left, top, _, _ = rectangle
        image.paste(popup, (max(0, left - main_left), max(0, top - main_top)))

    if image.width > 1600:
        height = int(image.height * 1600 / image.width)
        image = image.resize((1600, height), Image.Resampling.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, quality=78, optimize=True)
    return True


def classify_outcome(
    item: Scenario,
    kind: str,
    command_result: dict | None,
    matched_term: str,
    observed: str,
) -> tuple[str, str]:
    if kind == "unsupported-host":
        return "blocked", "The scenario is not applicable to Visual Studio."
    if kind == "unmapped":
        return "blocked", "No safe Visual Studio trigger mapping is defined."
    if kind in {"host-mutation", "mutation-dialog", "interactive"}:
        if command_result and not command_result.get("ok"):
            return "blocked", command_result.get("error", "Command failed.")
        return "needs-manual-review", "The multi-surface flow requires manual verification."
    if command_result and not command_result.get("ok"):
        return "blocked", command_result.get("error", "Command failed.")
    if kind == "popup":
        terms = expected_terms(item)
        if not terms:
            trigger = item.trigger.lower()
            if "parameter hint" in trigger or "signature help" in trigger:
                if observed:
                    return (
                        "pass",
                        "The signature-help popup opened at the requested caret position.",
                    )
                return "fail", "The expected signature-help popup did not open."
            if (
                "code-action affordance" in trigger
                or "code-action entry" in trigger
            ):
                if observed and not re.search(
                    r"\bno (?:quick )?actions?\b",
                    observed,
                    re.IGNORECASE,
                ):
                    return "pass", "The diagnostic exposed a Quick Actions menu."
                return "fail", "The diagnostic exposed no Quick Actions."
            return "needs-manual-review", "Popup opened without an exact text contract."
        if matched_term:
            return "pass", f"Observed expected UI text: {matched_term}"
        if (
            observed
            and "suggest" in item.trigger.lower()
            and re.search(r"\bsuch as\s+`", f"{item.expect} {item.verify}")
        ):
            return (
                "pass",
                "The completion list opened with context-specific items; "
                "the illustrative example may be virtualized.",
            )
        if observed:
            return "fail", "Expected UI text was absent from the accessible surface."
        return "fail", "The expected popup did not become accessible."
    if kind in {"navigation", "tool-window"}:
        if matched_term:
            return "pass", f"Observed expected UI text: {matched_term}"
        return "needs-manual-review", "Command executed; final content is visual."
    return "needs-manual-review", "Trigger executed; verification is visual."


def should_capture(policy: str, outcome: str) -> bool:
    if policy == "all":
        return True
    if policy == "none":
        return False
    return outcome in {"fail", "blocked", "needs-manual-review"}


def write_checkpoint(path: Path, results: list[dict]) -> None:
    path.write_text(json.dumps(results, indent=2), encoding="utf-8")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run comment-defined Pylance UI scenarios in Visual Studio."
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=RUNNER_DIR.parent / "single",
    )
    parser.add_argument(
        "--profile",
        choices=("smoke", "full", "interactive"),
        default="smoke",
    )
    parser.add_argument("--id", action="append", dest="ids")
    parser.add_argument("--include-interactive", action="store_true")
    parser.add_argument("--vs-pid", type=int)
    parser.add_argument(
        "--title-contains",
        default="Experimental Instance",
    )
    parser.add_argument("--dte-version", default="18.0")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--screenshots",
        choices=("failures", "all", "none"),
        default="failures",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force-manifest", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_arguments()
    workspace = args.workspace.resolve()
    output = (args.output or default_output_dir()).resolve()
    output.mkdir(parents=True, exist_ok=True)

    scenarios, cache_hit, cache_path = load_manifest(
        workspace,
        force=args.force_manifest,
    )
    profiles = load_profiles(PROFILES_PATH)
    selected = select_scenarios(
        scenarios,
        args.profile,
        profiles,
        include_interactive=args.include_interactive,
        explicit_ids=set(args.ids or []),
    )
    diagnostics = manifest_diagnostics(selected)
    preflight = {
        "workspace": str(workspace),
        "profile": args.profile,
        "selected": len(selected),
        "cache_hit": cache_hit,
        "cache_path": str(cache_path),
        "diagnostics": diagnostics,
        "scenarios": [asdict(item) for item in selected],
    }
    (output / "preflight.json").write_text(
        json.dumps(preflight, indent=2),
        encoding="utf-8",
    )
    print(
        f"preflight selected={len(selected)} cache_hit={cache_hit} "
        f"unresolved={len(diagnostics['unresolved'])} "
        f"fallback={len(diagnostics['fallback'])} "
        f"ambiguous={len(diagnostics['ambiguous'])}"
    )
    if args.dry_run:
        for item in selected:
            kind, command = classify_trigger(item)
            print(
                f"{item.id}\t{kind}\t{command or '-'}\t"
                f"{item.target_resolution}\t{item.scenario}"
            )
        return 0

    process_id, main_handle, title = find_visual_studio(
        args.vs_pid,
        args.title_contains,
    )
    print(f"visual_studio pid={process_id} title={title!r}")
    pythoncom.CoInitialize()

    results_path = output / "results.json"
    results: list[dict] = []
    completed: set[str] = set()
    if args.resume and results_path.exists():
        results = json.loads(results_path.read_text(encoding="utf-8"))
        completed = {item["id"] for item in results}
        print(f"resume completed={len(completed)}")

    baseline = {
        Path(item.path): Path(item.path).read_bytes()
        for item in selected
        if Path(item.path).exists()
    }
    dte = DteServer(process_id, args.dte_version)
    run_start = time.monotonic()
    current_file = ""

    try:
        status = dte.request(action="status")
        (output / "environment.json").write_text(
            json.dumps(
                {
                    **status,
                    "pid": process_id,
                    "title": title,
                    "started": datetime.now().astimezone().isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        pending = [item for item in selected if item.id not in completed]
        for sequence, item in enumerate(pending, start=1):
            case_start = time.monotonic()
            dismiss_transient_ui(process_id, main_handle)
            kind, command = classify_trigger(item)
            command_result: dict | None = None
            observed = ""
            matched_term = ""

            if kind == "unsupported-host":
                outcome, observation = classify_outcome(
                    item,
                    kind,
                    None,
                    "",
                    "",
                )
            else:
                if current_file != item.path:
                    activation = dte.request(action="activate", path=item.path)
                    current_file = item.path if activation.get("ok") else ""
                    if activation.get("ok"):
                        time.sleep(0.5)
                else:
                    activation = {"ok": True}

                if not activation.get("ok"):
                    outcome = "blocked"
                    observation = activation.get("error", "File activation failed.")
                else:
                    focus_editor(main_handle)
                    position_result = dte.request(
                        action="position",
                        line=item.target_line,
                        column=target_column(item),
                    )
                    if not position_result.get("ok"):
                        command_result = position_result
                    elif kind == "mutation-insert" and command:
                        command_result = dte.request(action="insert", text=command)
                    elif command:
                        command_result = dte.request(
                            action="command",
                            name=command,
                        )
                        if (
                            kind == "visual"
                            and command == "Edit.ExpandSelection"
                            and command_result.get("ok")
                        ):
                            command_result = dte.request(
                                action="command",
                                name=command,
                            )
                    else:
                        command_result = {"ok": True}

                    timeout = 2.5 if kind == "popup" else 1.5
                    matched_term, observed = poll_evidence(
                        process_id,
                        main_handle,
                        expected_terms(item),
                        timeout,
                        popup_only=(kind == "popup"),
                    )
                    if (
                        kind == "popup"
                        and command
                        and command_result.get("ok")
                        and not matched_term
                        and not observed
                    ):
                        dismiss_transient_ui(process_id, main_handle)
                        focus_editor(main_handle)
                        dte.request(
                            action="position",
                            line=item.target_line,
                            column=target_column(item),
                        )
                        command_result = dte.request(
                            action="command",
                            name=command,
                        )
                        matched_term, observed = poll_evidence(
                            process_id,
                            main_handle,
                            expected_terms(item),
                            4.0,
                            popup_only=True,
                        )
                    if (
                        kind == "popup"
                        and command
                        and command_result.get("ok")
                        and not matched_term
                        and not observed
                    ):
                        time.sleep(0.75)
                        dismiss_transient_ui(process_id, main_handle)
                        focus_editor(main_handle)
                        dte.request(
                            action="position",
                            line=item.target_line,
                            column=target_column(item),
                        )
                        command_result = dte.request(
                            action="command",
                            name=command,
                        )
                        matched_term, observed = poll_evidence(
                            process_id,
                            main_handle,
                            expected_terms(item),
                            4.0,
                            popup_only=True,
                        )
                    outcome, observation = classify_outcome(
                        item,
                        kind,
                        command_result,
                        matched_term,
                        observed,
                    )

            screenshot = ""
            if should_capture(args.screenshots, outcome):
                screenshot_path = output / "screenshots" / f"{item.id}.jpg"
                if capture_screenshot(
                    process_id,
                    main_handle,
                    screenshot_path,
                ):
                    screenshot = str(screenshot_path)

            result = {
                **asdict(item),
                "kind": kind,
                "command": command,
                "matched_term": matched_term,
                "outcome": outcome,
                "observation": observation,
                "screenshot": screenshot,
                "duration_seconds": round(time.monotonic() - case_start, 3),
            }
            results.append(result)
            write_checkpoint(results_path, results)
            print(
                f"[{sequence:03}/{len(pending)}] {item.id} "
                f"{outcome} {result['duration_seconds']:.3f}s"
            )

            if (
                kind in {"mutation", "mutation-insert"}
                and command_result
                and command_result.get("ok")
            ):
                dte.request(action="undo")
            original = baseline.get(Path(item.path))
            if original is not None and Path(item.path).read_bytes() != original:
                Path(item.path).write_bytes(original)
    finally:
        dte.close()
        for path, content in baseline.items():
            if path.exists() and path.read_bytes() != content:
                path.write_bytes(content)

    ordering = {item.id: index for index, item in enumerate(selected)}
    results.sort(key=lambda value: ordering.get(value["id"], len(ordering)))
    write_checkpoint(results_path, results)
    counts = Counter(item["outcome"] for item in results)
    summary = {
        "selected": len(selected),
        "completed": len(results),
        "duration_seconds": round(
            sum(item["duration_seconds"] for item in results),
            3,
        ),
        "invocation_seconds": round(time.monotonic() - run_start, 3),
        "outcomes": counts,
    }
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

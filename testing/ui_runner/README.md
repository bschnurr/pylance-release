# Visual Studio UI runner

This runner executes the manual Pylance scenarios defined in
`testing\single\src\*.py`.

The Python source files remain the test contract:

- comments define `SCENARIO`, `TARGET`, `TRIGGER`, `EXPECT`, `VERIFY`, and
  `RECOVER`;
- the adjacent Python code is the sample displayed and exercised in Visual
  Studio;
- the runner drives the real Visual Studio UI. It does not replace scenarios
  with language-server protocol tests.

## Setup

Start the PTVS experimental instance with `testing\single` open and Pylance
running. Keep the window available while the runner is active.

The wrapper creates one reusable environment under
`%USERPROFILE%\.pylance-visual-studio-ui-runner\venv` and installs from the
machine's configured authenticated Python package feed:

```powershell
.\testing\ui_runner\run.ps1 --dry-run
```

The environment is updated only when `requirements.txt` changes.

## Profiles

The default `smoke` profile contains 20 representative scenarios and excludes
Interactive Window scenarios.

```powershell
# Inspect the smoke selection without touching Visual Studio.
.\testing\ui_runner\run.ps1 --profile smoke --dry-run

# Run the smoke profile against the only matching Experimental Instance.
.\testing\ui_runner\run.ps1 --profile smoke

# Run all scenarios, including Visual Studio-incompatible cases that will be
# recorded as blocked/not applicable.
.\testing\ui_runner\run.ps1 --profile full --include-interactive

# Run only Interactive Window scenarios.
.\testing\ui_runner\run.ps1 --profile interactive

# Run explicit stable scenario IDs.
.\testing\ui_runner\run.ps1 `
    --id completion.py-001 `
    --id hover.py-001
```

If multiple Visual Studio windows match, pass the experimental instance PID:

```powershell
.\testing\ui_runner\run.ps1 --vs-pid 48368
```

## Resume and evidence

Every scenario is checkpointed immediately to `results.json`. Use the same
output directory with `--resume` to continue after a harness or host failure:

```powershell
$output = "$env:USERPROFILE\.pylance-visual-studio-ui-runner\runs\my-run"

.\testing\ui_runner\run.ps1 `
    --profile full `
    --output $output

.\testing\ui_runner\run.ps1 `
    --profile full `
    --output $output `
    --resume
```

Screenshots default to failures, blocked cases, and manual-review cases:

```powershell
--screenshots failures  # default
--screenshots all
--screenshots none
```

Run artifacts include:

- `preflight.json` — selected scenarios, parser diagnostics, and cache state;
- `environment.json` — Visual Studio process and DTE environment;
- `results.json` — durable per-scenario checkpoints;
- `summary.json` — outcome totals, cumulative case time, and invocation time;
- `screenshots\` — evidence selected by the screenshot policy.

## Optional scenario metadata

Existing scenarios need no changes. New or host-specific scenarios may add:

```python
# HOST: visualstudio
# TIER: smoke
# VERIFY-MODE: accessible
# SCENARIO: show completion for a workspace symbol
# TARGET: `MySymbol` below
# TRIGGER: Trigger Suggestion
# EXPECT: the completion list opens
# VERIFY: the list contains `MySymbol`
# RECOVER: dismiss the completion list
MySymbol
```

Supported conventions:

- `HOST`: comma-separated `visualstudio`, `vscode`, or `all`;
- `TIER`: descriptive metadata such as `smoke` or `full`;
- `VERIFY-MODE`: `accessible`, `visual`, or `manual`.

The profile file remains the authoritative smoke selection until enough
scenarios carry explicit tier metadata.

## Performance behavior

- The manifest is cached by the combined content hash of `src\*.py`.
- VS Code-only triggers are classified before Visual Studio interaction.
- Scenarios execute in source order and each file remains active across its
  cases instead of being reopened for every scenario.
- DTE performs file activation, caret movement, commands, undo, and save.
- UI Automation is reserved for accessible UI evidence and screenshots.
- Popup evidence uses bounded polling rather than fixed multi-second sleeps.
- COM command failures are retried with short backoff.
- Original source bytes are restored after mutation scenarios.
- Interactive Window cases are isolated from the default smoke profile.

## Current limitations

- Visual styling, folding state, highlights, and some tool-window contents
  remain manual-review outcomes when Visual Studio does not expose a reliable
  accessible value.
- Complex selections described in prose are not yet converted into arbitrary
  multi-line editor selections.
- Visual Studio-specific equivalents are not inferred for VS Code-only host
  lifecycle scenarios.

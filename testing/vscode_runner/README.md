# VS Code scenario runner

This extension accelerates the manual Pylance scenarios in `testing/single`.
It invokes VS Code language-feature providers directly and writes durable JSON
results to `.pyrx-scenario-results/results-<runner-version>.json` in the open
workspace.

The runner is intentionally non-mutating. Rename and code-action scenarios
query the available provider result but do not apply workspace edits. When the
fixture's `shared_link.py` symlink exists, its navigation and rename-provider
scenarios are also classified. File move and rename scenarios use reversible
workspace edits and restore the original files after verification. Visual,
settings, interactive-window, and other unsupported scenarios are reported as
`manual`.

The **Pyrx Scenario Runner** output channel logs every scenario as it starts
and records its resulting status. Documents are loaded through VS Code APIs;
they are not opened as visible editor tabs.

Run **Pyrx: Run Pylance Scenarios** from the Command Palette after opening
`testing/single` and waiting for Pylance analysis to finish.

For a one-time automatic run, create `.pyrx-runner-request` in the workspace
root and reload the VS Code window. The extension deletes the marker before
starting.

Result statuses:

- `pass`: the provider returned the expected evidence;
- `fail`: the provider completed but returned no result or omitted an expected
  label;
- `error`: the provider request failed or timed out;
- `manual`: the scenario requires UI or environment interaction.

## Failure notebook

After the UI confirmation pass, save each reproduced failure screenshot as
`<scenario-id>.png`. Generate a portable notebook with embedded images:

```powershell
python testing\vscode_runner\build_failure_notebook.py `
    --results path\to\results.json `
    --workspace testing\single `
    --screenshots path\to\screenshots `
    --output path\to\failures.ipynb
```

Use repeated `--id` arguments to include only UI-confirmed failures. Missing
screenshots produce an explicit placeholder cell so incomplete evidence is
visible.

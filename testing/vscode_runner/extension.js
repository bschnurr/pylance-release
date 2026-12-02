const vscode = require("vscode");
const fs = require("fs");
const path = require("path");
const RUNNER_VERSION = require("./package.json").version;

const DIRECTIVE_RE =
    /^\s*#\s*(ENV|DEPS|HOST|TIER|VERIFY-MODE|SCENARIO|TARGET|TRIGGER|EXPECT(?:-PRECONDITION)?|VERIFY|RECOVER):\s*(.*)$/;
const BACKTICK_RE = /`([^`]+)`/g;

function normalizeKey(value) {
    return value.toLowerCase().replaceAll("-", "_");
}

function backticks(value) {
    return [...value.matchAll(BACKTICK_RE)].map((match) => match[1]);
}

function wholeTokenMatch(candidate, text) {
    if (/^\w+$/.test(candidate)) {
        return new RegExp(`(?<!\\w)${escapeRegex(candidate)}(?!\\w)`).test(text);
    }
    return text.includes(candidate);
}

function escapeRegex(value) {
    return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function resolveTarget(lines, scenarioLine, target) {
    const candidates = [];
    for (const candidate of backticks(target)) {
        for (const normalized of [
            candidate,
            candidate.trim(),
            candidate.replaceAll("\\`", "`"),
        ]) {
            if (normalized && !candidates.includes(normalized)) {
                candidates.push(normalized);
            }
        }
    }

    const matches = [];
    if (target.toLowerCase().includes("above")) {
        for (
            let index = scenarioLine - 2;
            index >= Math.max(0, scenarioLine - 100);
            index--
        ) {
            const text = lines[index];
            if (DIRECTIVE_RE.test(text)) {
                continue;
            }
            if (
                candidates.some((candidate) =>
                    wholeTokenMatch(candidate, text)
                )
            ) {
                return { line: index, source: text, resolution: "exact-above" };
            }
        }
    }

    for (
        let index = scenarioLine;
        index < Math.min(lines.length, scenarioLine + 100);
        index++
    ) {
        const text = lines[index];
        const directive = DIRECTIVE_RE.exec(text);
        if (directive) {
            continue;
        }
        if (candidates.some((candidate) => wholeTokenMatch(candidate, text))) {
            matches.push({ line: index, source: text });
        }
    }

    if (matches.length) {
        return {
            ...matches[0],
            resolution: matches.length === 1 ? "exact" : `first-of-${matches.length}`,
        };
    }

    for (
        let index = scenarioLine;
        index < Math.min(lines.length, scenarioLine + 30);
        index++
    ) {
        const text = lines[index];
        const directive = DIRECTIVE_RE.exec(text);
        if (directive?.[1] === "SCENARIO") {
            break;
        }
        if (text.trim() && !text.trimStart().startsWith("#")) {
            return { line: index, source: text, resolution: "fallback-next-code" };
        }
    }
    return { line: scenarioLine - 1, source: "", resolution: "unresolved" };
}

function parseScenarios(filePath, text) {
    const lines = text.split(/\r?\n/);
    const raw = [];
    let current;
    const defaults = {};

    for (let index = 0; index < lines.length; index++) {
        const match = DIRECTIVE_RE.exec(lines[index]);
        if (!match) {
            continue;
        }
        const key = normalizeKey(match[1]);
        const value = match[2];
        if (key === "scenario") {
            if (current) {
                raw.push(current);
            }
            current = {
                file: path.basename(filePath),
                path: filePath,
                scenario_line: index + 1,
                scenario: value,
                ...defaults,
            };
        } else if (current) {
            current[key] = value;
        } else if (
            ["env", "deps", "host", "tier", "verify_mode"].includes(key)
        ) {
            defaults[key] = value;
        }
    }
    if (current) {
        raw.push(current);
    }

    return raw.map((item, index) => {
        const target = resolveTarget(lines, item.scenario_line, item.target || "");
        return {
            id: `${item.file}-${String(index + 1).padStart(3, "0")}`,
            target: "",
            trigger: "",
            expect: "",
            verify: "",
            recover: "",
            ...item,
            target_line: target.line + 1,
            target_source: target.source,
            target_resolution: target.resolution,
        };
    });
}

function targetPosition(item) {
    const source = item.target_source;
    const candidates = backticks(item.target);
    const candidate = candidates.find((value) => source.includes(value)) || "";
    const target = item.target.toLowerCase();
    const trigger = item.trigger.toLowerCase();
    let column = Math.max(0, source.length - source.trimStart().length);

    if (target.includes("empty brackets") && source.includes("[]")) {
        column = source.indexOf("[]") + 1;
    } else if (target.includes("empty string") && source.includes('""')) {
        column = source.indexOf('""') + 1;
    } else if (target.includes("between") && source.includes("(")) {
        column = source.indexOf("(") + 1;
    } else if (target.includes("trailing space")) {
        column = source.length;
    } else if (
        (target.includes("immediately after") ||
            trigger.includes("immediately after")) &&
        candidate
    ) {
        column = source.indexOf(candidate) + candidate.length;
    } else if (candidate) {
        column = source.indexOf(candidate);
        if (trigger.includes("suggest") || trigger.includes("completion")) {
            column += candidate.length;
        }
    }
    return new vscode.Position(Math.max(0, item.target_line - 1), column);
}

function classify(item) {
    const trigger = item.trigger.toLowerCase();
    const scenario = item.scenario.toLowerCase();

    if (item.id === "symlink.py-001") {
        return "symlinkNavigation";
    }
    if (
        item.id === "moveFile.py-001" ||
        item.id === "renameFiles.py-001" ||
        item.id === "renameFiles.py-002"
    ) {
        return "fileOperation";
    }
    if (
        item.file === "interactive_window.py" ||
        (item.file === "diagnostics.py" &&
            !scenario.includes("code-action")) ||
        (item.file === "sourceCodeAction.py" &&
            scenario.includes("fix all")) ||
        item.target.toLowerCase().includes("operator") ||
        item.target_resolution === "unresolved" ||
        item.target.includes("exact token or selection named") ||
        item.target.includes("exact file state named")
    ) {
        return "manual";
    }
    if (
        trigger.includes("quick fix") ||
        trigger.includes("code action") ||
        trigger.includes("code-action") ||
        trigger.includes("source action") ||
        trigger.includes("generate function") ||
        trigger.includes("generate class")
    ) {
        return "codeAction";
    }
    if (trigger.includes("trigger suggestion") || trigger.includes("completion")) {
        return "completion";
    }
    if (trigger === "hover" || trigger.startsWith("hover ")) {
        return "hover";
    }
    if (trigger.includes("go to type definition")) {
        return "typeDefinition";
    }
    if (trigger.includes("go to declaration")) {
        return "declaration";
    }
    if (trigger.includes("go to definition")) {
        return "definition";
    }
    if (trigger.includes("implementation")) {
        return "implementation";
    }
    if (trigger.includes("find all references")) {
        return "references";
    }
    if (trigger.includes("symbol highlight")) {
        return "documentHighlight";
    }
    if (
        trigger.includes("outline") ||
        trigger.includes("symbol in editor") ||
        scenario.includes("outline")
    ) {
        return "documentSymbol";
    }
    if (trigger.includes("symbol in workspace")) {
        return "workspaceSymbol";
    }
    if (trigger.includes("fold the range")) {
        return "folding";
    }
    if (trigger.includes("expand selection")) {
        return "selectionRange";
    }
    if (trigger.includes("parameter hints") || trigger.includes("signature help")) {
        return "signatureHelp";
    }
    if (trigger.includes("call hierarchy")) {
        return "callHierarchy";
    }
    if (trigger.includes("type hierarchy")) {
        return "typeHierarchy";
    }
    if (trigger.includes("rename symbol")) {
        return "rename";
    }
    if (
        trigger.includes("inspect the line") ||
        trigger.includes("problems view") ||
        scenario.includes("diagnostic")
    ) {
        return "diagnostics";
    }
    if (trigger.includes("inlay hints")) {
        return "inlayHint";
    }
    return "manual";
}

function flattenResult(value, seen = new Set()) {
    if (value === undefined || value === null) {
        return [];
    }
    if (typeof value === "string" || typeof value === "number") {
        return [String(value)];
    }
    if (typeof value === "boolean") {
        return [];
    }
    if (value instanceof vscode.Uri) {
        return [value.fsPath, value.toString()];
    }
    if (value instanceof vscode.MarkdownString) {
        return [value.value];
    }
    if (value instanceof vscode.Location) {
        return flattenResult(value.uri, seen);
    }
    if (value instanceof vscode.WorkspaceEdit) {
        return value
            .entries()
            .flatMap(([uri, edits]) => [
                uri.fsPath,
                `${edits.length} edit${edits.length === 1 ? "" : "s"}`,
            ]);
    }
    if (Array.isArray(value)) {
        return value.flatMap((item) => flattenResult(item, seen));
    }
    if (typeof value === "object") {
        if (seen.has(value)) {
            return [];
        }
        seen.add(value);
        const preferred = [
            "label",
            "name",
            "detail",
            "documentation",
            "contents",
            "message",
            "title",
            "containerName",
            "signatures",
            "parameters",
            "items",
            "children",
        ];
        const output = [];
        for (const key of preferred) {
            if (key in value) {
                output.push(...flattenResult(value[key], seen));
            }
        }
        if (!output.length) {
            for (const item of Object.values(value)) {
                output.push(...flattenResult(item, seen));
            }
        }
        return output;
    }
    return [];
}

function expectedTokens(item, kind) {
    if (
        ![
            "completion",
            "hover",
            "codeAction",
            "documentSymbol",
            "workspaceSymbol",
            "signatureHelp",
            "diagnostics",
        ].includes(kind)
    ) {
        return [];
    }
    if (kind === "diagnostics") {
        return [];
    }
    if (kind === "workspaceSymbol") {
        return [
            backticks(item.trigger).at(-1) ||
                backticks(item.target).at(-1) ||
                "",
        ].filter(Boolean);
    }
    const source = kind === "codeAction" ? item.expect : item.verify;
    const values = backticks(source);
    const ignored = new Set(backticks(item.target));
    return [...new Set(values)]
        .filter((value) => !ignored.has(value))
        .filter((value) => value.length > 1)
        .filter(
            (value) =>
                kind !== "signatureHelp" ||
                !/[",]/.test(value) ||
                !value.includes("(")
        )
        .slice(0, 12);
}

async function withTimeout(promise, timeoutMs) {
    let timer;
    try {
        return await Promise.race([
            promise,
            new Promise((_, reject) => {
                timer = setTimeout(
                    () => reject(new Error(`Timed out after ${timeoutMs} ms`)),
                    timeoutMs
                );
            }),
        ]);
    } finally {
        clearTimeout(timer);
    }
}

async function executeProvider(kind, document, position, item) {
    const uri = document.uri;
    switch (kind) {
        case "symlinkNavigation":
            return executeSymlinkNavigation(document);
        case "fileOperation":
            return executeFileOperation(document, item);
        case "completion":
            return vscode.commands.executeCommand(
                "vscode.executeCompletionItemProvider",
                uri,
                position
            );
        case "hover":
            return vscode.commands.executeCommand(
                "vscode.executeHoverProvider",
                uri,
                position
            );
        case "definition":
            return vscode.commands.executeCommand(
                "vscode.executeDefinitionProvider",
                uri,
                position
            );
        case "declaration":
            return vscode.commands.executeCommand(
                "vscode.executeDeclarationProvider",
                uri,
                position
            );
        case "typeDefinition":
            return vscode.commands.executeCommand(
                "vscode.executeTypeDefinitionProvider",
                uri,
                position
            );
        case "implementation":
            return vscode.commands.executeCommand(
                "vscode.executeImplementationProvider",
                uri,
                position
            );
        case "references":
            return vscode.commands.executeCommand(
                "vscode.executeReferenceProvider",
                uri,
                position
            );
        case "documentHighlight":
            return vscode.commands.executeCommand(
                "vscode.executeDocumentHighlights",
                uri,
                position
            );
        case "documentSymbol":
            return vscode.commands.executeCommand(
                "vscode.executeDocumentSymbolProvider",
                uri
            );
        case "workspaceSymbol": {
            const query =
                backticks(item.trigger).at(-1) ||
                backticks(item.target).at(-1) ||
                "";
            return vscode.commands.executeCommand(
                "vscode.executeWorkspaceSymbolProvider",
                query
            );
        }
        case "folding":
            return vscode.commands.executeCommand(
                "vscode.executeFoldingRangeProvider",
                uri
            );
        case "selectionRange":
            return vscode.commands.executeCommand(
                "vscode.executeSelectionRangeProvider",
                uri,
                [position]
            );
        case "signatureHelp":
            return vscode.commands.executeCommand(
                "vscode.executeSignatureHelpProvider",
                uri,
                position
            );
        case "callHierarchy":
            return vscode.commands.executeCommand(
                "vscode.prepareCallHierarchy",
                uri,
                position
            );
        case "typeHierarchy":
            return vscode.commands.executeCommand(
                "vscode.prepareTypeHierarchy",
                uri,
                position
            );
        case "rename":
            return vscode.commands.executeCommand(
                "vscode.executeDocumentRenameProvider",
                uri,
                position,
                "PyrxScenarioRunnerReplacement"
            );
        case "codeAction": {
            const range = selectionRange(document, item, position);
            return vscode.commands.executeCommand(
                "vscode.executeCodeActionProvider",
                uri,
                range,
                undefined,
                100
            );
        }
        case "diagnostics":
            for (let attempt = 0; attempt < 8; attempt++) {
                const diagnostics = vscode.languages.getDiagnostics(uri);
                if (
                    diagnostics.length ||
                    /no Problems entry|not listed as a problem/i.test(
                        item.verify
                    )
                ) {
                    return diagnostics;
                }
                await new Promise((resolve) => setTimeout(resolve, 250));
            }
            return vscode.languages.getDiagnostics(uri);
        case "inlayHint": {
            const range = new vscode.Range(
                new vscode.Position(0, 0),
                document.lineAt(document.lineCount - 1).range.end
            );
            return vscode.commands.executeCommand(
                "vscode.executeInlayHintProvider",
                uri,
                range
            );
        }
        default:
            return undefined;
    }
}

async function executeSymlinkNavigation(document) {
    const queries = [
        {
            label: "shared module",
            line: 6,
            token: "shared",
            expectedFile: "shared.py",
        },
        {
            label: "shared type",
            line: 6,
            token: "SharedType",
            expectedFile: "shared.py",
        },
        {
            label: "linked module",
            line: 7,
            token: "shared_link",
            expectedFile: "shared_link.py",
        },
        {
            label: "linked type",
            line: 7,
            token: "SharedType",
            expectedFile: "shared_link.py",
        },
    ];
    const items = [];
    const referenceSets = [];
    let passed = true;

    for (const query of queries) {
        const text = document.lineAt(query.line).text;
        const position = new vscode.Position(
            query.line,
            text.indexOf(query.token) + Math.floor(query.token.length / 2)
        );
        const definitions =
            (await vscode.commands.executeCommand(
                "vscode.executeDefinitionProvider",
                document.uri,
                position
            )) || [];
        const references =
            (await vscode.commands.executeCommand(
                "vscode.executeReferenceProvider",
                document.uri,
                position
            )) || [];
        const definitionFiles = definitions
            .map((location) => location.uri || location.targetUri)
            .filter(Boolean)
            .map((uri) => path.basename(uri.fsPath));
        const referenceSet = new Set(
            references
                .filter((location) => location.uri && location.range)
                .map(
                    (location) =>
                        `${location.uri.fsPath}:${
                            location.range.start.line + 1
                        }:${location.range.start.character + 1}`
                )
        );
        referenceSets.push(referenceSet);
        const queryPassed =
            definitionFiles.includes(query.expectedFile) &&
            referenceSet.size > 0;
        passed &&= queryPassed;
        items.push(
            `${query.label}: definitions=${definitionFiles.join(",") || "none"}; references=${referenceSet.size}`
        );
    }

    const sharedReferences = referenceSets[1];
    const linkedReferences = referenceSets[3];
    const referencesAreDistinct =
        sharedReferences.size !== linkedReferences.size ||
        [...sharedReferences].some((value) => !linkedReferences.has(value));
    passed &&= referencesAreDistinct;
    items.push(`type reference sets distinct=${referencesAreDistinct}`);

    return { passed, items };
}

async function executeFileOperation(document, item) {
    const src = path.dirname(document.uri.fsPath);
    const uri = (value) => vscode.Uri.file(path.join(src, value));
    let source;
    let destination;
    let affected;
    let verify;

    if (item.id === "moveFile.py-001") {
        source = uri("moveFile.py");
        destination = uri(path.join("renameFolders", "moveFile.py"));
        affected = [
            uri(path.join("renameFolders", "__init__.py")),
            uri(path.join("renameFolders", "renameByModule.py")),
        ];
        verify = async () => {
            const init = await readWorkspaceText(affected[0]);
            const module = await readWorkspaceText(affected[1]);
            return [
                ["destination exists", await workspaceUriExists(destination)],
                [
                    "package import updated",
                    init.includes("from . import moveFile"),
                ],
                [
                    "sibling import updated",
                    module.includes("from . import moveFile") ||
                        module.includes("from renameFolders import moveFile"),
                ],
                [
                    "moved module reference preserved",
                    module.includes("m = moveFile.MovedFile()"),
                ],
            ];
        };
    } else if (item.id === "renameFiles.py-001") {
        source = uri("renameFiles.py");
        destination = uri("renameFiles1.py");
        affected = [uri(path.join("renameFolders", "__init__.py"))];
        verify = async () => {
            const init = await readWorkspaceText(affected[0]);
            return [
                ["destination exists", await workspaceUriExists(destination)],
                [
                    "module import updated",
                    init.includes("from renameFiles1 import RenameFileType"),
                ],
            ];
        };
    } else {
        source = uri("renameFolders");
        destination = uri("renameFolders1");
        affected = [uri("renameFiles.py")];
        verify = async () => {
            const imports = await readWorkspaceText(affected[0]);
            return [
                ["destination exists", await workspaceUriExists(destination)],
                [
                    "package import updated",
                    imports.includes("import renameFolders1"),
                ],
                [
                    "submodule import updated",
                    imports.includes("import renameFolders1.renameByModule"),
                ],
            ];
        };
    }

    const originalFiles = new Map();
    for (const target of affected) {
        originalFiles.set(
            target.fsPath,
            await vscode.workspace.fs.readFile(target)
        );
    }
    if ((await vscode.workspace.fs.stat(source)).type === vscode.FileType.File) {
        originalFiles.set(
            source.fsPath,
            await vscode.workspace.fs.readFile(source)
        );
    }

    const evidence = [];
    let passed = false;
    try {
        const edit = new vscode.WorkspaceEdit();
        edit.renameFile(source, destination);
        const applied = await vscode.workspace.applyEdit(edit);
        await saveWorkspaceDocuments();
        await new Promise((resolve) => setTimeout(resolve, 1500));
        const checks = await verify();
        passed = applied && checks.every(([, value]) => value);
        evidence.push(`workspace edit applied=${applied}`);
        evidence.push(
            ...checks.map(([label, value]) => `${label}=${value}`)
        );
    } finally {
        if (await workspaceUriExists(destination)) {
            const inverse = new vscode.WorkspaceEdit();
            inverse.renameFile(destination, source);
            if (!(await vscode.workspace.applyEdit(inverse))) {
                await vscode.workspace.fs.rename(destination, source);
            }
        }
        await saveWorkspaceDocuments();
        for (const [filePath, contents] of originalFiles) {
            await vscode.workspace.fs.writeFile(
                vscode.Uri.file(filePath),
                contents
            );
        }
        await new Promise((resolve) => setTimeout(resolve, 500));
    }
    return { passed, items: evidence };
}

async function workspaceUriExists(uri) {
    try {
        await vscode.workspace.fs.stat(uri);
        return true;
    } catch {
        return false;
    }
}

async function readWorkspaceText(uri) {
    const document = await vscode.workspace.openTextDocument(uri);
    return document.getText();
}

async function saveWorkspaceDocuments() {
    await Promise.all(
        vscode.workspace.textDocuments
            .filter((document) => document.isDirty)
            .map((document) => document.save())
    );
}

function selectionRange(document, item, position) {
    const bounded = /from `([^`]+)` through `([^`]+)`/i.exec(item.target);
    const candidates = bounded
        ? [bounded[1], bounded[2]]
        : backticks(item.target);
    if (!item.target.toLowerCase().includes("select") || !candidates.length) {
        return new vscode.Range(position, position.translate(0, 1));
    }

    const startLine = Math.max(0, item.target_line - 1);
    const first = candidates[0];
    const last = candidates.at(-1);
    let firstMatch;
    let lastMatch;
    for (
        let line = startLine;
        line < Math.min(document.lineCount, startLine + 50);
        line++
    ) {
        const text = document.lineAt(line).text;
        if (!firstMatch && text.includes(first)) {
            firstMatch = new vscode.Position(line, text.indexOf(first));
        }
        if (firstMatch && text.includes(last)) {
            lastMatch = new vscode.Position(
                line,
                text.lastIndexOf(last) + last.length
            );
            if (first !== last || firstMatch.line === line) {
                break;
            }
        }
    }
    return firstMatch && lastMatch
        ? new vscode.Range(firstMatch, lastMatch)
        : new vscode.Range(position, position.translate(0, 1));
}

function summarizeResult(result) {
    const values = flattenResult(result)
        .map((value) => value.replace(/\s+/g, " ").trim())
        .filter(Boolean);
    return [...new Set(values)].slice(0, 200);
}

function hasResult(result) {
    if (result === undefined || result === null) {
        return false;
    }
    if (Array.isArray(result)) {
        return result.length > 0;
    }
    if ("items" in Object(result) && Array.isArray(result.items)) {
        return result.items.length > 0;
    }
    if (result instanceof vscode.WorkspaceEdit) {
        return result.entries().some(([, edits]) => edits.length > 0);
    }
    return true;
}

async function loadAllScenarios(workspace) {
    const pattern = new vscode.RelativePattern(workspace, "src/**/*.py");
    const uris = await vscode.workspace.findFiles(pattern, "**/.venv/**");
    const scenarios = [];
    for (const uri of uris.sort((a, b) => a.fsPath.localeCompare(b.fsPath))) {
        const bytes = await vscode.workspace.fs.readFile(uri);
        scenarios.push(
            ...parseScenarios(uri.fsPath, Buffer.from(bytes).toString("utf8"))
        );
    }
    return scenarios;
}

async function runAll(context, output) {
    const workspace = vscode.workspace.workspaceFolders?.[0];
    if (!workspace) {
        throw new Error("Open testing/single as a workspace folder first.");
    }
    const timeoutMs = vscode.workspace
        .getConfiguration("pyrxScenarioRunner")
        .get("timeoutMs", 15000);
    const outputDir = vscode.Uri.joinPath(
        workspace.uri,
        ".pyrx-scenario-results"
    );
    const outputUri = vscode.Uri.joinPath(
        outputDir,
        `results-${RUNNER_VERSION}.json`
    );
    await vscode.workspace.fs.createDirectory(outputDir);

    const scenarios = await loadAllScenarios(workspace);
    output.clear();
    output.show(true);
    output.appendLine(
        `Starting ${scenarios.length} scenarios in ${workspace.uri.fsPath}`
    );
    output.appendLine(`Results: ${outputUri.fsPath}`);
    const payload = {
        started_at: new Date().toISOString(),
        completed_at: null,
        workspace: workspace.uri.fsPath,
        extension_version:
            vscode.extensions.getExtension("ms-python.vscode-pylance")
                ?.packageJSON?.version || null,
        vscode_version: vscode.version,
        results: [],
        summary: {},
    };

    async function checkpoint() {
        payload.summary = payload.results.reduce((summary, item) => {
            summary[item.status] = (summary[item.status] || 0) + 1;
            return summary;
        }, {});
        await vscode.workspace.fs.writeFile(
            outputUri,
            Buffer.from(JSON.stringify(payload, null, 2))
        );
    }

    await vscode.window.withProgress(
        {
            location: vscode.ProgressLocation.Notification,
            title: "Running Pylance scenarios",
            cancellable: true,
        },
        async (progress, token) => {
            for (let index = 0; index < scenarios.length; index++) {
                if (token.isCancellationRequested) {
                    break;
                }
                const item = scenarios[index];
                const kind = classify(item);
                output.appendLine(
                    `[${index + 1}/${scenarios.length}] RUN ${item.id} (${kind})`
                );
                progress.report({
                    increment: 100 / scenarios.length,
                    message: `${index + 1}/${scenarios.length} ${item.id}`,
                });

                if (kind === "manual") {
                    payload.results.push({
                        ...item,
                        kind,
                        status: "manual",
                        reason: "No safe non-mutating provider mapping",
                    });
                    output.appendLine(
                        `[${index + 1}/${scenarios.length}] MANUAL ${item.id}`
                    );
                    await checkpoint();
                    continue;
                }

                try {
                    const document = await vscode.workspace.openTextDocument(
                        vscode.Uri.file(item.path)
                    );
                    const position = targetPosition(item);
                    const expected = expectedTokens(item, kind);
                    const expectsNoDiagnostic =
                        kind === "diagnostics" &&
                        /no Problems entry|not listed as a problem/i.test(
                            item.verify
                        );
                    const matchAny =
                        kind === "codeAction" && /\sor\s/i.test(item.expect);
                    let result;
                    let evidence = [];
                    let missing = expected;
                    let empty = true;
                    const attempts = kind === "diagnostics" ? 1 : 3;
                    for (let attempt = 0; attempt < attempts; attempt++) {
                        result = await withTimeout(
                            executeProvider(kind, document, position, item),
                            timeoutMs
                        );
                        evidence = summarizeResult(result);
                        const haystack = evidence.join("\n").toLowerCase();
                        const matched = expected.filter((value) =>
                            haystack.includes(value.toLowerCase())
                        );
                        missing = matchAny
                            ? matched.length
                                ? []
                                : expected
                            : expected.filter(
                                  (value) =>
                                      !haystack.includes(value.toLowerCase())
                              );
                        empty = !hasResult(result);
                        if (
                            (!empty || expectsNoDiagnostic) &&
                            missing.length === 0
                        ) {
                            break;
                        }
                        await new Promise((resolve) =>
                            setTimeout(resolve, 750)
                        );
                    }
                    const status =
                        (result?.passed === false) ||
                        (empty && !expectsNoDiagnostic) ||
                        missing.length
                            ? "fail"
                            : "pass";
                    payload.results.push({
                        ...item,
                        kind,
                        position: {
                            line: position.line + 1,
                            column: position.character + 1,
                        },
                        status,
                        expected_tokens: expected,
                        missing_tokens: missing,
                        evidence,
                    });
                    output.appendLine(
                        `[${index + 1}/${scenarios.length}] ${status.toUpperCase()} ${item.id}${
                            missing.length
                                ? ` missing=${JSON.stringify(missing)}`
                                : ""
                        }`
                    );
                } catch (error) {
                    payload.results.push({
                        ...item,
                        kind,
                        status: "error",
                        error:
                            error instanceof Error
                                ? error.stack || error.message
                                : String(error),
                    });
                    output.appendLine(
                        `[${index + 1}/${scenarios.length}] ERROR ${item.id}: ${
                            error instanceof Error
                                ? error.message
                                : String(error)
                        }`
                    );
                }
                await checkpoint();
            }
        }
    );

    payload.completed_at = new Date().toISOString();
    await checkpoint();
    const durationMs =
        Date.parse(payload.completed_at) - Date.parse(payload.started_at);
    output.appendLine(
        `Complete ${payload.completed_at} (${durationMs} ms): ${JSON.stringify(
            payload.summary
        )}`
    );
    const document = await vscode.workspace.openTextDocument(outputUri);
    await vscode.window.showTextDocument(document, { preview: false });
    vscode.window.showInformationMessage(
        `Pyrx scenario run complete: ${JSON.stringify(payload.summary)}`
    );
}

function activate(context) {
    const output = vscode.window.createOutputChannel("Pyrx Scenario Runner");
    context.subscriptions.push(output);
    context.subscriptions.push(
        vscode.commands.registerCommand("pyrxScenarioRunner.runAll", () =>
            runAll(context, output).catch((error) => {
                output.appendLine(error instanceof Error ? error.stack : String(error));
                output.show(true);
                vscode.window.showErrorMessage(
                    `Pyrx scenario runner failed: ${
                        error instanceof Error ? error.message : String(error)
                    }`
                );
                throw error;
            })
        )
    );

    const workspace = vscode.workspace.workspaceFolders?.[0];
    if (workspace) {
        const marker = vscode.Uri.joinPath(
            workspace.uri,
            `.pyrx-runner-request-${RUNNER_VERSION}`
        );
        vscode.workspace.fs.stat(marker).then(
            async () => {
                await vscode.workspace.fs.delete(marker);
                await new Promise((resolve) => setTimeout(resolve, 2000));
                try {
                    await runAll(context, output);
                } catch (error) {
                    const message =
                        error instanceof Error
                            ? error.stack || error.message
                            : String(error);
                    output.appendLine(message);
                    output.show(true);
                    const errorDir = vscode.Uri.joinPath(
                        workspace.uri,
                        ".pyrx-scenario-results"
                    );
                    await vscode.workspace.fs.createDirectory(errorDir);
                    await vscode.workspace.fs.writeFile(
                        vscode.Uri.joinPath(
                            errorDir,
                            `runner-error-${RUNNER_VERSION}.txt`
                        ),
                        Buffer.from(message)
                    );
                    vscode.window.showErrorMessage(
                        `Pyrx scenario runner failed: ${
                            error instanceof Error
                                ? error.message
                                : String(error)
                        }`
                    );
                }
            },
            () => {}
        );
    }
}

function deactivate() {}

module.exports = { activate, deactivate };

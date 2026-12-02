param(
    [Parameter(Mandatory = $true)]
    [int]$ProcessId,

    [string]$DteVersion = "18.0"
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[System.Reflection.Assembly]::LoadWithPartialName("EnvDTE") | Out-Null

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

public static class RotHelper
{
    [DllImport("ole32.dll")]
    private static extern int GetRunningObjectTable(int reserved, out IRunningObjectTable table);

    [DllImport("ole32.dll")]
    private static extern int CreateBindCtx(int reserved, out IBindCtx context);

    public static object GetDte(int processId, string dteVersion)
    {
        IRunningObjectTable table;
        IBindCtx context;
        Marshal.ThrowExceptionForHR(GetRunningObjectTable(0, out table));
        Marshal.ThrowExceptionForHR(CreateBindCtx(0, out context));

        IEnumMoniker enumerator;
        table.EnumRunning(out enumerator);
        enumerator.Reset();

        string expected = "!VisualStudio.DTE." + dteVersion + ":" + processId;
        IMoniker[] monikers = new IMoniker[1];
        while (enumerator.Next(1, monikers, IntPtr.Zero) == 0)
        {
            string name;
            monikers[0].GetDisplayName(context, null, out name);
            if (name == expected)
            {
                object value;
                table.GetObject(monikers[0], out value);
                return value;
            }
        }

        return null;
    }
}
"@

$dte = [RotHelper]::GetDte($ProcessId, $DteVersion)
if ($null -eq $dte) {
    throw "Visual Studio DTE $DteVersion was not found for PID $ProcessId."
}

function Write-Result {
    param([hashtable]$Value)
    [Console]::Out.WriteLine(($Value | ConvertTo-Json -Compress -Depth 8))
    [Console]::Out.Flush()
}

function Invoke-DteCommand {
    param(
        [string]$Name,
        [string]$Argument = ""
    )

    $command = $dte.Commands.Item($Name)
    if (-not [bool]$command.IsAvailable) {
        throw "Command unavailable: $Name"
    }

    $lastError = $null
    for ($attempt = 0; $attempt -lt 4; $attempt++) {
        try {
            $dte.ExecuteCommand($Name, $Argument)
            return
        }
        catch {
            $lastError = $_
            Start-Sleep -Milliseconds (200 * ($attempt + 1))
        }
    }
    throw $lastError
}

$activePath = $null
while ($null -ne ($line = [Console]::In.ReadLine())) {
    if ([string]::IsNullOrWhiteSpace($line)) {
        continue
    }

    try {
        $request = $line | ConvertFrom-Json
        switch ($request.action) {
            "activate" {
                $path = [string]$request.path
                $dte.MainWindow.Activate()
                if ($activePath -ne $path -or -not $dte.ActiveDocument) {
                    $window = $dte.ItemOperations.OpenFile($path)
                    $window.Activate()
                    $activePath = $path
                }
                else {
                    $dte.ActiveWindow.Activate()
                }
                Write-Result @{
                    ok = $true
                    changedFile = ($activePath -eq $path)
                    activeDocument = $dte.ActiveDocument.FullName
                }
            }
            "position" {
                $selection = $dte.ActiveDocument.Selection
                $selection.MoveToLineAndOffset(
                    [int]$request.line,
                    [int]$request.column,
                    $false
                )
                Write-Result @{ ok = $true }
            }
            "select" {
                $selection = $dte.ActiveDocument.Selection
                $selection.MoveToLineAndOffset(
                    [int]$request.startLine,
                    [int]$request.startColumn,
                    $false
                )
                $selection.MoveToLineAndOffset(
                    [int]$request.endLine,
                    [int]$request.endColumn,
                    $true
                )
                Write-Result @{ ok = $true }
            }
            "insert" {
                $dte.ActiveDocument.Selection.Insert([string]$request.text)
                Write-Result @{ ok = $true }
            }
            "command" {
                $argument = if ($null -eq $request.argument) {
                    ""
                }
                else {
                    [string]$request.argument
                }
                Invoke-DteCommand -Name ([string]$request.name) -Argument $argument
                Write-Result @{ ok = $true }
            }
            "undo" {
                Invoke-DteCommand -Name "Edit.Undo"
                Write-Result @{ ok = $true }
            }
            "save" {
                $dte.ActiveDocument.Save()
                Write-Result @{ ok = $true }
            }
            "status" {
                Write-Result @{
                    ok = $true
                    version = $dte.Version
                    edition = $dte.Edition
                    workspace = $dte.Solution.FullName
                    activeDocument = if ($dte.ActiveDocument) {
                        $dte.ActiveDocument.FullName
                    }
                    else {
                        $null
                    }
                }
            }
            "stop" {
                Write-Result @{ ok = $true }
                break
            }
            default {
                Write-Result @{
                    ok = $false
                    error = "Unknown action: $($request.action)"
                }
            }
        }
    }
    catch {
        Write-Result @{
            ok = $false
            error = $_.Exception.Message
        }
    }

    if ($request.action -eq "stop") {
        break
    }
}

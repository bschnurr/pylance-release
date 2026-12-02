param(
    [string]$OutputPath = (Join-Path $PSScriptRoot "pyrx-scenario-runner-0.2.7.vsix")
)

$ErrorActionPreference = "Stop"
$stage = Join-Path $PSScriptRoot ".vsix-stage"
$archive = [System.IO.Path]::ChangeExtension($OutputPath, ".zip")

if (Test-Path $stage) {
    Remove-Item -Recurse -Force $stage
}
if (Test-Path $archive) {
    Remove-Item -Force $archive
}
if (Test-Path $OutputPath) {
    Remove-Item -Force $OutputPath
}

$extension = New-Item -ItemType Directory -Path (Join-Path $stage "extension")
Copy-Item (Join-Path $PSScriptRoot "package.json") $extension.FullName
Copy-Item (Join-Path $PSScriptRoot "extension.js") $extension.FullName
Copy-Item (Join-Path $PSScriptRoot "README.md") (Join-Path $extension.FullName "readme.md")

$manifest = @'
<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata>
    <Identity Language="en-US" Id="pyrx-scenario-runner" Version="0.2.7" Publisher="pyrx-local" />
    <DisplayName>Pyrx Scenario Runner</DisplayName>
    <Description xml:space="preserve">Runs Pylance testing/single scenarios through VS Code provider APIs.</Description>
    <Tags>python,pylance,testing</Tags>
    <Categories>Testing</Categories>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="^1.90.0" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace" />
      <Property Id="Microsoft.VisualStudio.Code.ExecutesCode" Value="true" />
    </Properties>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code" />
  </Installation>
  <Dependencies />
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/readme.md" Addressable="true" />
  </Assets>
</PackageManifest>
'@

$contentTypes = @'
<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="vsixmanifest" ContentType="text/xml" />
  <Default Extension="json" ContentType="application/json" />
  <Default Extension="js" ContentType="application/javascript" />
  <Default Extension="md" ContentType="text/markdown" />
</Types>
'@

Set-Content -LiteralPath (Join-Path $stage "extension.vsixmanifest") -Value $manifest -Encoding utf8
Set-Content -LiteralPath (Join-Path $stage "[Content_Types].xml") -Value $contentTypes -Encoding utf8

Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($stage, $archive)
Move-Item $archive $OutputPath
Remove-Item -Recurse -Force $stage

Write-Output $OutputPath

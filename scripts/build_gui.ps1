<#
.SYNOPSIS
    Build the wxexport GUI into a standalone Windows installer with `flet build`.

.DESCRIPTION
    Wraps `flet build windows` with the project's version (read from
    pyproject.toml). All other metadata (product/org/company, app path and
    entry module) is declared in the [tool.flet] section of pyproject.toml.

    Requirements (one-time):
      * Visual Studio 2022 with the "Desktop development with C++" workload
        (provides cl.exe, required by Flutter Windows desktop builds);
      * `pip install "flet>=1.0,<2"`.

    On the first run flet downloads the Flutter SDK (~large) into
    $HOME/flutter; subsequent runs reuse it.

.OUTPUTS
    Build artifacts are written to build\windows (an MSIX installer by default).

.EXAMPLE
    .\scripts\build_gui.ps1
#>

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

# Read version from pyproject.toml ([project].version).
$pyproject = Get-Content (Join-Path $repoRoot "pyproject.toml") -Raw
if ($pyproject -match '(?m)^\s*version\s*=\s*"([^"]+)"') {
    $version = $Matches[1]
} else {
    $version = "0.0.0"
    Write-Warning "Could not parse version from pyproject.toml; using 0.0.0"
}

Write-Host "Building wxexport GUI v$version ..." -ForegroundColor Cyan

flet build windows `
  --python-version 3.12 `
  --build-version $version `
  --yes `
  --log-format plain `
  -o build

if ($LASTEXITCODE -ne 0) {
    Write-Error "flet build failed (exit code $LASTEXITCODE)."
    exit $LASTEXITCODE
}

Write-Host "Done. Artifacts in: build\windows" -ForegroundColor Green

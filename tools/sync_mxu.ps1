# Sync MaaFramework runtime DLLs, interface.json, resource junction, and agent junction into mxu/ for local GUI testing.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$mxu = Join-Path $root "mxu"

if (-not (Test-Path (Join-Path $mxu "mxu.exe"))) {
    Write-Error "mxu/mxu.exe not found. Download MXU release into mxu/ first."
    exit 1
}

$maafwDst = Join-Path $mxu "maafw"
$maafwSrc = Join-Path $root ".venv\Lib\site-packages\maa\bin"
New-Item -ItemType Directory -Path $maafwDst -Force | Out-Null
try {
    Copy-Item -Path (Join-Path $maafwSrc "*") -Destination $maafwDst -Recurse -Force -ErrorAction Stop
} catch {
    Write-Warning "Some DLLs in mxu\maafw are currently locked (mxu.exe may be running); skipping DLL overwrite."
}

Copy-Item -Path (Join-Path $root "assets\interface.json") -Destination (Join-Path $mxu "interface.json") -Force

foreach ($pair in @(
    @{ Link = (Join-Path $mxu "resource"); Target = (Join-Path $root "assets\resource") },
    @{ Link = (Join-Path $mxu "agent"); Target = (Join-Path $root "agent") }
)) {
    if (Test-Path $pair.Link) {
        $item = Get-Item $pair.Link -Force
        if ($item.LinkType) {
            $item.Delete()
        } else {
            Remove-Item -Path $pair.Link -Recurse -Force
        }
    }
    New-Item -ItemType Junction -Path $pair.Link -Target $pair.Target | Out-Null
}

Write-Output "MXU local runtime synced at: $mxu"
Write-Output "If mxu.exe is currently open, please restart it to reload the updated interface.json."

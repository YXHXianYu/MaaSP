# Sync MaaFramework runtime DLLs, interface.json, resource junction, and agent junction into mxu/ for local GUI testing.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$mxu = Join-Path $root "mxu"

$appExe = Join-Path $mxu "MaaSP.exe"
$legacyExe = Join-Path $mxu "mxu.exe"
if (-not (Test-Path $appExe)) {
    if (Test-Path $legacyExe) {
        Rename-Item -Path $legacyExe -NewName "MaaSP.exe"
        Write-Output "Renamed mxu/mxu.exe -> mxu/MaaSP.exe"
    } else {
        Write-Error "mxu/MaaSP.exe (or mxu/mxu.exe) not found. Download MXU release into mxu/ first."
        exit 1
    }
}

$maafwDst = Join-Path $mxu "maafw"
$maafwSrc = Join-Path $root ".venv\Lib\site-packages\maa\bin"
New-Item -ItemType Directory -Path $maafwDst -Force | Out-Null
try {
    Copy-Item -Path (Join-Path $maafwSrc "*") -Destination $maafwDst -Recurse -Force -ErrorAction Stop
} catch {
    Write-Warning "Some DLLs in mxu\maafw are currently locked (MaaSP.exe may be running); skipping DLL overwrite."
}

Copy-Item -Path (Join-Path $root "assets\interface.json") -Destination (Join-Path $mxu "interface.json") -Force

# Embed MaaSP.exe Windows icon if rcedit-x64.exe and icon.ico are available
$rcedit = Join-Path $root "deps\tools\rcedit-x64.exe"
$icoPath = Join-Path $root "assets\resource\icon.ico"
if ((Test-Path $rcedit) -and (Test-Path $icoPath)) {
    try {
        & $rcedit $appExe --set-icon $icoPath 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Write-Output "Embedded icon into $appExe"
        } else {
            Write-Warning "rcedit failed (MaaSP.exe may be running); close MaaSP.exe and re-run to update exe icon."
        }
    } catch {
        Write-Warning "Skipping exe icon patch (MaaSP.exe may be running)."
    }
}

# Seed default config with minimizeToTray=true on fresh installations
$cfgDir = Join-Path $mxu "config"
$cfgPath = Join-Path $cfgDir "mxu-MaaSP.json"
if (-not (Test-Path $cfgPath)) {
    New-Item -ItemType Directory -Path $cfgDir -Force | Out-Null
    $defaultCfg = @{
        version = "1.0"
        instances = @()
        settings = @{
            theme = "system"
            accentColor = "emerald"
            skinId = "default"
            skinReducedMotion = $false
            language = "system"
            confirmBeforeDelete = $false
            maxLogsPerInstance = 500
            autoClearLogsOnLaunch = $false
            scheduledUpdateCheckEnabled = $false
            scheduledUpdateCheckTime = "08:00"
            minimizeToTray = $true
            helpImproveSoftware = $true
        }
    } | ConvertTo-Json -Depth 5
    [System.IO.File]::WriteAllText($cfgPath, $defaultCfg, [System.Text.UTF8Encoding]::new($false))
    Write-Output "Created default config with minimizeToTray=true at: $cfgPath"
}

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

Write-Output "MaaSP local runtime synced at: $mxu"
Write-Output "If MaaSP.exe is currently open, please restart it to reload the updated interface.json."

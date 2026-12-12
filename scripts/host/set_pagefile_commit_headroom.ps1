<#
.SYNOPSIS
    Raise the Windows commit limit so an O+V soak and the Windows-native
    30B can coexist. Idempotent; run as Administrator.

.DESCRIPTION
    The soaks die of COMMIT exhaustion, not RAM starvation. Measured
    2026-10-04: llama-server serving qwen3-coder-ov:30b holds ~22 GB of
    commit with ~1 GB resident -- WDDM charges system commit for the VRAM
    allocations. With the desktop baseline (~40 GB) and vmmemWSL during a
    soak (~38 GB), a 100.7 GB limit has no room left (bt-2026-09-26-143412
    died at 107.9/108.1, Event 2004). Commit that is never touched costs
    only disk, so the pagefile is the cheap place to buy the headroom.

    What it does:
      * reads the system drive's pagefile setting (no hardcoded path);
      * computes the target as max(-TargetGiB, current) and caps it so the
        drive keeps -MinFreeDiskGiB free -- it never shrinks a pagefile;
      * if Windows is auto-managing the pagefile it says so and stops
        unless -TakeOverAutoManaged is passed (explicit sizes need the
        automatic mode off);
      * sets InitialSize = MaximumSize = target, so the commit limit rises
        now rather than only after Windows grows the file under pressure;
      * re-reads the commit limit and reports whether a reboot is needed.

    Re-running when already at target changes nothing.

.EXAMPLE
    # elevated PowerShell
    powershell -ExecutionPolicy Bypass -File .\set_pagefile_commit_headroom.ps1 -WhatIf
    powershell -ExecutionPolicy Bypass -File .\set_pagefile_commit_headroom.ps1
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [double]$TargetGiB      = 104.0,
    [double]$MinFreeDiskGiB = 100.0,
    [switch]$TakeOverAutoManaged,
    [string]$LogPath        = (Join-Path $env:LOCALAPPDATA "JARVIS\pagefile_headroom.log")
)

$ErrorActionPreference = "Stop"
$logDir = Split-Path -Parent $LogPath
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }

function Write-Log([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    try { Add-Content -Path $LogPath -Value $line -Encoding utf8 -WhatIf:$false } catch {}
    Write-Output $line
}

function Get-CommitLimitGiB {
    [math]::Round((Get-CimInstance Win32_OperatingSystem).TotalVirtualMemorySize / 1MB, 1)
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) -and -not $WhatIfPreference) {
    Write-Log "REFUSED: not elevated. Re-run from an Administrator PowerShell (or add -WhatIf to preview)."
    exit 2
}

$sysDrive = $env:SystemDrive                      # e.g. C:
$cs       = Get-CimInstance Win32_ComputerSystem
$setting  = Get-CimInstance Win32_PageFileSetting |
            Where-Object { $_.Name -like "$sysDrive*" } | Select-Object -First 1
$disk     = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$sysDrive'"
$before   = Get-CommitLimitGiB

$curMB  = if ($setting) { [int64]$setting.MaximumSize } else { 0 }
$freeMB = [int64]($disk.FreeSpace / 1MB)
Write-Log ("before: commit limit {0} GiB; auto-managed={1}; {2} initial={3} MB max={4} MB; {5} free {6:N0} GiB" -f `
    $before, $cs.AutomaticManagedPagefile, $(if ($setting) { $setting.Name } else { "<no explicit setting>" }),
    $(if ($setting) { $setting.InitialSize } else { 0 }), $curMB, $sysDrive, ($freeMB / 1024))

if ($cs.AutomaticManagedPagefile) {
    if (-not $TakeOverAutoManaged) {
        Write-Log "STOP: Windows is auto-managing the pagefile. Re-run with -TakeOverAutoManaged to switch to an explicit size."
        exit 3
    }
    if ($PSCmdlet.ShouldProcess("Win32_ComputerSystem", "AutomaticManagedPagefile = False")) {
        Set-CimInstance -InputObject $cs -Property @{ AutomaticManagedPagefile = $false }
        Write-Log "auto-managed pagefile switched OFF (explicit size follows)"
    }
}

# Target: never below the current max (no shrinking); never so large the
# drive drops under MinFreeDiskGiB. Growth counts only what is NEW on disk.
$wantMB   = [int64]([math]::Max($TargetGiB * 1024, $curMB))
$growthMB = $wantMB - $(if ($setting) { [int64]$setting.InitialSize } else { 0 })
$roomMB   = $freeMB - [int64]($MinFreeDiskGiB * 1024)
if ($growthMB -gt $roomMB) {
    $wantMB = [int64]($wantMB - ($growthMB - [math]::Max($roomMB, 0)))
    Write-Log ("capped by disk: target lowered to {0:N1} GiB to keep {1} GiB free on {2}" -f ($wantMB / 1024), $MinFreeDiskGiB, $sysDrive)
}

if ($setting -and [int64]$setting.InitialSize -eq $wantMB -and [int64]$setting.MaximumSize -eq $wantMB) {
    Write-Log ("no change: {0} already {1:N1} GiB fixed; commit limit {2} GiB" -f $setting.Name, ($wantMB / 1024), $before)
    exit 0
}
if ($wantMB -le $curMB -and $setting -and [int64]$setting.InitialSize -ge $wantMB) {
    Write-Log "no change: current pagefile already at or above target"
    exit 0
}

if ($PSCmdlet.ShouldProcess("$sysDrive\pagefile.sys", ("fixed size {0} MB" -f $wantMB))) {
    if (-not $setting) {
        $setting = New-CimInstance -ClassName Win32_PageFileSetting -Property @{ Name = "$sysDrive\pagefile.sys" }
    }
    Set-CimInstance -InputObject $setting -Property @{ InitialSize = [uint32]$wantMB; MaximumSize = [uint32]$wantMB }
    $after = Get-CommitLimitGiB
    Write-Log ("set: {0} initial=max={1} MB" -f $setting.Name, $wantMB)
    if ($after -gt $before + 1) {
        Write-Log ("live: commit limit {0} -> {1} GiB, no reboot needed" -f $before, $after)
    } else {
        Write-Log ("commit limit still {0} GiB -- REBOOT to apply (expected ~{1:N0} GiB)" -f $after,
            ((Get-CimInstance Win32_OperatingSystem).TotalVisibleMemorySize / 1MB + $wantMB / 1024))
    }
}

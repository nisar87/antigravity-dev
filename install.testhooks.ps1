# Simulated installer test hooks for install.ps1.
# Dot-sourced ONLY when AGYINST_TEST=1 and present next to install.ps1.
# Stripped completely from dist/install.ps1 by tools/make_release.py.

function Test-PlatformSupported {
    if ($env:AGYINST_FAKE_ROOT -and $env:AGYINST_FAKE_OS_FAIL -eq "1") { return $false }
    return ([Environment]::Is64BitOperatingSystem -and [Environment]::OSVersion.Version.Major -ge 10)
}

function Get-ToolCandidates([string]$Tool) {
    if ($Tool -eq "winget" -and $env:AGYINST_FORCE_NO_WINGET -eq "1") { return @() }
    $envKey = "AGYINST_" + $Tool.ToUpperInvariant()
    $envVal = [Environment]::GetEnvironmentVariable($envKey)
    if ($null -ne $envVal) {
        if ([string]::IsNullOrWhiteSpace($envVal)) { return @() }
        return @($envVal.Trim())
    }
    $cands = @()
    $fakeRoot = $env:AGYINST_FAKE_ROOT
    if (-not [string]::IsNullOrWhiteSpace($fakeRoot)) {
        foreach ($sub in @("bin", "")) {
            $dir = if ($sub) { Join-Path $fakeRoot $sub } else { $fakeRoot }
            foreach ($ext in @(".cmd", ".exe", ".bat", "")) {
                $p = Join-Path $dir ($Tool + $ext)
                if (Test-Path -LiteralPath $p -PathType Leaf) { $cands += $p }
            }
        }
        if ($Tool -eq "python") {
            $stub = Join-Path (Join-Path $fakeRoot "WindowsApps") "python.exe"
            if (Test-Path -LiteralPath $stub -PathType Leaf) { $cands += $stub }
        }
        return $cands
    }
    $cmds = Get-Command $Tool -All -ErrorAction SilentlyContinue
    if ($cmds) { foreach ($c in $cmds) { if ($c.Source) { $cands += $c.Source } } }
    return ($cands | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -Unique)
}

function Test-ClaudeSigner([string]$Path) {
    if ($env:AGYINST_FAKE_ROOT -and $env:AGYINST_FAKE_CLAUDE_SIGNER) {
        return ($env:AGYINST_FAKE_CLAUDE_SIGNER -match [regex]::Escape($ClaudeSigner))
    }
    $sig = Get-AuthenticodeSignature -FilePath $Path
    return ($sig.Status -eq "Valid" -and $null -ne $sig.SignerCertificate -and ($sig.SignerCertificate.Subject -match [regex]::Escape($ClaudeSigner)))
}

function Test-ClaudeDesktopInstalled([string]$WingetExe = "") {
    if ($env:AGYINST_FAKE_DESKTOP_INSTALLED -eq "1") { return "MSIX Claude_fake (18.57950.2)" }
    if ($env:AGYINST_FAKE_DESKTOP_INSTALLED -eq "0") { return $null }
    $fakeRoot = $env:AGYINST_FAKE_ROOT
    if (-not [string]::IsNullOrWhiteSpace($fakeRoot)) {
        $wa = Join-Path $fakeRoot "WindowsApps"
        if (Test-Path -LiteralPath $wa -PathType Container) {
            $msix = Get-ChildItem -Path $wa -Filter "Claude_*" -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($msix) { return ("MSIX {0}" -f $msix.Name) }
        }
        $la = Join-Path $fakeRoot "AnthropicClaude"
        if (Test-Path -LiteralPath $la -PathType Container) { return $la }
        if ($WingetExe) {
            try {
                $wl = (& $WingetExe list --id "Anthropic.Claude" --exact --disable-interactivity 2>&1 | Out-String)
                if ($LASTEXITCODE -eq 0 -and $wl -match 'Anthropic\.Claude') { return "winget:Anthropic.Claude" }
            } catch {}
        }
        return $null
    }
    return $null
}

function Get-ReleaseArchiveFile([string]$DestZip) {
    if ($env:AGYINST_FAKE_ROOT -and $env:AGYINST_ARCHIVE_PATH) {
        Copy-Item -LiteralPath $env:AGYINST_ARCHIVE_PATH -Destination $DestZip -Force
        return
    }
    Invoke-WebRequest -Uri $ReleaseArchiveUrl -OutFile $DestZip -UseBasicParsing
}

function Get-VendorClaudeInstaller([string]$DestScript) {
    if ($env:AGYINST_FAKE_ROOT -and $env:AGYINST_CLAUDE_INSTALLER) {
        Copy-Item -LiteralPath $env:AGYINST_CLAUDE_INSTALLER -Destination $DestScript -Force
        return
    }
    Invoke-WebRequest -Uri $ClaudeInstallerUrl -OutFile $DestScript -UseBasicParsing
}

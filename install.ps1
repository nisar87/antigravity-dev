[CmdletBinding()]
param([switch]$Yes, [switch]$DryRun, [string]$InstallDir = "", [string]$Tag = "v0.10.0", [string]$ArchivePath = "")

function Invoke-AntigravityDevInstall {
    param([switch]$Yes, [switch]$DryRun, [string]$InstallDir = "", [string]$Tag = "v0.10.0", [string]$ArchivePath = "")
    $ErrorActionPreference = "Stop"; $ProgressPreference = "SilentlyContinue"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $PluginTag = if ($Tag) { $Tag } else { "v0.10.0" }
    $ReleaseArchiveUrl = "https://github.com/nisar87/antigravity-dev/releases/download/$PluginTag/antigravity-dev-$PluginTag.zip"
    $ReleaseArchiveSha256 = "__RELEASE_ARCHIVE_SHA256__"
    $ClaudeInstallerUrl = "https://claude.ai/install.ps1"
    $ClaudeSigner = "Anthropic, PBC"

    $WingetPins = @(
        @{ Tool = "python";  Name = "Python 3.12";           Id = "Python.Python.3.12";    Version = "3.12.10" }
        @{ Tool = "git";     Name = "Git";                   Id = "Git.Git";               Version = "2.56.1" }
        @{ Tool = "uv";      Name = "uv";                    Id = "astral-sh.uv";          Version = "0.13.14" }
        @{ Tool = "agy";     Name = "Antigravity CLI (agy)"; Id = "Google.AntigravityCLI"; Version = "1.5.27" }
        @{ Tool = "claude";  Name = "Claude Code";           Id = "Anthropic.ClaudeCode";  Version = "2.1.332" }
        @{ Tool = "desktop"; Name = "Claude Desktop";        Id = "Anthropic.Claude";      Version = "18.57950.2" }
    )

    function Test-PlatformSupported { return ([Environment]::Is64BitOperatingSystem -and [Environment]::OSVersion.Version.Major -ge 10) }

    function Get-ToolCandidates([string]$Tool) {
        $cands = @()
        $cmds = Get-Command $Tool -All -ErrorAction SilentlyContinue
        if ($cmds) { foreach ($c in $cmds) { if ($c.Source) { $cands += $c.Source } } }
        $la = $env:LOCALAPPDATA; $up = $env:USERPROFILE; $pf = $env:ProgramFiles
        switch ($Tool) {
            "claude" { $cands += @((Join-Path $la "Programs\claude\claude.exe"), (Join-Path $la "AnthropicClaude\claude.exe"), (Join-Path $up ".local\bin\claude.exe")) }
            "python" { $cands += @((Join-Path $la "Programs\Python\Python312\python.exe"), (Join-Path $pf "Python312\python.exe"), "C:\Python312\python.exe") }
            "git"    { $cands += @((Join-Path $pf "Git\cmd\git.exe")) }
            "uv"     { $cands += @((Join-Path $up ".local\bin\uv.exe")) }
            "agy"    { $cands += @((Join-Path $la "agy\bin\agy.exe")) }
        }
        if ($la) { $cands += (Join-Path $la "Microsoft\WinGet\Links\$Tool.exe") }
        return ($cands | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -Unique)
    }

    function Test-WorkingTool([string]$Tool) {
        foreach ($p in @(Get-ToolCandidates $Tool)) {
            if ($Tool -eq "python" -and $p -match '[\\/]Microsoft[\\/]WindowsApps[\\/]') { continue }
            try {
                $outText = (& $p --version 2>&1 | Out-String).Trim()
                if ($LASTEXITCODE -ne 0) { continue }
                if ($Tool -eq "python") {
                    if ($outText -match 'Microsoft Store') { continue }
                    $pyVer = (& $p -B -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>&1 | Out-String).Trim()
                    if ($LASTEXITCODE -ne 0 -or $pyVer -notmatch '^(\d+)\.(\d+)\.(\d+)$') { continue }
                    if ([int]$Matches[1] -lt 3 -or ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -lt 12)) { continue }
                }
                return @{ Tool = $Tool; Path = $p; Version = ($outText -split "`r?`n")[0] }
            } catch { continue }
        }
        return $null
    }

    function Test-ClaudeSigner([string]$Path) {
        $sig = Get-AuthenticodeSignature -FilePath $Path
        return ($sig.Status -eq "Valid" -and $null -ne $sig.SignerCertificate -and ($sig.SignerCertificate.Subject -match [regex]::Escape($ClaudeSigner)))
    }
    function Test-ClaudeDesktopInstalled([string]$WingetExe = "") {
        try {
            $pkg = Get-AppxPackage -Name "Claude*" -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($pkg) { return ("MSIX {0} ({1})" -f $pkg.PackageFamilyName, $pkg.Version) }
        } catch {}
        $laDir = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA "AnthropicClaude" } else { "" }
        if ($laDir -and (Test-Path -LiteralPath $laDir -PathType Container)) {
            $exe = Get-ChildItem -Path $laDir -Filter "claude*.exe" -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($exe) { return $exe.FullName }
            return $laDir
        }
        if ($WingetExe) {
            try {
                $wl = (& $WingetExe list --id "Anthropic.Claude" --exact --disable-interactivity 2>&1 | Out-String)
                if ($LASTEXITCODE -eq 0 -and $wl -match 'Anthropic\.Claude') { return "winget:Anthropic.Claude" }
            } catch {}
        }
        return $null
    }

    function Get-ReleaseArchiveFile([string]$DestZip) { Invoke-WebRequest -Uri $ReleaseArchiveUrl -OutFile $DestZip -UseBasicParsing }
    function Get-VendorClaudeInstaller([string]$DestScript) { Invoke-WebRequest -Uri $ClaudeInstallerUrl -OutFile $DestScript -UseBasicParsing }
    function Test-ArchiveSha256([string]$Path) {
        if ($ReleaseArchiveSha256 -notmatch '^[0-9a-fA-F]{64}$') { throw "Release archive SHA-256 is not embedded; build install.ps1 via tools/make_release.py." }
        $sha = [System.Security.Cryptography.SHA256]::Create(); $st = [IO.File]::OpenRead($Path)
        try { $actual = ([BitConverter]::ToString($sha.ComputeHash($st)) -replace '-', '').ToLowerInvariant() } finally { $st.Dispose(); $sha.Dispose() }
        if ($actual -ne $ReleaseArchiveSha256.ToLowerInvariant()) { throw ("Release archive SHA-256 mismatch! expected={0} actual={1}" -f $ReleaseArchiveSha256, $actual) }
    }

    # __TEST_HOOKS_BEGIN__
    if ($env:AGYINST_TEST -eq "1" -and $PSCommandPath) {
        $hooksPath = Join-Path (Split-Path $PSCommandPath -Parent) "install.testhooks.ps1"
        if (Test-Path -LiteralPath $hooksPath -PathType Leaf) { . $hooksPath }
    }
    # __TEST_HOOKS_END__

    try {
        if (-not (Test-PlatformSupported)) {
            Write-Host "Error: Unsupported platform: Windows 10/11 x64 is required." -ForegroundColor Red
            return 1
        }
        $wingetCands = @(Get-ToolCandidates "winget")
        $wingetExe = if ($wingetCands.Count -gt 0) { $wingetCands[0] } else { "" }
        $pinByTool = @{}
        foreach ($spec in $WingetPins) { $pinByTool[$spec.Tool] = $spec }

        $found = @{}; $missingWinget = @(); $claudeViaVendor = $false
        foreach ($tool in @("python", "git", "uv", "agy", "claude")) {
            $info = Test-WorkingTool $tool
            if ($info) { $found[$tool] = $info }
            elseif ($tool -eq "claude" -and -not $wingetExe) { $claudeViaVendor = $true }
            else { $missingWinget += $pinByTool[$tool] }
        }
        $desktopLoc = Test-ClaudeDesktopInstalled $wingetExe
        if ($desktopLoc) { $found["desktop"] = @{ Tool = "desktop"; Path = $desktopLoc; Version = "installed" } }
        else { $missingWinget += $pinByTool["desktop"] }

        $targetDataDir = if ($InstallDir) { $InstallDir } elseif ($env:AGYCTL_DATA_DIR) { $env:AGYCTL_DATA_DIR } else { Join-Path $env:USERPROFILE ".antigravity-dev" }
        $targetSettings = if ($env:AGYCTL_SETTINGS) { $env:AGYCTL_SETTINGS } elseif ($env:CLAUDE_CONFIG_DIR) { Join-Path $env:CLAUDE_CONFIG_DIR "settings.json" } else { Join-Path $env:USERPROFILE ".claude\settings.json" }
        $claudeCfgDir = if ($env:CLAUDE_CONFIG_DIR) { $env:CLAUDE_CONFIG_DIR } else { Split-Path $targetSettings -Parent }
        $existingVer = ""; $ipFile = Join-Path $claudeCfgDir "plugins\installed_plugins.json"
        if (Test-Path -LiteralPath $ipFile -PathType Leaf) {
            try { $ent = ((Get-Content -LiteralPath $ipFile -Raw | ConvertFrom-Json).plugins."antigravity-dev@antigravity-dev"); if ($ent -and $ent[0].version) { $existingVer = [string]$ent[0].version } } catch {}
        }
        $hasManifest = Test-Path -LiteralPath (Join-Path $targetDataDir "setup-manifest.json") -PathType Leaf
        $jFile = Join-Path $targetDataDir "install\journal.json"; $jState = ""; $jTag = ""
        if (Test-Path -LiteralPath $jFile -PathType Leaf) {
            try { $jo = Get-Content -LiteralPath $jFile -Raw | ConvertFrom-Json; $jState = [string]$jo.state; $jTag = [string]$jo.tag } catch {}
        }
        $isUpgrade = (($existingVer -or $hasManifest) -and -not $jState) -or ($jState -eq "completed" -and $jTag -and $jTag -ne $PluginTag)
        Write-Host "=== Antigravity Dev Installer ($PluginTag) ==="
        if ($isUpgrade) {
            $dispVer = if ($existingVer) { $existingVer } else { "0.9.0" }
            Write-Host ("  [UPGRADE] Existing antigravity-dev {0} detected -> upgrading in place to {1}" -f $dispVer, $PluginTag)
            Write-Host "  - Preserves unrelated settings.json keys, permissions, other plugins/marketplaces, non-managed env, and auth files"
        }
        Write-Host "Prerequisites already installed (will be reused):"
        if ($found.Count -eq 0) { Write-Host "  (none)" }
        foreach ($k in @("desktop", "claude", "python", "git", "uv", "agy")) {
            if ($found.ContainsKey($k)) { Write-Host ("  [REUSE] {0}: {1} ({2})" -f $k, $found[$k].Version, $found[$k].Path) }
        }
        Write-Host "Prerequisites to install:"
        if (-not $claudeViaVendor -and $missingWinget.Count -eq 0) { Write-Host "  (none)" }
        foreach ($spec in $missingWinget) {
            Write-Host ("  [INSTALL] {0} | source: winget id {1} --version {2} --exact" -f $spec.Name, $spec.Id, $spec.Version)
        }
        if ($claudeViaVendor) {
            Write-Host ("  [INSTALL] Claude Code | source: {0} (winget fallback) | signer: {1}" -f $ClaudeInstallerUrl, $ClaudeSigner)
        }
        Write-Host "Plugin and configuration changes:"
        Write-Host "  - Marketplaces: agent-delegation-mcp (artcar12/agent-delegation-mcp), antigravity-dev ($PluginTag)"
        Write-Host "  - Plugins (--scope user -y): antigravity-dev@antigravity-dev, agent-delegation@agent-delegation-mcp"
        Write-Host "  - Build agy-guard.exe from source + self-test in: $targetDataDir\bin\agy-guard.exe"
        Write-Host "  - Managed env keys in settings.json ($targetSettings) and HKCU user env sync (if conflicting/missing, backed up for uninstall): AGY_BIN, AGY_MCP_MODEL, AGENT_MCP_QUOTA_CHECK_TIMEOUT, MCP_TIMEOUT, AGY_MCP_FATAL_PATTERNS, AGY_GUARD_FORCE_JSON"
        Write-Host "  - Launcher ($targetDataDir\bin\antigravity-dev.cmd) + Start-menu shortcut (Antigravity Dev)"

        if ($DryRun) { Write-Host "Dry-run complete; no changes made."; return 0 }
        if (-not $Yes) {
            $ans = Read-Host "Proceed with installation? [y/N]"
            if ($ans -notmatch '^(?i)y(es)?$') { Write-Host "Installation cancelled by user; no changes made."; return 1 }
        }

        $tmpDir = Join-Path ([IO.Path]::GetTempPath()) ("agyinst-" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
        New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null
        try {
            $tmpZip = Join-Path $tmpDir "antigravity-dev.zip"
            if ($ArchivePath) { if (-not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) { throw "Release archive not found: $ArchivePath" }; Copy-Item -LiteralPath $ArchivePath -Destination $tmpZip -Force; Test-ArchiveSha256 $tmpZip }
            if ($missingWinget.Count -gt 0) {
                if (-not $wingetExe) {
                    $items = ($missingWinget | ForEach-Object { "  - $($_.Name) (winget id: $($_.Id) --version $($_.Version))" }) -join "`n"
                    throw "winget was not found (in Windows Sandbox or older Windows, install 'App Installer' from Microsoft Store). Install these missing prerequisites manually and re-run:`n$items"
                }
                foreach ($spec in $missingWinget) {
                    Write-Host ("Installing {0} ({1} == {2})..." -f $spec.Name, $spec.Id, $spec.Version)
                    & $wingetExe install --id $spec.Id --version $spec.Version --exact --source winget --silent --disable-interactivity --accept-package-agreements --accept-source-agreements | Out-Host
                    if ($LASTEXITCODE -ne 0) { throw ("winget install failed for {0} (rc={1})" -f $spec.Id, $LASTEXITCODE) }
                    if ($spec.Tool -eq "desktop") {
                        $dLoc = Test-ClaudeDesktopInstalled $wingetExe
                        if (-not $dLoc) { throw "Claude Desktop was not detected after winget install." }
                        $found["desktop"] = @{ Tool = "desktop"; Path = $dLoc; Version = "installed" }
                    } else {
                        $recheck = Test-WorkingTool $spec.Tool
                        if (-not $recheck) { throw ("{0} was not detected after winget install." -f $spec.Tool) }
                        if ($spec.Tool -eq "claude" -and -not (Test-ClaudeSigner $recheck.Path)) {
                            throw ("Refusing claude executable: Authenticode signer check failed for {0}" -f $recheck.Path)
                        }
                        $found[$spec.Tool] = $recheck
                    }
                }
            }
            if ($claudeViaVendor) {
                $tmpClaude = Join-Path $tmpDir "claude-install.ps1"
                Get-VendorClaudeInstaller $tmpClaude
                & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $tmpClaude | Out-Host
                if ($LASTEXITCODE -ne 0) { throw ("Claude Code installer failed (rc={0})" -f $LASTEXITCODE) }
                $claudeInfo = Test-WorkingTool "claude"
                if (-not $claudeInfo) { throw "claude executable not found after installation." }
                if (-not (Test-ClaudeSigner $claudeInfo.Path)) {
                    throw ("Refusing claude executable: Authenticode signer check failed for {0}" -f $claudeInfo.Path)
                }
                $found["claude"] = $claudeInfo
            }

            if (-not $ArchivePath) { Get-ReleaseArchiveFile $tmpZip; Test-ArchiveSha256 $tmpZip }

            $extractDir = Join-Path $tmpDir "extracted"
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            [System.IO.Compression.ZipFile]::ExtractToDirectory($tmpZip, $extractDir)
            $ctlMatch = Get-ChildItem -Path $extractDir -Filter "agyctl.py" -Recurse -File | Where-Object { $_.FullName -match 'plugins[\\/]antigravity-dev[\\/]tools[\\/]agyctl\.py$' } | Select-Object -First 1
            if (-not $ctlMatch) { throw "Extracted release archive does not contain plugins/antigravity-dev/tools/agyctl.py" }
            $agyctlPath = $ctlMatch.FullName
            $pluginRoot = Split-Path (Split-Path $agyctlPath -Parent) -Parent
            $repoExtracted = Split-Path (Split-Path $pluginRoot -Parent) -Parent

            $pyExe = $found["python"].Path
            $env:AGYCTL_CLAUDE = $found["claude"].Path; $env:AGYCTL_GIT = $found["git"].Path
            $env:AGYCTL_UV = $found["uv"].Path; $env:AGYCTL_AGY = $found["agy"].Path

            $ctlArgs = @("-B", $agyctlPath, "install", "--yes-consented", "--tag", $PluginTag, "--marketplace-source", $repoExtracted, "--plugin-root", $pluginRoot)
            if ($isUpgrade) { $ctlArgs += "--upgrade" }
            if ($InstallDir) { $env:AGYCTL_DATA_DIR = $InstallDir; $ctlArgs += @("--data-dir", $InstallDir) }
            & $pyExe @ctlArgs | Out-Host
            if ($LASTEXITCODE -ne 0) { return $LASTEXITCODE }
            $drArgs = @("-B", $agyctlPath, "desktop-restart"); if ($InstallDir) { $drArgs += @("--data-dir", $InstallDir) }
            & $pyExe @drArgs | Out-Host
            Write-Host "Installation complete. Launch anytime with 'antigravity-dev' or 'Antigravity Dev' in the Start Menu."
            return 0
        } finally {
            if (Test-Path -LiteralPath $tmpDir) { Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue }
        }
    } catch {
        Write-Host ("Error: " + $_.Exception.Message) -ForegroundColor Red
        return 1
    }
}

$rc = Invoke-AntigravityDevInstall -Yes:$Yes -DryRun:$DryRun -InstallDir:$InstallDir -Tag:$Tag -ArchivePath:$ArchivePath
if ($rc -is [array]) { $rc = [int]$rc[-1] } else { $rc = [int]$rc }
$global:LASTEXITCODE = $rc
if ($PSCommandPath -and $MyInvocation.InvocationName -ne ".") { exit $rc }

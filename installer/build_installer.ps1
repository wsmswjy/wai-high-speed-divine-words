param(
    [Parameter(Mandatory = $true)]
    [string]$PortableZip,

    [string]$OutputExe = "wai-high-speed-divine-words-v1.1.5-windows-x64-setup.exe",
    [switch]$SmokeTest
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$sourceCs = Join-Path $scriptDir "Installer.cs"
$manifest = Join-Path $scriptDir "app.manifest"

if (-not (Test-Path -LiteralPath $PortableZip)) {
    throw "Portable zip not found: $PortableZip"
}
$portableFull = (Resolve-Path -LiteralPath $PortableZip).Path

$cscCandidates = @(
    (Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    (Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe")
)
$csc = $cscCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $csc) {
    throw "Could not find .NET Framework 4.x csc.exe under $env:WINDIR\Microsoft.NET"
}

$outFull = [System.IO.Path]::GetFullPath($OutputExe)
$outDir = Split-Path -Parent $outFull
if (-not [string]::IsNullOrEmpty($outDir)) {
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
}

Write-Host "Building $outFull with $csc ..."
& $csc `
    /nologo `
    /optimize+ `
    /platform:x64 `
    /target:winexe `
    /utf8output `
    "/win32manifest:$manifest" `
    "/out:$outFull" `
    "/resource:$portableFull,WaiPreview.payload.zip" `
    /r:System.dll `
    /r:System.Drawing.dll `
    /r:System.Windows.Forms.dll `
    /r:System.IO.Compression.dll `
    /r:System.IO.Compression.FileSystem.dll `
    "$sourceCs"

if ($LASTEXITCODE -ne 0) {
    throw "csc.exe failed with exit code $LASTEXITCODE"
}

$setupHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $outFull).Hash
$portableHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $portableFull).Hash
$sumsPath = Join-Path $outDir "SHA256SUMS.txt"
$sumsContent = @(
    "$portableHash  $(Split-Path -Leaf $portableFull)"
    "$setupHash  $(Split-Path -Leaf $outFull)"
) -join "`r`n"
[System.IO.File]::WriteAllText($sumsPath, $sumsContent + "`r`n", (New-Object System.Text.UTF8Encoding($false)))

Write-Host "Built: $outFull"
Write-Host "SHA256: $setupHash"
Write-Host "Checksums written: $sumsPath"

if ($SmokeTest) {
    $smokeDir = Join-Path $outDir "smoke_install_中文测试"
    if (Test-Path -LiteralPath $smokeDir) {
        Remove-Item -LiteralPath $smokeDir -Recurse -Force
    }
    Write-Host "Running silent smoke install into non-ASCII path: $smokeDir"
    $proc = Start-Process -FilePath $outFull -ArgumentList "/S", "/DIR=`"$smokeDir`"", "/NODESKTOP", "/NOSTARTMENU", "/NOREG" -Wait -PassThru
    if ($proc.ExitCode -ne 0) {
        throw "Smoke install failed with exit code $($proc.ExitCode)"
    }
    $py = Join-Path $smokeDir "python\python.exe"
    $entry = Join-Path $smokeDir "csp_preview.py"
    if (-not (Test-Path -LiteralPath $py) -or -not (Test-Path -LiteralPath $entry)) {
        throw "Smoke install missing expected runtime files."
    }
    & $py $entry --help | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Bundled python --help failed in non-ASCII install dir."
    }
    Write-Host "Running silent smoke uninstall..."
    $uninst = Join-Path $smokeDir "uninstall.exe"
    $uproc = Start-Process -FilePath $uninst -ArgumentList "/UNINSTALL", "/S" -Wait -PassThru
    if ($uproc.ExitCode -ne 0) {
        throw "Smoke uninstall failed with exit code $($uproc.ExitCode)"
    }
    Start-Sleep -Seconds 4
    if (Test-Path -LiteralPath $smokeDir) {
        Write-Warning "Smoke directory still exists after 4s (check antivirus/locks): $smokeDir"
    } else {
        Write-Host "Smoke install + non-ASCII path + silent uninstall PASSED."
    }
}

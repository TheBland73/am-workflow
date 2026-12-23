$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$source = Join-Path $PSScriptRoot 'start-launcher.cs'
$icon = Join-Path $projectRoot 'src\desktop\resources\icon.ico'
$output = Join-Path $projectRoot 'start.exe'
$tempDirectory = Join-Path $projectRoot '.se\tmp'
$tempOutput = Join-Path $tempDirectory ("start-launcher-{0}.exe" -f [guid]::NewGuid().ToString('N'))
$backupDirectory = Join-Path $projectRoot '.se\backups\start-launcher'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'

if (-not (Test-Path -LiteralPath $csc)) {
    throw "C# compiler not found: $csc"
}

if (-not (Test-Path -LiteralPath $icon)) {
    throw "Launcher icon not found: $icon"
}

New-Item -ItemType Directory -Force -Path $tempDirectory | Out-Null

$backup = $null
try {
    & $csc /nologo /target:winexe /platform:anycpu /optimize+ /codepage:65001 /reference:System.Windows.Forms.dll "/win32icon:$icon" "/out:$tempOutput" $source
    if ($LASTEXITCODE -ne 0) {
        throw "Launcher build failed with exit code $LASTEXITCODE"
    }
    if (-not (Test-Path -LiteralPath $tempOutput -PathType Leaf)) {
        throw "Launcher build did not produce the staged executable: $tempOutput"
    }

    if (Test-Path -LiteralPath $output -PathType Leaf) {
        New-Item -ItemType Directory -Force -Path $backupDirectory | Out-Null
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $backup = Join-Path $backupDirectory ("start-{0}-before-build.exe" -f $stamp)
        $suffix = 1
        while (Test-Path -LiteralPath $backup) {
            $backup = Join-Path $backupDirectory ("start-{0}-before-build-{1}.exe" -f $stamp, $suffix)
            $suffix += 1
        }
        Copy-Item -LiteralPath $output -Destination $backup
        [System.IO.File]::Replace($tempOutput, $output, [NullString]::Value)
    }
    else {
        Move-Item -LiteralPath $tempOutput -Destination $output
    }
}
finally {
    if (Test-Path -LiteralPath $tempOutput) {
        Remove-Item -LiteralPath $tempOutput -Force
    }
}

Write-Output "Built launcher: $output"
if ($null -ne $backup) {
    Write-Output "Rollback copy: $backup"
}

# Restart the local backend on :8099.
# Windows + uvicorn --reload sometimes misses atomically-written edits,
# so after touching backend code run this instead of trusting hot reload.
# Keep this file ASCII-only: PowerShell 5.1 reads .ps1 as ANSI without a BOM.
param(
  [int]$Port = 8099,
  [string]$Repo = 'D:\Project\SoftwareProj\TeamWk\am-workflow'
)
$ErrorActionPreference = 'Continue'
$conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
foreach ($item in $conn) {
  $owner = $item.OwningProcess
  $parent = (Get-CimInstance Win32_Process -Filter "ProcessId=$owner" -ErrorAction SilentlyContinue).ParentProcessId
  Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
  if ($parent) { Stop-Process -Id $parent -Force -ErrorAction SilentlyContinue }
  Write-Host "stopped pid $owner (parent $parent)"
}
Start-Sleep -Seconds 2
$py = Join-Path $Repo '.venv\Scripts\python.exe'
$log = Join-Path $Repo '_backend.log'
$err = Join-Path $Repo '_backend.err.log'
$argv = @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$Port",
          '--reload', '--reload-dir', 'app', '--timeout-graceful-shutdown', '4')
$proc = Start-Process -FilePath $py -ArgumentList $argv -WorkingDirectory (Join-Path $Repo 'backend') -RedirectStandardOutput $log -RedirectStandardError $err -PassThru -WindowStyle Hidden
Write-Host "started pid $($proc.Id)"
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 500
  try {
    $code = (Invoke-WebRequest "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 3).StatusCode
    if ($code -eq 200) {
      Write-Host ("healthy after {0}s" -f [math]::Round(($i + 1) * 0.5, 1))
      exit 0
    }
  } catch { }
}
Write-Host 'startup timeout, see _backend.err.log'
exit 1

param(
  [Parameter(Mandatory = $true)][string]$Url,
  [Parameter(Mandatory = $true)][string]$Js,
  [int]$WaitMs = 6000,
  [int]$Width = 1600,
  [int]$Height = 1100,
  [int]$Port = 9334
)

# Evaluate a JS snippet in headless Edge over the DevTools Protocol and print
# the returned value. Use it to check computed styles / DOM structure instead
# of guessing from a screenshot.
# Keep this file ASCII-only: PowerShell 5.1 reads .ps1 as ANSI without a BOM,
# so non-ASCII bytes can break the parser.

$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if (-not (Test-Path $edge)) { throw "Edge not found: $edge" }

$profile = Join-Path $env:TEMP ("edge-eval-" + [guid]::NewGuid().ToString("N"))
$proc = Start-Process -FilePath $edge -PassThru -ArgumentList @(
  "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
  "--remote-debugging-port=$Port", "--user-data-dir=$profile",
  "--window-size=$Width,$Height", "about:blank"
)

function Get-WsUrl([int]$port) {
  for ($i = 0; $i -lt 40; $i++) {
    try {
      $targets = Invoke-RestMethod "http://127.0.0.1:$port/json/list" -TimeoutSec 3
      $page = $targets | Where-Object { $_.type -eq "page" } | Select-Object -First 1
      if ($page) { return $page.webSocketDebuggerUrl }
    } catch { Start-Sleep -Milliseconds 300 }
  }
  return $null
}

$wsUrl = Get-WsUrl $Port
if (-not $wsUrl) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue; throw "DevTools endpoint not ready" }

$ws = New-Object System.Net.WebSockets.ClientWebSocket
$ct = [System.Threading.CancellationToken]::None
$ws.ConnectAsync([Uri]$wsUrl, $ct).Wait()

function Send-Cmd([string]$json) {
  $bytes = [Text.Encoding]::UTF8.GetBytes($json)
  $seg = New-Object ArraySegment[byte] -ArgumentList @(,$bytes)
  $ws.SendAsync($seg, [System.Net.WebSockets.WebSocketMessageType]::Text, $true, $ct).Wait()
}

function Read-Msg {
  $buf = New-Object byte[] 262144
  $seg = New-Object ArraySegment[byte] -ArgumentList @(,$buf)
  $sb = New-Object Text.StringBuilder
  do {
    $res = $ws.ReceiveAsync($seg, $ct).Result
    [void]$sb.Append([Text.Encoding]::UTF8.GetString($buf, 0, $res.Count))
  } while (-not $res.EndOfMessage)
  return $sb.ToString()
}

Send-Cmd '{"id":1,"method":"Page.enable"}'
Send-Cmd ('{"id":2,"method":"Emulation.setDeviceMetricsOverride","params":{"width":' + $Width + ',"height":' + $Height + ',"deviceScaleFactor":1,"mobile":false}}')
Send-Cmd ('{"id":3,"method":"Page.navigate","params":{"url":"' + $Url + '"}}')
Start-Sleep -Milliseconds $WaitMs

$payload = @{ expression = $Js; returnByValue = $true; awaitPromise = $true } | ConvertTo-Json -Compress -Depth 5
Send-Cmd ('{"id":9,"method":"Runtime.evaluate","params":' + $payload + '}')

$result = $null
for ($i = 0; $i -lt 60; $i++) {
  $msg = Read-Msg
  $obj = $msg | ConvertFrom-Json
  if ($obj.id -eq 9) { $result = $obj; break }
}

if (-not $result) {
  "no result"
} elseif ($result.result.exceptionDetails) {
  "EXCEPTION: " + $result.result.exceptionDetails.text
} else {
  $value = $result.result.result.value
  if ($null -eq $value) { "undefined" } else { "$value" }
}

$ws.Dispose()
Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
Get-Process msedge -ErrorAction SilentlyContinue |
  Where-Object { $_.Path -eq $edge -and $_.StartTime -gt (Get-Date).AddMinutes(-3) } |
  Stop-Process -Force -ErrorAction SilentlyContinue

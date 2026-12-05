param(
  [Parameter(Mandatory = $true)][string]$Url,
  [Parameter(Mandatory = $true)][string]$Out,
  [int]$WaitMs = 7000,
  [int]$Width = 1600,
  [int]$Height = 1100,
  [string]$Setup = "",
  [int]$Port = 9333
)

# Screenshot a page through the Chrome DevTools Protocol.
# The plain --screenshot flag grabs the first frame, which is useless for a
# React page that loads data after mount; --virtual-time-budget never finishes
# on pages with a requestAnimationFrame loop (the canvas). CDP lets us wait in
# real time before capturing.

$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if (-not (Test-Path $edge)) { throw "Edge not found: $edge" }

$profile = Join-Path $env:TEMP ("edge-cdp-" + [guid]::NewGuid().ToString("N"))
$proc = Start-Process -FilePath $edge -PassThru -ArgumentList @(
  "--headless=new", "--disable-gpu", "--no-sandbox",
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
  $buf = New-Object byte[] 65536
  $seg = New-Object ArraySegment[byte] -ArgumentList @(,$buf)
  $sb = New-Object Text.StringBuilder
  do {
    $res = $ws.ReceiveAsync($seg, $ct).Result
    [void]$sb.Append([Text.Encoding]::UTF8.GetString($buf, 0, $res.Count))
  } while (-not $res.EndOfMessage)
  return $sb.ToString()
}

Send-Cmd '{"id":1,"method":"Page.enable"}'
Send-Cmd '{"id":2,"method":"Emulation.setDeviceMetricsOverride","params":{"width":' + $Width + ',"height":' + $Height + ',"deviceScaleFactor":1,"mobile":false}}'
$nav = '{"id":3,"method":"Page.navigate","params":{"url":"' + $Url + '"}}'
Send-Cmd $nav
Start-Sleep -Milliseconds $WaitMs

if ($Setup) {
  $json = @{ id = 5; method = "Runtime.evaluate"; params = @{ expression = $Setup; awaitPromise = $true; returnByValue = $true } } | ConvertTo-Json -Depth 6 -Compress
  Send-Cmd $json
  for ($i = 0; $i -lt 60; $i++) {
    $msg = Read-Msg
    $obj = $msg | ConvertFrom-Json
    if ($obj.id -eq 5) { break }
  }
  Start-Sleep -Milliseconds 900
}
Send-Cmd '{"id":9,"method":"Page.captureScreenshot","params":{"format":"png","captureBeyondViewport":false}}'
$png = $null
for ($i = 0; $i -lt 40; $i++) {
  $msg = Read-Msg
  $obj = $msg | ConvertFrom-Json
  if ($obj.id -eq 9) {
    if ($obj.result.data) { $png = $obj.result.data }
    break
  }
}

if ($png) {
  [IO.File]::WriteAllBytes($Out, [Convert]::FromBase64String($png))
  "shot: $Out ($((Get-Item $Out).Length) bytes)"
} else {
  "no screenshot"
}

$ws.Dispose()
Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
Get-Process msedge -ErrorAction SilentlyContinue |
  Where-Object { $_.Path -eq $edge -and $_.StartTime -gt (Get-Date).AddMinutes(-3) } |
  Stop-Process -Force -ErrorAction SilentlyContinue


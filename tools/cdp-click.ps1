param(
  [Parameter(Mandatory = $true)][string]$Url,
  [Parameter(Mandatory = $true)][string]$Out,
  [string]$NodeText = "",
  [int]$WaitMs = 6000,
  [int]$Width = 1500,
  [int]$Height = 950,
  [int]$Port = 9334
)

# 打开页面 → 双击画布上某张节点卡（会触发运行检视抽屉）→ 截图。
# 用 CDP 的 Input 域发真实鼠标事件：组件用的是原生 pointer 监听，合成事件点不中。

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
  $buf = New-Object byte[] 262144
  $seg = New-Object ArraySegment[byte] -ArgumentList @(,$buf)
  $sb = New-Object Text.StringBuilder
  do {
    $res = $ws.ReceiveAsync($seg, $ct).Result
    [void]$sb.Append([Text.Encoding]::UTF8.GetString($buf, 0, $res.Count))
  } while (-not $res.EndOfMessage)
  return $sb.ToString()
}

function Wait-Id([int]$id, [int]$tries = 60) {
  for ($i = 0; $i -lt $tries; $i++) {
    $msg = Read-Msg
    $obj = $msg | ConvertFrom-Json
    if ($obj.id -eq $id) { return $obj }
  }
  return $null
}

Send-Cmd '{"id":1,"method":"Page.enable"}'
Send-Cmd ('{"id":2,"method":"Emulation.setDeviceMetricsOverride","params":{"width":' + $Width + ',"height":' + $Height + ',"deviceScaleFactor":1,"mobile":false}}')
Send-Cmd ('{"id":3,"method":"Page.navigate","params":{"url":"' + $Url + '"}}')
Start-Sleep -Milliseconds $WaitMs

if ($NodeText -ne "") {
  $js = @"
(() => {
  const els = [...document.querySelectorAll('.pc-node')];
  const el = els.find(e => (e.textContent || '').includes('$NodeText'));
  if (!el) return JSON.stringify({ ok: false, count: els.length });
  el.scrollIntoView({ block: 'center' });
  const r = el.getBoundingClientRect();
  return JSON.stringify({ ok: true, x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2) });
})()
"@
  $payload = @{ id = 4; method = "Runtime.evaluate"; params = @{ expression = $js; returnByValue = $true } } | ConvertTo-Json -Depth 5 -Compress
  Send-Cmd $payload
  $res = Wait-Id 4
  $value = $res.result.result.value
  "node: $value"
  $pt = $value | ConvertFrom-Json
  if ($pt.ok) {
    $x = $pt.x; $y = $pt.y
    Send-Cmd ('{"id":5,"method":"Input.dispatchMouseEvent","params":{"type":"mouseMoved","x":' + $x + ',"y":' + $y + '}}')
    Send-Cmd ('{"id":6,"method":"Input.dispatchMouseEvent","params":{"type":"mousePressed","button":"left","clickCount":1,"x":' + $x + ',"y":' + $y + '}}')
    Send-Cmd ('{"id":7,"method":"Input.dispatchMouseEvent","params":{"type":"mouseReleased","button":"left","clickCount":1,"x":' + $x + ',"y":' + $y + '}}')
    Start-Sleep -Milliseconds 1800
  }
}

Send-Cmd '{"id":9,"method":"Page.captureScreenshot","params":{"format":"png","captureBeyondViewport":false}}'
$png = $null
for ($i = 0; $i -lt 60; $i++) {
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

param(
  [Parameter(Mandatory = $true)][string]$JsFile,
  [Parameter(Mandatory = $true)][string]$Url,
  [int]$Port = 9343,
  [int]$WaitMs = 6000
)
$js = [IO.File]::ReadAllText((Resolve-Path $JsFile))
& (Join-Path $PSScriptRoot "cdp-eval.ps1") -Url $Url -Js $js -Port $Port -WaitMs $WaitMs

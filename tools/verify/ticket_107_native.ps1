param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('inspect', 'capture')]
    [string]$Mode,
    [Parameter(Mandatory = $true)]
    [long]$Hwnd,
    [string]$OutPath = ''
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Drawing

if (-not ('SE107Native' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class SE107Native {
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hwnd, out RECT rect);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdc, uint flags);
}
'@
}
[void][SE107Native]::SetProcessDpiAwarenessContext([IntPtr](-4))

function Write-Utf8Json([object]$Value) {
    $json = $Value | ConvertTo-Json -Depth 8 -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json + "`n")
    $stream = [Console]::OpenStandardOutput()
    $stream.Write($bytes, 0, $bytes.Length)
    $stream.Flush()
}

if ($Mode -eq 'inspect') {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$Hwnd)
    if ($null -eq $root) { throw "UIAutomationElement.FromHandle returned null for HWND $Hwnd" }
    $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $controls = @()
    foreach ($element in $all) {
        try {
            $current = $element.Current
            if ([string]::IsNullOrEmpty($current.Name) -and [string]::IsNullOrEmpty($current.AutomationId)) { continue }
            $bounds = $current.BoundingRectangle
            $rect = $null
            if (-not [double]::IsInfinity($bounds.X) -and -not [double]::IsNaN($bounds.X)) {
                $rect = @([math]::Round($bounds.X, 2), [math]::Round($bounds.Y, 2), [math]::Round($bounds.Width, 2), [math]::Round($bounds.Height, 2))
            }
            $controls += [pscustomobject][ordered]@{
                controlType = ($current.ControlType.ProgrammaticName -replace '^ControlType\.', '')
                name = [string]$current.Name
                automationId = [string]$current.AutomationId
                rect = $rect
                enabled = [bool]$current.IsEnabled
                offscreen = [bool]$current.IsOffscreen
            }
        } catch {
            # A Chromium UIA subtree can mutate while it is being enumerated.
        }
    }
    $rb = $root.Current.BoundingRectangle
    $result = [pscustomobject][ordered]@{
        ok = $true
        hwnd = $Hwnd
        rootName = [string]$root.Current.Name
        rootClass = [string]$root.Current.ClassName
        rootRect = @([math]::Round($rb.X, 2), [math]::Round($rb.Y, 2), [math]::Round($rb.Width, 2), [math]::Round($rb.Height, 2))
        controls = @($controls)
    }
    Write-Utf8Json $result
    exit 0
}

if (-not $OutPath) { throw 'OutPath is required in capture mode' }
$rect = New-Object SE107Native+RECT
if (-not [SE107Native]::GetWindowRect([IntPtr]$Hwnd, [ref]$rect)) { throw "GetWindowRect failed for HWND $Hwnd" }
$width = $rect.Right - $rect.Left
$height = $rect.Bottom - $rect.Top
if ($width -le 0 -or $height -le 0) { throw "invalid window size ${width}x${height}" }
$bitmap = [System.Drawing.Bitmap]::new($width, $height, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$hdc = $graphics.GetHdc()
try {
    $ok = [SE107Native]::PrintWindow([IntPtr]$Hwnd, $hdc, 2)
} finally {
    $graphics.ReleaseHdc($hdc)
    $graphics.Dispose()
}
if (-not $ok) {
    $bitmap.Dispose()
    throw "PrintWindow(PW_RENDERFULLCONTENT) returned false for HWND $Hwnd"
}
$full = [System.IO.Path]::GetFullPath($OutPath)
[System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($full)) | Out-Null
$bitmap.Save($full, [System.Drawing.Imaging.ImageFormat]::Png)
$bitmap.Dispose()
Write-Utf8Json ([pscustomobject][ordered]@{ ok = $true; hwnd = $Hwnd; path = $full; width = $width; height = $height })

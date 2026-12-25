# smoke.ps1 -Setup <installer> -Out <folder> -QuitScript <quitdlg.ps1>
# Installs the published x64 build on a throwaway GitHub-hosted Windows runner, opens it once and reports what came up.
# Never run it on a computer someone uses: it installs Navide for the current user and ends its processes afterwards.
# Writes result.txt, desktop.png (the screen) and window.png (the page as the app draws it) into <folder>.
# Exit 0: every ANSWER is YES. 4: at least one is NO. NOTE lines never change the exit code. Nothing is retried.
# The app's own logs are only counted, never printed: this repository's run logs are public.
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][string]$Out, [Parameter(Mandatory)][string]$QuitScript)
$bad = 0; $debugPort = 9223
New-Item -ItemType Directory -Force $Out, "$env:USERPROFILE\wh" | Out-Null
$result = Join-Path $Out 'result.txt'
$dir = "$env:LOCALAPPDATA\Programs\Navide"; $exe = "$dir\Navide.exe"
$back = "$dir\resources\bin\agent_team_backend\agent_team_backend.exe"; $data = "$env:APPDATA\Agent-Team"

function Say($t) { $l = "$(Get-Date -Format HH:mm:ss) $t".Replace($env:USERPROFILE, '<home>'); Write-Host $l; Add-Content -Encoding utf8 $result $l }
function Answer($t, $yes) { if (-not $yes) { $script:bad++ }; Say "ANSWER $t | $(if ($yes) { 'YES' } else { 'NO' })" }
function Machine($f) {
  $s = [IO.File]::OpenRead($f)
  try { $r = New-Object IO.BinaryReader $s; $s.Position = 0x3c; $s.Position = $r.ReadInt32() + 4; '{0:x4}' -f $r.ReadUInt16() } finally { $s.Close() }
}
function Ours { @(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith("$script:dir\", 'OrdinalIgnoreCase') }) }
function Linked($port) {
  $ids = @(Ours | Where-Object Name -eq 'Navide.exe' | ForEach-Object ProcessId)
  [bool](Get-NetTCPConnection -State Established -RemotePort $port -EA 0 | Where-Object { $ids -contains $_.OwningProcess })
}
function Screen-Picture($file) {
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  $b = [Windows.Forms.Screen]::PrimaryScreen.Bounds
  $i = New-Object Drawing.Bitmap $b.Width, $b.Height
  [Drawing.Graphics]::FromImage($i).CopyFromScreen($b.Location, [Drawing.Point]::Empty, $b.Size)
  $seen = @{}; for ($x = 0; $x -lt $b.Width; $x += 16) { for ($y = 0; $y -lt $b.Height; $y += 16) { $seen[$i.GetPixel($x, $y).ToArgb()] = 1 } }
  $i.Save($file)
  "$($b.Width)x$($b.Height), $($seen.Count) colours in the sample"
}
# One DevTools request to a page of the app. The raw reply is returned, never printed.
# "$null =" matters: a finished Task can put an object of its own into what this returns.
function Ask-Page($url, $method, $params) {
  $ws = New-Object Net.WebSockets.ClientWebSocket; $stop = New-Object Threading.CancellationTokenSource 30000
  try {
    $null = $ws.ConnectAsync([Uri]$url, $stop.Token).GetAwaiter().GetResult()
    $bytes = [Text.Encoding]::UTF8.GetBytes("{`"id`":1,`"method`":`"$method`",`"params`":$params}")
    $null = $ws.SendAsync((New-Object ArraySegment[byte] (, $bytes)), 'Text', $true, $stop.Token).GetAwaiter().GetResult()
    $chunk = New-Object byte[] 65536; $all = New-Object IO.MemoryStream
    do { $r = $ws.ReceiveAsync((New-Object ArraySegment[byte] (, $chunk)), $stop.Token).GetAwaiter().GetResult(); $all.Write($chunk, 0, $r.Count) } until ($r.EndOfMessage)
    [Text.Encoding]::UTF8.GetString($all.ToArray())
  } finally { $ws.Dispose(); $stop.Dispose() }
}

Add-Type @"
using System; using System.Text; using System.Runtime.InteropServices;
public class SmokeWindow {
  [StructLayout(LayoutKind.Sequential)] public struct Box { public int L, T, R, B; }
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out Box b);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  public static string Class(IntPtr h) { var s = new StringBuilder(128); GetClassName(h, s, 128); return s.ToString(); }
  public static string Size(IntPtr h) { Box b; return GetWindowRect(h, out b) ? (b.R - b.L) + "x" + (b.B - b.T) : "?"; }
  public static bool Shown(IntPtr h) { Box b; return IsWindowVisible(h) && GetWindowRect(h, out b) && b.R - b.L > 300 && b.B - b.T > 200; }
}
"@

try {
  # 1. What kind of computer and session this is.
  $os = Get-CimInstance Win32_OperatingSystem; $cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Architecture
  Say "NOTE system: $($os.Caption), build $($os.BuildNumber), processor architecture $cpu (9 is x64)"
  Say "NOTE session $((Get-Process -Id $PID).SessionId), interactive $([Environment]::UserInteractive), explorer running $([bool](Get-Process explorer -EA 0)), display $(@(Get-CimInstance Win32_VideoController | ForEach-Object Name) -join ' / ')"
  Answer 'this is a real x64 Windows' ($cpu -eq 9 -and [Environment]::Is64BitOperatingSystem)

  # 2. Install.
  if ((Test-Path $dir) -or (Test-Path $data)) { throw 'a Navide is or was here already' }
  $t = Get-Date; $p = Start-Process $Setup -ArgumentList '/S' -PassThru; $null = $p.Handle  # without it ExitCode stays empty
  if (-not $p.WaitForExit(480000)) { Stop-Process -Id $p.Id -Force -EA 0; throw 'the installer did not end in 8 minutes' }
  Say "NOTE install exit $($p.ExitCode) after $([int]((Get-Date) - $t).TotalSeconds) s"
  Answer 'it installs' ($p.ExitCode -eq 0 -and (Test-Path $exe) -and (Test-Path $back))
  if (-not (Test-Path $exe) -or -not (Test-Path $back)) { throw 'nothing to start' }
  Say "NOTE version $((Get-Item $exe).VersionInfo.ProductVersion), Navide.exe $(Machine $exe), backend $(Machine $back)"
  Answer 'the app and the backend are both x64 (8664)' ((Machine $exe) -eq '8664' -and (Machine $back) -eq '8664')

  # 3. Open it. The debug port is the app's own setting; it listens on this machine only and gives window.png.
  New-Item -ItemType Directory -Force $data | Out-Null
  [IO.File]::WriteAllText("$data\cdp-debug.json", "{`"enabled`":true,`"port`":$debugPort}")
  $t = Get-Date; $app = Start-Process $exe -PassThru; $null = $app.Handle; $window = $health = $linked = $null; $port = 0
  while (((Get-Date) - $t).TotalSeconds -lt 300 -and -not ($window -and $health -and $linked)) {
    Start-Sleep 2; $s = [int]((Get-Date) - $t).TotalSeconds; $app.Refresh()
    if ($app.HasExited) { Say "NOTE the app ended by itself after $s s, exit $($app.ExitCode)"; break }
    $h = $app.MainWindowHandle
    # An error box has a handle too, so the window must be the app's own kind and of a real size.
    if (-not $window -and $h -ne [IntPtr]::Zero -and [SmokeWindow]::Class($h) -like 'Chrome_WidgetWin*' -and [SmokeWindow]::Shown($h)) {
      $window = $s; Say "NOTE main window after $s s, $([SmokeWindow]::Size($h)), title '$($app.MainWindowTitle)'" }
    if (-not $health -and (Test-Path "$data\backend-port")) {
      $port = [int]((Get-Content "$data\backend-port" -Raw) -replace '\D', '')
      try { if ((Invoke-WebRequest -UseBasicParsing -TimeoutSec 4 "http://127.0.0.1:$port/health").StatusCode -eq 200) { $health = $s; Say "NOTE the backend answers after $s s" } } catch {} }
    if ($health -and -not $linked -and (Linked $port)) { $linked = $s; Say "NOTE the app is connected to the backend after $s s" }
  }
  $app.Refresh()
  if (-not $window -and -not $app.HasExited) { $h = $app.MainWindowHandle; Say "NOTE no main window: handle $h, class '$([SmokeWindow]::Class($h))', size $([SmokeWindow]::Size($h)), title '$($app.MainWindowTitle)'" }
  Answer 'the main window opens' ([bool]$window)
  Answer 'the backend answers' ([bool]$health)
  Answer 'the app is connected to the backend' ([bool]$linked)

  # 4. Twenty seconds later: still there, and does the page have something in it?
  Start-Sleep 20; $app.Refresh()
  Answer 'it still runs 20 s later' (-not $app.HasExited)
  Answer 'it is still connected 20 s later' ($port -gt 0 -and (Linked $port))
  try { Say "NOTE desktop.png: $(Screen-Picture (Join-Path $Out 'desktop.png'))" } catch { Say "NOTE no desktop picture: $($_.Exception.Message)" }
  $items = 0
  try {
    $pages = Invoke-RestMethod -TimeoutSec 10 "http://127.0.0.1:$debugPort/json"
    $pages = @($pages | Where-Object { $_.type -eq 'page' -and $_.url -notmatch 'terminal_owner' })
    Say "NOTE pages: $($pages.Count)"
    $page = @($pages | Where-Object url -match 'window=main') + $pages | Select-Object -First 1
    if ($page) {
      if ((Ask-Page $page.webSocketDebuggerUrl 'Runtime.evaluate' '{"expression":"document.querySelectorAll(\"button\").length","returnByValue":true}') -match '"value":(\d+)') { $items = [int]$Matches[1] }
      if ((Ask-Page $page.webSocketDebuggerUrl 'Page.captureScreenshot' '{"format":"png"}') -match '"data":"([^"]+)"') {
        [IO.File]::WriteAllBytes((Join-Path $Out 'window.png'), [Convert]::FromBase64String($Matches[1])); Say 'NOTE window.png saved' }
    }
  } catch { Say "NOTE asking the page failed: $($_.Exception.Message)" }
  Say "NOTE buttons on the page: $items"
  Answer 'the page has drawn its buttons' ($items -gt 0)

  # 5. Close it the way a user does. Needs key presses on a real desktop, so it is only noted.
  $all = Ours; Say "NOTE processes: $(($all | Group-Object Name | ForEach-Object { "$($_.Name) $($_.Count)" }) -join ', ')"
  if (-not $app.HasExited) {
    [void]$app.CloseMainWindow(); & $QuitScript -ProcId $app.Id
    Get-Content "$env:USERPROFILE\wh\uia.out" -EA 0 | ForEach-Object { Say "NOTE quit: $_" }
    Start-Sleep 15; $left = Ours
    Say "NOTE closing it ends every process of it: $(if ($left) { 'no, left ' + (($left | ForEach-Object Name) -join ', ') } else { 'yes' })" }
} catch { $bad++; Say "STOP $($_.Exception.Message)" }
finally {
  $log = "$data\logs\backend.log"
  if (Test-Path $log) { $lines = @(Get-Content $log); Say "NOTE backend.log: $($lines.Count) lines, $(@($lines -match '\] ERROR ').Count) errors, $(@($lines -match 'ModuleNotFoundError|ImportError').Count) missing modules" }
  foreach ($o in Ours) { Stop-Process -Id $o.ProcessId -Force -EA 0; Say "NOTE ended $($o.Name)" }
  Say "end rc=$(if ($bad) { 4 } else { 0 })"
}
exit $(if ($bad) { 4 } else { 0 })

"""Windows pencere ve sistem kontrolü: sabit PowerShell betikleri, parametre yalnız ortamda.

Desen `artemis/perception/screen.py` ile aynıdır (ADR 0031): her betik modül düzeyinde bir
sabittir, `-EncodedCommand` ile gönderilir, argv'de kullanıcı değeri bulunmaz, değerler yalnız
Python'da doğrulandıktan sonra ortam değişkeniyle taşınır ve alt sürecin ortamı
`child_environment()`'dır. Kapatma ve yeniden başlatma `shutdown.exe`'yi sabit bayraklarla
doğrudan çalıştırır. Windows'a özgü hiçbir şey import edilmez; her şey bir alt süreçtir, bu
yüzden modül Linux'ta da içe aktarılabilir ve testler PowerShell çalıştırmaz.

Dürüstlük kuralı (CLAUDE.md 5): ses, parlaklık ve pencere işlemleri sonradan geri okunur;
uyuşmazlık başarı sayılmaz. Kilit, uyku, kapatma ve yeniden başlatmada yalnız komutun
gönderildiği bilinir, bu yüzden `status="sent"` döner.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import unicodedata
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, cast, get_args

from artemis.i18n import t
from artemis.tools.media_time import format_position
from artemis.tools.platform import child_environment

WindowAction = Literal[
    "focus",
    "maximize",
    "minimize",
    "restore",
    "left",
    "right",
    "move_to_screen",
]
PowerAction = Literal["lock", "sleep", "shutdown", "restart", "cancel_shutdown"]
Runner = Callable[..., subprocess.CompletedProcess[str]]

WINDOW_LIMIT = 50
WINDOW_TITLE_LIMIT = 120
PROCESS_NAME_LIMIT = 64
MIN_SHUTDOWN_DELAY = 30
MAX_SHUTDOWN_DELAY = 600

_WINDOW_ACTIONS = get_args(WindowAction)
_POWER_ACTIONS = get_args(PowerAction)
_UNAVAILABLE_MESSAGE = "Sistem kontrolü yalnız Windows'ta çalışır."
_MEDIA_KEYS: dict[str, int] = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
}
_MEDIA_LABELS: dict[str, str] = {
    "play_pause": "Oynatma/duraklatma",
    "next": "Sonraki parça",
    "previous": "Önceki parça",
    "stop": "Durdurma",
}
# Oturum API'sinde ayrıca kesin oynat/duraklat var: "duraklat" zaten duraklamış müziği
# başlatmasın (tek tuş geçişi bunu yapıyordu, 2026-12-11 canlı test). Tuşa düşülürse
# play_pause tuşu kullanılır.
_SESSION_ACTIONS: dict[str, str] = {
    **{action: action for action in _MEDIA_KEYS},
    "play": "play_pause",
    "pause": "play_pause",
}
_MEDIA_LABELS_SESSION: dict[str, str] = {"play": "Oynatma", "pause": "Duraklatma"}
_SPOTIFY_QUERY_LIMIT = 200
MediaTarget = Literal["auto", "music", "video"]
_MEDIA_TARGETS = get_args(MediaTarget)
_MEDIA_STATUS_LABELS: dict[str, str] = {
    "Playing": "çalıyor",
    "Paused": "duraklatıldı",
    "Stopped": "durduruldu",
}

# Windows medya oturumları (GSMTC): tuş taklidi yerine hedef oturuma doğrudan komut verilir.
# Medya tuşu Windows'un o an seçtiği oturuma gider; tarayıcıda video oynarken "müziği
# duraklat" videoyu durdurur (2026-12-11 canlı test). Hedef: music (Spotify vb.), video
# (tarayıcı ve diğerleri), auto (tek çalan oturum; birden çok çalıyorsa çıkış 9, hiçbir şey
# yapılmaz). seek: konum yalnız oturum destekliyorsa istenir ve geri okunur (7 desteklenmiyor,
# 8 süre dışı). Parça/video başlığı dış içeriktir: yalnız değişti mi diye betik içinde
# karşılaştırılır, çıktıya girmez. Çıkış kodları: 2 geçersiz girdi, 5 uygun oturum yok,
# 9 belirsiz hedef, 4 beklenmeyen hata.
MEDIA_SESSION_SCRIPT = r'''$ErrorActionPreference = 'Stop'
try {
  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
  $action = $env:ARTEMIS_MEDIA_ACTION
  $target = $env:ARTEMIS_MEDIA_TARGET
  if ($action -notin @('play_pause','play','pause','next','previous','stop','seek')) { exit 2 }
  $seek = 0
  if ($action -eq 'seek' -and -not [int]::TryParse($env:ARTEMIS_MEDIA_SEEK, [ref]$seek)) { exit 2 }
  if ($target -notin @('auto','music','video')) { exit 2 }
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  function Wait-Op($op, [type]$t) {
    $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op))
    [void]$task.Wait(5000); $task.Result
  }
  $ns = 'Windows.Media.Control.GlobalSystemMediaTransportControls'
  $suffix = ', Windows.Media.Control, ContentType=WindowsRuntime'
  $mgrType = [type]($ns + 'SessionManager' + $suffix)
  $propsType = [type]($ns + 'SessionMediaProperties' + $suffix)
  $manager = Wait-Op ($mgrType::RequestAsync()) $mgrType
  $musicPattern = 'spotify|music|deezer|tidal|itunes|winamp|foobar|musicbee'
  $sessions = @($manager.GetSessions())
  function Is-Music($s) { $s.SourceAppUserModelId -match $musicPattern }
  function Is-Playing($s) { "$($s.GetPlaybackInfo().PlaybackStatus)" -eq 'Playing' }
  $chosen = $null
  if ($target -eq 'auto') {
    $playing = @($sessions | Where-Object { Is-Playing $_ })
    if ($playing.Count -gt 1) {
      $apps = @($playing | ForEach-Object { $_.SourceAppUserModelId })
      Write-Output ([ordered]@{ apps = $apps } | ConvertTo-Json -Compress)
      exit 9
    }
    if ($playing.Count -eq 1) { $chosen = $playing[0] }
    else { $chosen = $manager.GetCurrentSession() }
  } else {
    $wantMusic = ($target -eq 'music')
    $pool = @($sessions | Where-Object { (Is-Music $_) -eq $wantMusic })
    $chosen = @($pool | Where-Object { Is-Playing $_ }) + $pool | Select-Object -First 1
  }
  if ($null -eq $chosen) { exit 5 }
  if ($action -eq 'seek') {
    if (-not $chosen.GetPlaybackInfo().Controls.IsPlaybackPositionEnabled) { exit 7 }
    $timeline = $chosen.GetTimelineProperties()
    $goal = $timeline.StartTime.Ticks + [long]$seek * 10000000
    if ($timeline.EndTime.Ticks -gt 0 -and $goal -gt $timeline.EndTime.Ticks) { exit 8 }
    $stamp = $timeline.LastUpdatedTime
    $accepted = [bool](Wait-Op ($chosen.TryChangePlaybackPositionAsync($goal)) ([bool]))
    $changed = $false
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    # Yalnız komuttan SONRA güncellenen zaman çizelgesi kanıt sayılır (bayat konum değil).
    while ($accepted -and -not $changed -and $clock.ElapsedMilliseconds -lt 3000) {
      Start-Sleep -Milliseconds 150
      $now = $chosen.GetTimelineProperties()
      $drift = ($now.Position.Ticks - $goal) / 10000000
      $changed = ($now.LastUpdatedTime -ne $stamp -and $drift -ge -2 -and
        $drift -le 2 + $clock.Elapsed.TotalSeconds)
    }
    $payload = [ordered]@{
      app = $chosen.SourceAppUserModelId; accepted = $accepted; changed = $changed
    }
    Write-Output ($payload | ConvertTo-Json -Compress)
    exit 0
  }
  function Get-Title($s) {
    try { (Wait-Op ($s.TryGetMediaPropertiesAsync()) $propsType).Title } catch { '' }
  }
  $before = "$($chosen.GetPlaybackInfo().PlaybackStatus)"
  $titleBefore = Get-Title $chosen
  switch ($action) {
    'play_pause' { $op = $chosen.TryTogglePlayPauseAsync() }
    'play' { $op = $chosen.TryPlayAsync() }
    'pause' { $op = $chosen.TryPauseAsync() }
    'next' { $op = $chosen.TrySkipNextAsync() }
    'previous' { $op = $chosen.TrySkipPreviousAsync() }
    'stop' { $op = $chosen.TryStopAsync() }
  }
  $accepted = [bool](Wait-Op $op ([bool]))
  $after = $before; $changed = $false
  for ($i = 0; $i -lt 15 -and $accepted -and -not $changed; $i++) {
    Start-Sleep -Milliseconds 150
    $after = "$($chosen.GetPlaybackInfo().PlaybackStatus)"
    if ($action -eq 'play_pause') { $changed = ($after -ne $before) }
    elseif ($action -in @('stop','pause')) { $changed = ($after -ne 'Playing') }
    elseif ($action -eq 'play') { $changed = ($after -eq 'Playing') }
    else { $changed = ((Get-Title $chosen) -ne $titleBefore) }
  }
  $payload = [ordered]@{
    app = $chosen.SourceAppUserModelId; before = $before; after = $after
    accepted = $accepted; changed = $changed
  }
  Write-Output ($payload | ConvertTo-Json -Compress)
} catch { exit 4 }
exit 0
'''

# Neden: /c metni kullanıcıya Windows'un kapanma penceresinde gösterilir. Sabit bir şablondur,
# yalnız doğrulanmış tamsayı gecikme girer; böylece argv'ye serbest metin sızamaz.
_SHUTDOWN_COMMENT = (
    "Artemis: bilgisayar {delay} saniye sonra kapanacak. "
    "İptal için Artemis'e 'kapatmayı iptal et' deyin ya da 'shutdown /a' çalıştırın."
)
_RESTART_COMMENT = (
    "Artemis: bilgisayar {delay} saniye sonra yeniden başlatılacak. "
    "İptal için Artemis'e 'kapatmayı iptal et' deyin ya da 'shutdown /a' çalıştırın."
)

_WINDOW_NATIVE_TYPE = "\n".join(
    [
        "Add-Type -TypeDefinition @'",
        "using System;",
        "using System.Collections.Generic;",
        "using System.Runtime.InteropServices;",
        "using System.Text;",
        "public static class ArtemisWin {",
        "  [StructLayout(LayoutKind.Sequential)]",
        "  public struct RECT {",
        "    public int Left; public int Top; public int Right; public int Bottom;",
        "  }",
        "  [StructLayout(LayoutKind.Sequential)]",
        "  public struct MONITORINFO {",
        "    public int cbSize; public RECT rcMonitor; public RECT rcWork; public int dwFlags;",
        "  }",
        "  public delegate bool EnumProc(IntPtr h, IntPtr l);",
        '  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc p, IntPtr l);',
        '  [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);',
        '  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);',
        '  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);',
        '  [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);',
        '  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);',
        '  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);',
        '  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);',
        '  [DllImport("user32.dll")] public static extern void mouse_event('
        "uint f, int x, int y, int d, UIntPtr e);",
        '  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();',
        '  [DllImport("user32.dll")]',
        "  public static extern uint GetWindowThreadProcessId(IntPtr h, IntPtr p);",
        '  [DllImport("user32.dll")]',
        "  public static extern bool AttachThreadInput(uint idA, uint idB, bool fAttach);",
        '  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();',
        '  [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr h, uint cmd);',
        '  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();',
        '  [DllImport("user32.dll")]',
        "  public static extern bool GetWindowRect(IntPtr h, out RECT r);",
        '  [DllImport("user32.dll")]',
        "  public static extern IntPtr MonitorFromWindow(IntPtr h, uint flags);",
        '  [DllImport("user32.dll")]',
        "  public static extern bool GetMonitorInfo(IntPtr m, ref MONITORINFO i);",
        '  [DllImport("user32.dll")]',
        "  public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y,",
        "    int cx, int cy, uint flags);",
        '  [DllImport("user32.dll", CharSet = CharSet.Unicode)]',
        "  public static extern int GetWindowText(IntPtr h, StringBuilder s, int max);",
        '  [DllImport("user32.dll", CharSet = CharSet.Unicode)]',
        "  public static extern int GetClassName(IntPtr h, StringBuilder s, int max);",
        '  [DllImport("user32.dll")]',
        "  public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);",
        '  [DllImport("dwmapi.dll")]',
        "  public static extern int DwmGetWindowAttribute(",
        "    IntPtr h, int attr, out int v, int size);",
        "  public static bool IsCloaked(IntPtr h) {",
        "    int cloaked = 0;",
        "    try {",
        "      if (DwmGetWindowAttribute(h, 14, out cloaked, 4) != 0) return false;",
        "    } catch (Exception) { return false; }",
        "    return cloaked != 0;",
        "  }",
        "  public static string Title(IntPtr h) {",
        "    StringBuilder b = new StringBuilder(512);",
        "    GetWindowText(h, b, 512);",
        "    return b.ToString();",
        "  }",
        "  public static bool Listed(IntPtr h) {",
        "    if (!IsWindowVisible(h)) return false;",
        "    if (GetWindow(h, 4) != IntPtr.Zero) return false;",
        "    if (Title(h).Length == 0) return false;",
        "    // Masaüstü penceresi (explorer'ın 'Program Manager'ı) kullanıcı penceresi değildir.",
        "    StringBuilder c = new StringBuilder(64);",
        "    GetClassName(h, c, 64);",
        '    if (c.ToString() == "Progman" || c.ToString() == "WorkerW") return false;',
        "    return !IsCloaked(h);",
        "  }",
        "  public static long[] TopLevel() {",
        "    List<long> found = new List<long>();",
        "    EnumProc proc = delegate(IntPtr h, IntPtr l) {",
        "      if (Listed(h)) found.Add(h.ToInt64());",
        "      return true;",
        "    };",
        "    EnumWindows(proc, IntPtr.Zero);",
        "    GC.KeepAlive(proc);",
        "    return found.ToArray();",
        "  }",
        "}",
        "'@",
    ]
)

# Neden: C# yalnız süzgeci yapar; JSON'u PowerShell kurar (el ile kaçış hatasını önler).
# Betik WINDOW_LIMIT+1 pencere toplar: fazlalık varsa `truncated` doğru olur. Çıkış kodu 4:
# beklenmeyen hata.
WINDOW_LIST_SCRIPT = "\n".join(
    [
        "$ErrorActionPreference = 'Stop'",
        "try {",
        "  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
        _WINDOW_NATIVE_TYPE,
        "  $foreground = [ArtemisWin]::GetForegroundWindow().ToInt64()",
        "  $items = New-Object System.Collections.ArrayList",
        "  $truncated = $false",
        "  foreach ($id in [ArtemisWin]::TopLevel()) {",
        f"    if ($items.Count -ge {WINDOW_LIMIT}) {{ $truncated = $true; break }}",
        "    $pidValue = [uint32]0",
        "    [void][ArtemisWin]::GetWindowThreadProcessId([IntPtr]$id, [ref]$pidValue)",
        "    $name = ''",
        "    try { $name = (Get-Process -Id $pidValue -ErrorAction Stop).ProcessName }",
        "    catch { $name = '' }",
        "    [void]$items.Add([ordered]@{",
        "      id = $id",
        "      title = [ArtemisWin]::Title([IntPtr]$id)",
        "      process = $name",
        "      active = ($id -eq $foreground)",
        "    })",
        "  }",
        "  $payload = [ordered]@{ windows = @($items); truncated = $truncated }",
        "  Write-Output ($payload | ConvertTo-Json -Compress -Depth 4)",
        "} catch { exit 4 }",
        "exit 0",
        "",
    ]
)

# Çıkış kodları: 2 geçersiz girdi, 5 pencere yok/görünmez, 6 Windows odağı engelledi,
# 7 geri okuma tutmadı, 8 istenen ekran yok, 4 beklenmeyen hata. DPI farkındalığı olmadan
# yüksek DPI'da çalışma alanı ile pencere koordinatları uyuşmaz ve yarım ekran yanlış
# hesaplanır.
WINDOW_CONTROL_SCRIPT = "\n".join(
    [
        "$ErrorActionPreference = 'Stop'",
        "try {",
        _WINDOW_NATIVE_TYPE,
        "  $rawId = $env:ARTEMIS_WINDOW_ID",
        "  $action = $env:ARTEMIS_WINDOW_ACTION",
        "  $idValue = [long]0",
        "  if (-not [long]::TryParse($rawId, [ref]$idValue) -or $idValue -le 0) { exit 2 }",
        "  $allowedActions = @(",
        "    'focus', 'maximize', 'minimize', 'restore', 'left', 'right', 'move_to_screen'",
        "  )",
        "  if ($allowedActions -notcontains $action) {",
        "    exit 2",
        "  }",
        "  if ($action -eq 'move_to_screen') {",
        "    $screenNumber = 0",
        "    if (-not [int]::TryParse($env:ARTEMIS_WINDOW_SCREEN, [ref]$screenNumber)) {",
        "      exit 2",
        "    }",
        "    if ($screenNumber -lt 1 -or $screenNumber -gt 8) { exit 2 }",
        "  }",
        "  [void][ArtemisWin]::SetProcessDPIAware()",
        "  $h = [IntPtr]$idValue",
        "  # window_list ile aynı süzgeç: listede görünmeyen pencereye (araç penceresi, gizli",
        "  # pencere, yeniden kullanılmış kimlik) dokunulmaz.",
        "  if (-not [ArtemisWin]::IsWindow($h) -or -not [ArtemisWin]::Listed($h)) {",
        "    exit 5",
        "  }",
        "  switch ($action) {",
        "    'focus' {",
        "      if ([ArtemisWin]::IsIconic($h)) { [void][ArtemisWin]::ShowWindow($h, 9) }",
        "      # Neden: Windows öne geçmeyi yalnız son girdiyi üreten sürece verir; boş fare olayı",
        "      # (hareket ve tık yok) bu hakkı alır (PowerToys'un yöntemi).",
        "      [ArtemisWin]::mouse_event(0, 0, 0, 0, [UIntPtr]::Zero)",
        "      [void][ArtemisWin]::SetForegroundWindow($h)",
        "      if ([ArtemisWin]::GetForegroundWindow() -ne $h) {",
        "        $fg = [ArtemisWin]::GetForegroundWindow()",
        "        $fgTid = [ArtemisWin]::GetWindowThreadProcessId($fg, [IntPtr]::Zero)",
        "        $curTid = [ArtemisWin]::GetCurrentThreadId()",
        "        if ($fgTid -ne 0 -and $fgTid -ne $curTid) {",
        "          [void][ArtemisWin]::AttachThreadInput($curTid, $fgTid, $true)",
        "          [void][ArtemisWin]::BringWindowToTop($h)",
        "          [void][ArtemisWin]::SetForegroundWindow($h)",
        "          [void][ArtemisWin]::AttachThreadInput($curTid, $fgTid, $false)",
        "        }",
        "      }",
        "      Start-Sleep -Milliseconds 150",
        "      if ([ArtemisWin]::GetForegroundWindow() -ne $h) { exit 6 }",
        "    }",
        "    'maximize' {",
        "      [void][ArtemisWin]::ShowWindow($h, 3)",
        "      Start-Sleep -Milliseconds 150",
        "      if (-not [ArtemisWin]::IsZoomed($h)) { exit 7 }",
        "    }",
        "    'minimize' {",
        "      [void][ArtemisWin]::ShowWindow($h, 6)",
        "      Start-Sleep -Milliseconds 150",
        "      if (-not [ArtemisWin]::IsIconic($h)) { exit 7 }",
        "    }",
        "    'restore' {",
        "      [void][ArtemisWin]::ShowWindow($h, 9)",
        "      Start-Sleep -Milliseconds 150",
        "      if ([ArtemisWin]::IsIconic($h) -or [ArtemisWin]::IsZoomed($h)) { exit 7 }",
        "    }",
        "    'move_to_screen' {",
        "      # Neden: 1 her zaman birincil ekran olmalı; diğerleri soldan sağa ve yukarıdan",
        "      # aşağıya doğru sıralanır. Bu sıra computer-use ile aynıdır.",
        "      Add-Type -AssemblyName System.Windows.Forms",
        "      $screens = @([System.Windows.Forms.Screen]::AllScreens | Sort-Object "
        "@{Expression={-not $_.Primary}}, @{Expression={$_.Bounds.Left}}, "
        "@{Expression={$_.Bounds.Top}})",
        "      if ($screenNumber -gt $screens.Count) { exit 8 }",
        "      $target = $screens[$screenNumber - 1]",
        "      $work = $target.WorkingArea",
        "      $bounds = $target.Bounds",
        "      # Neden: Büyütülmüş pencere hedef monitöre taşınmayabilir; önce eski",
        "      # boyutuna döndürüp çalışma alanına yerleştiriyor, sonra hedefte büyütüyoruz.",
        "      [void][ArtemisWin]::ShowWindow($h, 9)",
        "      [void][ArtemisWin]::SetWindowPos($h, [IntPtr]::Zero, $work.Left, $work.Top, "
        "$work.Width, $work.Height, 0x0044)",
        "      Start-Sleep -Milliseconds 150",
        "      [void][ArtemisWin]::ShowWindow($h, 3)",
        "      Start-Sleep -Milliseconds 150",
        "      # Neden: Konum doğrulanmadan pencere işlemi başarılı sayılmaz.",
        "      $monitor = [ArtemisWin]::MonitorFromWindow($h, 2)",
        "      $info = New-Object ArtemisWin+MONITORINFO",
        "      $info.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($info)",
        "      if (-not [ArtemisWin]::GetMonitorInfo($monitor, [ref]$info)) { exit 7 }",
        "      $actual = $info.rcMonitor",
        "      if ($actual.Left -ne $bounds.Left -or $actual.Top -ne $bounds.Top) { exit 7 }",
        "    }",
        "    default {",
        "      [void][ArtemisWin]::ShowWindow($h, 9)",
        "      $monitor = [ArtemisWin]::MonitorFromWindow($h, 2)",
        "      $info = New-Object ArtemisWin+MONITORINFO",
        "      # PS 5.1'de SizeOf([type]) SizeOf(object) aşırı yüklemesine düşüp hata verir;",
        "      # örnek nesneyle çağrılır.",
        "      $info.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($info)",
        "      if (-not [ArtemisWin]::GetMonitorInfo($monitor, [ref]$info)) { exit 4 }",
        "      $work = $info.rcWork",
        "      $half = [int][Math]::Floor(($work.Right - $work.Left) / 2)",
        "      $height = $work.Bottom - $work.Top",
        "      $x = $work.Left",
        "      if ($action -eq 'right') { $x = $work.Left + $half }",
        "      $width = $half",
        "      if ($action -eq 'right') { $width = $work.Right - $x }",
        "      [void][ArtemisWin]::SetWindowPos($h, [IntPtr]::Zero, $x, $work.Top, "
        "$width, $height, 0x0044)",
        "      Start-Sleep -Milliseconds 150",
        "      $rect = New-Object ArtemisWin+RECT",
        "      if (-not [ArtemisWin]::GetWindowRect($h, [ref]$rect)) { exit 7 }",
        "      $close = ([Math]::Abs($rect.Left - $x) -le 16) -and",
        "        ([Math]::Abs($rect.Top - $work.Top) -le 16) -and",
        "        ([Math]::Abs(($rect.Right - $rect.Left) - $width) -le 16) -and",
        "        ([Math]::Abs(($rect.Bottom - $rect.Top) - $height) -le 16)",
        "      if (-not $close) { exit 7 }",
        "    }",
        "  }",
        "  Write-Output '{\"ok\":true}'",
        "} catch { exit 4 }",
        "exit 0",
        "",
    ]
)

_AUDIO_NATIVE_TYPE = "\n".join(
    [
        "Add-Type -TypeDefinition @'",
        "using System;",
        "using System.Runtime.InteropServices;",
        '[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]',
        "public class MMDeviceEnumeratorCom { }",
        '[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),',
        " InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]",
        "public interface IMMDeviceEnumerator {",
        "  int EnumAudioEndpoints(int dataFlow, int stateMask, out IntPtr devices);",
        "  int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);",
        "}",
        '[Guid("D666063F-1587-4E43-81F1-B948E807363F"),',
        " InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]",
        "public interface IMMDevice {",
        "  int Activate(ref Guid iid, int clsCtx, IntPtr activationParams,",
        "    [MarshalAs(UnmanagedType.IUnknown)] out object iface);",
        "}",
        '[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"),',
        " InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]",
        "public interface IAudioEndpointVolume {",
        "  int RegisterControlChangeNotify(IntPtr notify);",
        "  int UnregisterControlChangeNotify(IntPtr notify);",
        "  int GetChannelCount(out uint count);",
        "  int SetMasterVolumeLevel(float level, ref Guid context);",
        "  int SetMasterVolumeLevelScalar(float level, ref Guid context);",
        "  int GetMasterVolumeLevel(out float level);",
        "  int GetMasterVolumeLevelScalar(out float level);",
        "  int SetChannelVolumeLevel(uint channel, float level, ref Guid context);",
        "  int SetChannelVolumeLevelScalar(uint channel, float level, ref Guid context);",
        "  int GetChannelVolumeLevel(uint channel, out float level);",
        "  int GetChannelVolumeLevelScalar(uint channel, out float level);",
        "  int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, ref Guid context);",
        "  int GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);",
        "}",
        "public static class ArtemisAudio {",
        "  public static IAudioEndpointVolume Open() {",
        "    IMMDeviceEnumerator enumerator = (IMMDeviceEnumerator)(new MMDeviceEnumeratorCom());",
        "    IMMDevice device;",
        "    if (enumerator.GetDefaultAudioEndpoint(0, 1, out device) != 0) return null;",
        '    Guid iid = new Guid("5CDF2C82-841E-4546-9722-0CF74078229A");',
        "    object endpoint;",
        "    if (device.Activate(ref iid, 23, IntPtr.Zero, out endpoint) != 0) return null;",
        "    return (IAudioEndpointVolume)endpoint;",
        "  }",
        "  // PowerShell COM arayüz metodunu [System.__ComObject] üzerinden çağıramaz; çağrılar",
        "  // burada C# içinde yapılır. level < 0 ise düzey, mute < 0 ise sessiz değişmez.",
        "  // Dönüş: { düzey 0-100, sessiz 0/1 } ya da aygıt yoksa null.",
        "  public static int[] Apply(int level, int mute) {",
        "    IAudioEndpointVolume v = Open();",
        "    if (v == null) return null;",
        "    Guid ctx = Guid.Empty;",
        "    if (level >= 0) v.SetMasterVolumeLevelScalar(level / 100.0f, ref ctx);",
        "    if (mute >= 0) v.SetMute(mute == 1, ref ctx);",
        "    float current; bool muted;",
        "    v.GetMasterVolumeLevelScalar(out current);",
        "    v.GetMute(out muted);",
        "    return new int[] { (int)Math.Round(current * 100), muted ? 1 : 0 };",
        "  }",
        "}",
        "'@",
    ]
)

# Çıkış kodları: 2 geçersiz girdi, 3 varsayılan ses aygıtı yok, 4 beklenmeyen hata.
# Düzey geri okunup 0-100'e yuvarlanır; Python bunu istenenle karşılaştırır.
VOLUME_SCRIPT = "\n".join(
    [
        "$ErrorActionPreference = 'Stop'",
        "try {",
        _AUDIO_NATIVE_TYPE,
        "  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
        "  $rawLevel = $env:ARTEMIS_VOLUME_LEVEL",
        "  $rawMute = $env:ARTEMIS_VOLUME_MUTE",
        "  $level = -1",
        "  if ($rawLevel) {",
        "    $parsed = 0",
        "    if (-not [int]::TryParse($rawLevel, [ref]$parsed)) { exit 2 }",
        "    if ($parsed -lt 0 -or $parsed -gt 100) { exit 2 }",
        "    $level = $parsed",
        "  }",
        "  if ($rawMute -and $rawMute -ne '1' -and $rawMute -ne '0') { exit 2 }",
        "  if ($level -lt 0 -and -not $rawMute) { exit 2 }",
        "  $mute = -1",
        "  if ($rawMute) { $mute = [int]$rawMute }",
        "  $state = [ArtemisAudio]::Apply($level, $mute)",
        "  if ($null -eq $state) { exit 3 }",
        "  $payload = [ordered]@{",
        "    level = $state[0]",
        "    muted = ($state[1] -eq 1)",
        "  }",
        "  Write-Output ($payload | ConvertTo-Json -Compress)",
        "} catch { exit 4 }",
        "exit 0",
        "",
    ]
)

# Harici monitörlerde `WmiMonitorBrightnessMethods` sınıfı yoktur: bu \"desteklenmiyor\" (3)
# demektir, hata değil. Çıkış kodları: 2 geçersiz girdi, 3 destek yok, 4 beklenmeyen hata.
BRIGHTNESS_SCRIPT = "\n".join(
    [
        "$ErrorActionPreference = 'Stop'",
        "try {",
        "  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
        "  $parsed = 0",
        "  if (-not [int]::TryParse($env:ARTEMIS_BRIGHTNESS_LEVEL, [ref]$parsed)) { exit 2 }",
        "  if ($parsed -lt 0 -or $parsed -gt 100) { exit 2 }",
        "  $methods = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods "
        "-ErrorAction SilentlyContinue | Select-Object -First 1",
        "  if ($null -eq $methods) { exit 3 }",
        "  [void](Invoke-CimMethod -InputObject $methods -MethodName WmiSetBrightness "
        "-Arguments @{ Timeout = [uint32]1; Brightness = [byte]$parsed })",
        "  $state = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness "
        "-ErrorAction SilentlyContinue | Select-Object -First 1",
        "  if ($null -eq $state) { exit 3 }",
        "  $payload = [ordered]@{ level = [int]$state.CurrentBrightness }",
        "  Write-Output ($payload | ConvertTo-Json -Compress)",
        "} catch { exit 4 }",
        "exit 0",
        "",
    ]
)

# Neden: LockWorkStation sıfır dönerse kilit gerçekten istenmemiştir; bu başarı sayılmaz (4).
LOCK_SCRIPT = "\n".join(
    [
        "$ErrorActionPreference = 'Stop'",
        "try {",
        "  Add-Type -TypeDefinition @'",
        "using System.Runtime.InteropServices;",
        "public static class ArtemisLock {",
        '  [DllImport("user32.dll")] public static extern bool LockWorkStation();',
        "}",
        "'@",
        "  if (-not [ArtemisLock]::LockWorkStation()) { exit 4 }",
        "} catch { exit 4 }",
        "exit 0",
        "",
    ]
)

# Neden: SetSuspendState uyanana dek döner; doğrudan çağırsak araç bloke olur ve zaman aşımına
# düşerdi. Ayrıca Modern Standby (S0 / AoAc) sistemlerde klasik S1-S3 uyku yoktur ve
# SetSuspendState uyutmaz; bu yüzden ayrılan çocuk süreç önce S1-S3 varsa SetSuspendState,
# yoksa WM_SYSCOMMAND/SC_MONITORPOWER(2) ile Modern Standby S0 uykusunu tetikler.
_SLEEP_CHILD_SCRIPT = "\n".join(
    [
        "Start-Sleep -Seconds 2",
        "Add-Type -TypeDefinition @'",
        "using System;",
        "using System.Runtime.InteropServices;",
        "public static class ArtemisSleep {",
        "  [StructLayout(LayoutKind.Sequential)]",
        "  public struct SYSTEM_POWER_CAPABILITIES {",
        "    [MarshalAs(UnmanagedType.I1)] public bool PowerButtonPresent;",
        "    [MarshalAs(UnmanagedType.I1)] public bool SleepButtonPresent;",
        "    [MarshalAs(UnmanagedType.I1)] public bool LidPresent;",
        "    [MarshalAs(UnmanagedType.I1)] public bool SystemS1;",
        "    [MarshalAs(UnmanagedType.I1)] public bool SystemS2;",
        "    [MarshalAs(UnmanagedType.I1)] public bool SystemS3;",
        "    [MarshalAs(UnmanagedType.I1)] public bool SystemS4;",
        "    [MarshalAs(UnmanagedType.I1)] public bool SystemS5;",
        "    [MarshalAs(UnmanagedType.I1)] public bool HiberFilePresent;",
        "    [MarshalAs(UnmanagedType.I1)] public bool FullWake;",
        "    [MarshalAs(UnmanagedType.I1)] public bool VideoDimPresent;",
        "    [MarshalAs(UnmanagedType.I1)] public bool ApmPresent;",
        "    [MarshalAs(UnmanagedType.I1)] public bool UpsPresent;",
        "    [MarshalAs(UnmanagedType.I1)] public bool ThermalControl;",
        "    [MarshalAs(UnmanagedType.I1)] public bool ProcessorThrottle;",
        "    public byte ProcessorMinThrottle;",
        "    public byte ProcessorMaxThrottle;",
        "    [MarshalAs(UnmanagedType.I1)] public bool FastSystemS4;",
        "    [MarshalAs(UnmanagedType.I1)] public bool Hiberboot;",
        "    [MarshalAs(UnmanagedType.I1)] public bool WakeAlarmPresent;",
        "    [MarshalAs(UnmanagedType.I1)] public bool AoAc;",
        "    [MarshalAs(UnmanagedType.ByValArray, SizeConst=64)] public byte[] Rest;",
        "  }",
        '  [DllImport("powrprof.dll", SetLastError=true)]',
        "  [return: MarshalAs(UnmanagedType.U1)]",
        "  public static extern bool GetPwrCapabilities(out SYSTEM_POWER_CAPABILITIES caps);",
        '  [DllImport("powrprof.dll", SetLastError=true)]',
        "  [return: MarshalAs(UnmanagedType.U1)]",
        "  public static extern bool SetSuspendState(",
        "    [MarshalAs(UnmanagedType.U1)] bool hibernate,",
        "    [MarshalAs(UnmanagedType.U1)] bool forceCritical,",
        "    [MarshalAs(UnmanagedType.U1)] bool disableWakeEvent);",
        '  [DllImport("user32.dll", SetLastError=true, CharSet=CharSet.Auto)]',
        "  public static extern IntPtr SendMessageTimeout(",
        "    IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam,",
        "    uint flags, uint timeout, out UIntPtr result);",
        "  public static void Suspend() {",
        "    SYSTEM_POWER_CAPABILITIES caps = new SYSTEM_POWER_CAPABILITIES();",
        "    bool legacy = GetPwrCapabilities(out caps) &&",
        "      (caps.SystemS1 || caps.SystemS2 || caps.SystemS3);",
        "    if (legacy && SetSuspendState(false, false, false)) {",
        "      return;",
        "    }",
        "    UIntPtr res;",
        "    SendMessageTimeout(",
        "      (IntPtr)0xFFFF, 0x0112, (IntPtr)0xF170, (IntPtr)2, 0x0002, 2000, out res);",
        "  }",
        "}",
        "'@",
        "[ArtemisSleep]::Suspend()",
        "",
    ]
)

_SLEEP_CHILD_ENCODED = base64.b64encode(_SLEEP_CHILD_SCRIPT.encode("utf-16-le")).decode("ascii")

SLEEP_SCRIPT = "\n".join(
    [
        "$ErrorActionPreference = 'Stop'",
        "try {",
        "  $childArgs = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', "
        f"'-EncodedCommand', '{_SLEEP_CHILD_ENCODED}')",
        "  Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList $childArgs",
        "} catch { exit 4 }",
        "exit 0",
        "",
    ]
)


@dataclass(frozen=True)
class WindowInfo:
    id: int
    title: str
    process: str
    active: bool


@dataclass(frozen=True)
class SystemOutcome:
    status: Literal["ok", "sent", "unavailable", "error"]
    message: str
    windows: tuple[WindowInfo, ...] = ()
    truncated: bool = False
    level: int | None = None
    muted: bool | None = None


def _clean_line(text: str, limit: int) -> str:
    """Kontrol karakterlerini atar, tek satıra indirir, kısaltır.

    Pencere başlıkları e-posta konusu veya belge adı taşıyabilir: NUL/ESC gibi karakterler
    JSONL denetim kaydını ve terminali bozabilir, satır sonları da istem enjeksiyonuna yarar.
    """
    # Satır ayırıcılar (\t\r\n, U+0085, U+2028/2029) boşluk olur; diğer kontrol ve biçim
    # karakterleri (ESC, yön işaretleri, sıfır genişlik) atılır: görünmez yön karakterleri
    # başlığı modele kullanıcının gördüğünden farklı gösterebilir.
    pieces: list[str] = []
    for ch in text:
        category = unicodedata.category(ch)
        if ch in "\t\r\n\x85" or category in {"Zl", "Zp"}:
            pieces.append(" ")
        elif category not in {"Cc", "Cf", "Cs", "Co"}:
            pieces.append(ch)
    return " ".join("".join(pieces).split())[:limit]


def _parse_payload(stdout: str) -> dict[str, object] | None:
    # `splitlines` U+2028/U+0085'te de böler; PowerShell 5.1 bunları JSON'da kaçışlamaz ve
    # bir sekme başlığı tek satırlık çıktıyı bölebilirdi. Yalnız \n'e göre bölünür, BOM atılır.
    lines = [line.lstrip("\ufeff") for line in stdout.split("\n") if line.strip()]
    if not lines:
        return None
    try:
        payload = json.loads(lines[-1])
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _is_int(value: object) -> bool:
    # bool, int'in alt sınıfıdır; `true` bir düzey/kimlik olarak kabul edilmemeli.
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_windows(raw: object) -> tuple[WindowInfo, ...]:
    if not isinstance(raw, list):
        return ()
    windows: list[WindowInfo] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        window_id = entry.get("id")
        title = entry.get("title")
        process = entry.get("process")
        active = entry.get("active")
        if not (_is_int(window_id) and isinstance(window_id, int) and window_id > 0):
            continue
        if not isinstance(title, str) or not isinstance(process, str):
            continue
        if not isinstance(active, bool):
            continue
        clean_title = _clean_line(title, WINDOW_TITLE_LIMIT)
        if not clean_title:
            continue
        windows.append(
            WindowInfo(
                id=window_id,
                title=clean_title,
                process=_clean_line(process, PROCESS_NAME_LIMIT),
                active=active,
            )
        )
    return tuple(windows)


def _encoded_command(script: str) -> list[str]:
    # `-EncodedCommand`: betik UTF-16-LE + base64; değerler argv'de değil ortamda gider.
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-EncodedCommand",
        encoded,
    ]


def _send_media_key(vk: int) -> None:
    # Neden: ctypes.windll yalnız Windows'ta vardır; erişim çağrı anına bırakılır, böylece
    # modül Linux'ta da içe aktarılır. Önce tuş basılır, sonra KEYEVENTF_KEYUP ile bırakılır.
    import ctypes

    windll = getattr(ctypes, "windll", None)
    if windll is None:
        raise OSError("ctypes.windll bulunamadı.")
    user32 = windll.user32
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 0x0002, 0)


def _media_app_name(app_id: object) -> str:
    """AUMID'den ("SpotifyAB.SpotifyMusic_x!Spotify", "Brave") kısa uygulama adı."""
    raw = app_id if isinstance(app_id, str) else ""
    name = raw.rsplit("!", 1)[-1].removesuffix(".exe")
    return _clean_line(name, 40) or "medya uygulaması"


def _open_uri(uri: str) -> None:
    # Neden: os.startfile yalnız Windows'ta vardır; erişim çağrı anına bırakılır.
    import os

    startfile = getattr(os, "startfile", None)
    if startfile is None:
        raise OSError("os.startfile bulunamadı.")
    startfile(uri)


class SystemControl:
    def __init__(
        self,
        *,
        runner: Runner = subprocess.run,
        platform: str | None = None,
        timeout: float = 15.0,
        key_sender: Callable[[int], None] | None = None,
        uri_opener: Callable[[str], None] | None = None,
    ) -> None:
        self._runner = runner
        self._platform = sys.platform if platform is None else platform
        self._timeout = timeout
        self._key_sender = _send_media_key if key_sender is None else key_sender
        self._uri_opener = _open_uri if uri_opener is None else uri_opener

    def _available(self) -> bool:
        return self._platform == "win32"

    @staticmethod
    def _unavailable() -> SystemOutcome:
        return SystemOutcome("unavailable", _UNAVAILABLE_MESSAGE)

    def _run(
        self, command: list[str], env_extra: dict[str, str], label: str
    ) -> subprocess.CompletedProcess[str] | SystemOutcome:
        env = {**child_environment(), **env_extra}
        try:
            return self._runner(
                command,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self._timeout,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            return SystemOutcome("error", f"{label} zaman aşımına uğradı.")
        except (OSError, ValueError) as error:
            # İstisna metni yol/ortam ayrıntısı taşıyabilir; yalnız tür adı yazılır.
            return SystemOutcome("error", f"{label} başlatılamadı ({type(error).__name__}).")

    def _run_script(
        self, script: str, env_extra: dict[str, str], label: str
    ) -> subprocess.CompletedProcess[str] | SystemOutcome:
        return self._run(_encoded_command(script), env_extra, label)

    def list_windows(self) -> SystemOutcome:
        if not self._available():
            return self._unavailable()
        completed = self._run_script(WINDOW_LIST_SCRIPT, {}, "Pencere listesi")
        if isinstance(completed, SystemOutcome):
            return completed
        # stderr bilerek mesaja alınmaz: pencere başlığı veya yol bilgisi taşıyabilir.
        if completed.returncode != 0:
            return SystemOutcome(
                "error", f"Pencereler listelenemedi (çıkış kodu {completed.returncode})."
            )
        payload = _parse_payload(completed.stdout or "")
        if payload is None or not isinstance(payload.get("windows"), list):
            return SystemOutcome("error", "Pencere listesi çıktısı anlaşılamadı.")
        windows = _parse_windows(payload["windows"])
        truncated = payload.get("truncated") is True
        if len(windows) > WINDOW_LIMIT:
            windows = windows[:WINDOW_LIMIT]
            truncated = True
        if not windows:
            return SystemOutcome("ok", "Açık pencere bulunamadı.", truncated=truncated)
        message = f"{len(windows)} pencere bulundu."
        if truncated:
            message = f"{len(windows)} pencere gösteriliyor (liste kısaltıldı)."
        return SystemOutcome("ok", message, windows=windows, truncated=truncated)

    def control_window(
        self, window_id: int, action: WindowAction, screen: int | None = None
    ) -> SystemOutcome:
        if not _is_int(window_id) or window_id <= 0:
            raise ValueError(f"Geçersiz pencere kimliği: {window_id!r}")
        if action not in _WINDOW_ACTIONS:
            raise ValueError(f"Geçersiz pencere işlemi: {action!r}")
        # Neden: Yanlış ekran hedefi pencereyi beklenmedik bir monitöre taşıyabilir.
        # Sınırı Python'da doğrulayarak betiğe yalnızca güvenli hedef iletiyoruz.
        if action == "move_to_screen":
            if screen is None or not _is_int(screen) or not (1 <= screen <= 8):
                raise ValueError(f"Geçersiz ekran numarası: {screen!r}")
        elif screen is not None:
            raise ValueError("Ekran numarası yalnız move_to_screen işleminde verilebilir.")
        if not self._available():
            return self._unavailable()
        env = {"ARTEMIS_WINDOW_ID": str(window_id), "ARTEMIS_WINDOW_ACTION": action}
        if action == "move_to_screen" and screen is not None:
            # Neden: Ekran hedefi özel kullanıcı girdisidir; argv sabit kalmalı, değer
            # yalnızca doğrulanmış olarak ortam değişkeninde taşınmalıdır.
            env["ARTEMIS_WINDOW_SCREEN"] = str(screen)
        completed = self._run_script(WINDOW_CONTROL_SCRIPT, env, "Pencere işlemi")
        if isinstance(completed, SystemOutcome):
            return completed
        code = completed.returncode
        if code == 5:
            return SystemOutcome("error", "Pencere bulunamadı.")
        if code == 6:
            return SystemOutcome("error", "Windows odağı engelledi; pencere öne getirilemedi.")
        if code == 7:
            return SystemOutcome("error", "Pencere işlemi uygulandı ama sonuç doğrulanamadı.")
        if code == 8:
            return SystemOutcome("error", "Böyle bir ekran yok.")
        if code != 0:
            return SystemOutcome("error", f"Pencere işlemi başarısız (çıkış kodu {code}).")
        payload = _parse_payload(completed.stdout or "")
        if payload is None or payload.get("ok") is not True:
            return SystemOutcome("error", "Pencere işlemi çıktısı anlaşılamadı.")
        return SystemOutcome("ok", "Pencere işlemi tamamlandı ve doğrulandı.")

    def set_volume(self, level: int | None, muted: bool | None) -> SystemOutcome:
        if level is None and muted is None:
            raise ValueError("Ses için düzey ya da sessiz değeri verilmeli.")
        if level is not None and (not _is_int(level) or not 0 <= level <= 100):
            raise ValueError(f"Geçersiz ses düzeyi: {level!r}")
        if muted is not None and not isinstance(muted, bool):
            raise ValueError(f"Geçersiz sessiz değeri: {muted!r}")
        if not self._available():
            return self._unavailable()
        env = {
            "ARTEMIS_VOLUME_LEVEL": "" if level is None else str(level),
            "ARTEMIS_VOLUME_MUTE": "" if muted is None else ("1" if muted else "0"),
        }
        completed = self._run_script(VOLUME_SCRIPT, env, "Ses ayarı")
        if isinstance(completed, SystemOutcome):
            return completed
        code = completed.returncode
        if code == 3:
            return SystemOutcome("unavailable", "Ses aygıtı bulunamadı.")
        if code != 0:
            return SystemOutcome("error", f"Ses ayarlanamadı (çıkış kodu {code}).")
        payload = _parse_payload(completed.stdout or "")
        read_level = None if payload is None else payload.get("level")
        read_muted = None if payload is None else payload.get("muted")
        if (
            not _is_int(read_level)
            or not isinstance(read_level, int)
            or not isinstance(read_muted, bool)
            or not 0 <= read_level <= 100
        ):
            return SystemOutcome("error", "Ses ayarı çıktısı anlaşılamadı.")
        if level is not None and abs(read_level - level) > 1:
            return SystemOutcome(
                "error",
                f"Ses düzeyi doğrulanamadı: istenen {level}, okunan {read_level}.",
                level=read_level,
                muted=read_muted,
            )
        if muted is not None and read_muted != muted:
            return SystemOutcome(
                "error",
                "Sessiz durumu doğrulanamadı.",
                level=read_level,
                muted=read_muted,
            )
        state = "sessiz" if read_muted else "açık"
        return SystemOutcome(
            "ok",
            f"Ses düzeyi %{read_level}, ses {state}.",
            level=read_level,
            muted=read_muted,
        )

    def set_brightness(self, level: int) -> SystemOutcome:
        if not _is_int(level) or not 0 <= level <= 100:
            raise ValueError(f"Geçersiz parlaklık düzeyi: {level!r}")
        if not self._available():
            return self._unavailable()
        env = {"ARTEMIS_BRIGHTNESS_LEVEL": str(level)}
        completed = self._run_script(BRIGHTNESS_SCRIPT, env, "Parlaklık ayarı")
        if isinstance(completed, SystemOutcome):
            return completed
        code = completed.returncode
        if code == 3:
            return SystemOutcome("unavailable", "Bu ekran parlaklık ayarını desteklemiyor.")
        if code != 0:
            return SystemOutcome("error", f"Parlaklık ayarlanamadı (çıkış kodu {code}).")
        payload = _parse_payload(completed.stdout or "")
        read_level = None if payload is None else payload.get("level")
        if not _is_int(read_level) or not isinstance(read_level, int):
            return SystemOutcome("error", "Parlaklık ayarı çıktısı anlaşılamadı.")
        if abs(read_level - level) > 1:
            return SystemOutcome(
                "error",
                f"Parlaklık doğrulanamadı: istenen {level}, okunan {read_level}.",
                level=read_level,
            )
        return SystemOutcome("ok", f"Parlaklık %{read_level}.", level=read_level)

    def power(self, action: PowerAction, *, delay_seconds: int = 60) -> SystemOutcome:
        if action not in _POWER_ACTIONS:
            raise ValueError(f"Geçersiz güç işlemi: {action!r}")
        if action in ("shutdown", "restart") and (
            not _is_int(delay_seconds)
            or not MIN_SHUTDOWN_DELAY <= delay_seconds <= MAX_SHUTDOWN_DELAY
        ):
            raise ValueError(
                f"Gecikme {MIN_SHUTDOWN_DELAY}-{MAX_SHUTDOWN_DELAY} saniye olmalı: "
                f"{delay_seconds!r}"
            )
        if not self._available():
            return self._unavailable()
        if action == "lock":
            return self._lock_or_sleep(LOCK_SCRIPT, "Kilitleme", "Kilitleme komutu gönderildi.")
        if action == "sleep":
            return self._lock_or_sleep(SLEEP_SCRIPT, "Uyku", "Uyku komutu gönderildi.")
        if action == "cancel_shutdown":
            return self._cancel_shutdown()
        return self._schedule_shutdown(action, delay_seconds)

    def media_key(self, action: str) -> SystemOutcome:
        if action not in _MEDIA_KEYS:
            raise ValueError(f"Geçersiz medya işlemi: {action!r}")
        if not self._available():
            return self._unavailable()
        try:
            self._key_sender(_MEDIA_KEYS[action])
        except OSError:
            return SystemOutcome("error", "Medya komutu gönderilemedi.")
        label = _MEDIA_LABELS[action]
        return SystemOutcome(
            "sent",
            f"{label} için komut gönderildi; çalarda etkisi doğrulanamadı.",
        )

    def media_session(
        self, action: str, target: str = "auto", seek_seconds: int | None = None
    ) -> SystemOutcome:
        """Medya komutunu hedef oturuma verir; etkisi geri okunarak doğrulanır."""
        seeking = action == "seek"
        if not seeking and action not in _SESSION_ACTIONS:
            raise ValueError(f"Geçersiz medya işlemi: {action!r}")
        if seeking and (not _is_int(seek_seconds) or cast(int, seek_seconds) < 0):
            raise ValueError(f"Geçersiz konum: {seek_seconds!r}")
        if target not in _MEDIA_TARGETS:
            raise ValueError(f"Geçersiz medya hedefi: {target!r}")
        if not self._available():
            return self._unavailable()
        env = {"ARTEMIS_MEDIA_ACTION": action, "ARTEMIS_MEDIA_TARGET": target}
        if seeking:
            env["ARTEMIS_MEDIA_SEEK"] = str(seek_seconds)
        completed = self._run_script(MEDIA_SESSION_SCRIPT, env, "Medya komutu")
        if isinstance(completed, SystemOutcome) or completed.returncode == 4:
            # Oturum API'si çalışmadıysa hedefsiz komutta eski yol: medya tuşu.
            # Sarmanın tuş karşılığı yok.
            if target == "auto" and not seeking:
                return self.media_key(_SESSION_ACTIONS[action])
            return SystemOutcome("error", "Medya oturumlarına erişilemedi.")
        payload = _parse_payload(completed.stdout or "")
        if completed.returncode == 9:
            apps = payload.get("apps") if payload else None
            names = sorted({_media_app_name(app) for app in apps}) if isinstance(apps, list) else []
            joined = ", ".join(names) or "birden çok uygulama"
            return SystemOutcome(
                "error",
                f"Aynı anda birden çok kaynak çalıyor ({joined}); komut gönderilmedi. "
                "Müziği mi videoyu mu kastettiğini sor.",
            )
        if completed.returncode == 5:
            kind = {"music": "müzik", "video": "video"}.get(target, "medya")
            return SystemOutcome("error", f"Açık bir {kind} oturumu bulunamadı.")
        if completed.returncode == 7:
            return SystemOutcome(
                "unavailable",
                "Bu oynatıcı konuma atlamayı desteklemiyor (ör. canlı yayın); sarılmadı.",
            )
        if completed.returncode == 8:
            return SystemOutcome("error", "İstenen an videonun süresini aşıyor; sarılmadı.")
        if completed.returncode != 0 or payload is None:
            return SystemOutcome(
                "error", f"Medya komutu başarısız (çıkış kodu {completed.returncode})."
            )
        app = _media_app_name(payload.get("app"))
        if seeking:
            position = format_position(cast(int, seek_seconds))
            if payload.get("accepted") is not True:
                return SystemOutcome("error", f"{app} sarma komutunu kabul etmedi.")
            if payload.get("changed") is True:
                return SystemOutcome("ok", f"{app}: {position} konumuna sarıldı.")
            return SystemOutcome(
                "sent", f"{app}: {position} için sarma komutu gönderildi; konum doğrulanamadı."
            )
        label = _MEDIA_LABELS_SESSION.get(action) or _MEDIA_LABELS[action]
        if payload.get("accepted") is not True:
            return SystemOutcome("error", f"{app} {label.lower()} komutunu kabul etmedi.")
        after = _MEDIA_STATUS_LABELS.get(str(payload.get("after")), "durumu bilinmiyor")
        if payload.get("changed") is True:
            # play_pause tek tuştur: "duraklatma yapıldı" yazılırsa model devam ettirince de
            # "duraklattım" diyor (canlı test). Yalnız sonuç durumu söylenir.
            if action in ("play_pause", "play", "pause"):
                result = {
                    "Playing": "devam ettirildi, şu an çalıyor",
                    "Paused": "duraklatıldı",
                }.get(str(payload.get("after")), f"durumu değişti, şu an {after}")
                return SystemOutcome("ok", f"{app} {result}.")
            return SystemOutcome("ok", f"{app}: {label.lower()} yapıldı, şu an {after}.")
        return SystemOutcome(
            "sent", f"{app}: {label.lower()} komutu gönderildi; etkisi doğrulanamadı ({after})."
        )

    def spotify_search(self, query: str) -> SystemOutcome:
        cleaned = query.strip()
        if not cleaned or len(cleaned) > _SPOTIFY_QUERY_LIMIT:
            raise ValueError(f"Geçersiz Spotify arama metni: {query!r}")
        if not self._available():
            return self._unavailable()
        uri = f"spotify:search:{urllib.parse.quote(cleaned)}"
        try:
            self._uri_opener(uri)
        except OSError:
            return SystemOutcome(
                "error", "Spotify açılamadı; uygulama kurulu olmayabilir."
            )
        return SystemOutcome(
            "sent",
            f"Spotify'da '{cleaned}' araması açıldı; çalma doğrulanamadı.",
        )

    def _lock_or_sleep(self, script: str, label: str, sent_message: str) -> SystemOutcome:
        completed = self._run_script(script, {}, label)
        if isinstance(completed, SystemOutcome):
            return completed
        if completed.returncode != 0:
            return SystemOutcome(
                "error", f"{label} komutu başarısız (çıkış kodu {completed.returncode})."
            )
        # Komutun verildiği bilinir; gerçekleştiği (kilit ekranı, uyku) doğrulanmaz.
        return SystemOutcome("sent", sent_message)

    def _schedule_shutdown(self, action: str, delay_seconds: int) -> SystemOutcome:
        restart = action == "restart"
        template = _RESTART_COMMENT if restart else _SHUTDOWN_COMMENT
        command = [
            "shutdown.exe",
            "/r" if restart else "/s",
            "/t",
            str(delay_seconds),
            "/c",
            t(template).format(delay=delay_seconds),
        ]
        completed = self._run(command, {}, "Kapatma komutu")
        if isinstance(completed, SystemOutcome):
            return completed
        code = completed.returncode
        if code == 1190:
            return SystemOutcome("error", "Zaten planlanmış bir kapatma var.")
        if code != 0:
            return SystemOutcome("error", f"Kapatma komutu başarısız (çıkış kodu {code}).")
        what = "Yeniden başlatma" if restart else "Kapatma"
        return SystemOutcome(
            "sent",
            f"{what} komutu gönderildi: {delay_seconds} saniye sonra gerçekleşecek. "
            "İptal etmek için kapatmayı iptal edebilirsiniz.",
        )

    def _cancel_shutdown(self) -> SystemOutcome:
        completed = self._run(["shutdown.exe", "/a"], {}, "Kapatma iptali")
        if isinstance(completed, SystemOutcome):
            return completed
        code = completed.returncode
        if code == 1116:
            return SystemOutcome("error", "İptal edilecek planlanmış kapatma yok.")
        if code != 0:
            return SystemOutcome("error", f"Kapatma iptal edilemedi (çıkış kodu {code}).")
        return SystemOutcome("ok", "Planlanan kapatma iptal edildi.")

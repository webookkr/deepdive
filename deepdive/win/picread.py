"""Reads the letters in places that are only drawn (a slide in 한쇼, the page in 한글) with the text recognition built into Windows.
Nothing is downloaded and nothing leaves the computer. One helper stays on: about a second the first time, then a few tenths."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading

PS = r"""
$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$as=([System.WindowsRuntimeSystemExtensions].GetMethods()|?{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function W($op,$t){$k=$as.MakeGenericMethod($t).Invoke($null,@($op));[void]$k.Wait(8000);$k.Result}
$eng=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]::new('ko'))
if(-not $eng){$eng=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()}
[Console]::Out.WriteLine('ready')
while($null -ne ($p=[Console]::In.ReadLine())){
 try{
  $f=W ([Windows.Storage.StorageFile]::GetFileFromPathAsync($p)) ([Windows.Storage.StorageFile])
  $s=W ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $d=W ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $b=W ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $r=W ($eng.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult]); $s.Dispose()
  $o=@($r.Lines|%{$l=$_;$w=@($l.Words|%{$_.BoundingRect});$x=($w|%{$_.X}|measure -Min).Minimum;$y=($w|%{$_.Y}|measure -Min).Minimum;$x2=($w|%{$_.X+$_.Width}|measure -Max).Maximum;$y2=($w|%{$_.Y+$_.Height}|measure -Max).Maximum;,@($l.Text,[int]$x,[int]$y,[int]$x2,[int]$y2)})
  [Console]::Out.WriteLine('['+(@($o|%{'['+(ConvertTo-Json $_[0] -Compress)+','+($_[1..4] -join ',')+']'}) -join ',')+']')
 }catch{[Console]::Out.WriteLine('!'+$_.Exception.Message.Replace("`n",' '))}
}
"""
_p, _lock = None, threading.Lock()


def _helper():
    global _p
    if _p is None or _p.poll() is not None:
        f = os.path.join(tempfile.gettempdir(), "deepdive_picread.ps1")
        with open(f, "w", encoding="utf-8-sig") as o:
            o.write(PS)
        _p = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", f], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", creationflags=0x08000000)
        while (s := _p.stdout.readline()) and s.strip().lstrip("\ufeff") != "ready":
            pass
    return _p


def lines(img, grow: float = 1.5) -> list:
    """[(text, left, top, right, bottom)] in points of the picture; [] when nothing can be read."""
    f = os.path.join(tempfile.gettempdir(), f"deepdive_pic_{os.getpid()}.png")
    with _lock:
        try:
            g = min(grow, 2500 / max(img.size))
            img.convert("RGB").resize((int(img.width * g), int(img.height * g))).save(f, compress_level=1)
            p = _helper()
            p.stdin.write(f + "\n")
            p.stdin.flush()
            s = p.stdout.readline().strip().lstrip("\ufeff")
            return [(t, *(int(v / g) for v in b)) for t, *b in json.loads(s)] if s.startswith("[") else []
        except (OSError, ValueError):
            return []
        finally:
            try:
                os.remove(f)
            except OSError:
                pass

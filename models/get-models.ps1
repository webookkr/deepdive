# Downloads what "Muse + DeepDive 2B" needs into %LOCALAPPDATA%\DeepDive\models (about 18 GB) and checks it.
#   powershell -ExecutionPolicy Bypass -File models\get-models.ps1            everything
#   ... -Backend cuda-12.4 | cuda-13.5 | vulkan | cpu    chosen by itself when left out
#   powershell -ExecutionPolicy Bypass -File models\get-models.ps1 -HandOnly  only the 2B (1.2 GB) and llama.cpp
param([switch]$HandOnly, [string]$Backend = "")
$ErrorActionPreference = "Stop"; $ProgressPreference = "SilentlyContinue"
$dir = Join-Path $env:LOCALAPPDATA "DeepDive\models"; New-Item -ItemType Directory -Force $dir | Out-Null
function Get-Part($url, $name, $sha) {
  $to = Join-Path $dir $name
  if (Test-Path $to) { if (-not $sha -or (Get-FileHash $to -Algorithm SHA256).Hash -eq $sha) { Write-Host "ok   $name"; return } }
  Write-Host "get  $name"; & curl.exe -L --fail --retry 5 -C - -o "$to.part" $url; if ($LASTEXITCODE) { throw "download failed: $url" }
  if ($sha -and (Get-FileHash "$to.part" -Algorithm SHA256).Hash -ne $sha) { Remove-Item "$to.part"; throw "wrong checksum: $name" }
  Move-Item -Force "$to.part" $to
}
$tag = "b13849"  # the build of llama.cpp this was tried with
if (-not $Backend) {
  $Backend = "vulkan"
  if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    $m = [regex]::Match((& nvidia-smi | Out-String), "CUDA[^:]*Version:\s*([\d.]+)")
    $Backend = if ($m.Success -and [version]$m.Groups[1].Value -ge [version]"13.5") { "cuda-13.5" } else { "cuda-12.4" }
  }
}
$bin = Join-Path $dir "llama"
if (-not (Test-Path (Join-Path $bin "llama-server.exe"))) {
  $names = @("llama-$tag-bin-win-$Backend-x64.zip"); if ($Backend -like "cuda*") { $names += "cudart-llama-bin-win-$Backend-x64.zip" }
  foreach ($n in $names) { Get-Part "https://github.com/ggml-org/llama.cpp/releases/download/$tag/$n" "$tag-$n" ""; Expand-Archive -Force (Join-Path $dir "$tag-$n") $bin }
  $exe = Get-ChildItem $bin -Recurse -Filter llama-server.exe | Select-Object -First 1
  if (-not $exe) { throw "llama-server.exe was not in the download" }
  if ($exe.DirectoryName -ne $bin) { Copy-Item -Force (Join-Path $exe.DirectoryName "*") $bin }
}
Get-Part "https://github.com/webookkr/deepdive/releases/download/v0.2.0/deepdive-hand-2b-q4_k_m.gguf" "deepdive-hand-2b-q4_k_m.gguf" "eef9363e3ceeae051ab6eb8cf6fa6939d049499ca5a82e9607b5220ff266e795"
if (-not $HandOnly) {
  $hf = "https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/resolve/main"
  Get-Part "$hf/Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf" "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf" "ded20b3bb3e98b9872a53e6e4c59b4b2e4c77d793c9559ac5c534d415addeb91"
  Get-Part "$hf/mmproj-Muse-Glimmer-1.5-30B-INT4.gguf" "mmproj-Muse-Glimmer-1.5-30B-INT4.gguf" "7b7ccaf0d05732d42c6c41add16616086cffdf426c7c55b9460db82429da2827"
}
Write-Host "`nDone. Next: models\serve-models.cmd"

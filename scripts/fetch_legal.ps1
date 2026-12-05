param([string]$QtVersion = "6.12.0")

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$destination = Join-Path $PSScriptRoot "third_party"
New-Item -ItemType Directory -Force -Path $destination | Out-Null
$sources = [ordered]@{}
$qtDocs = "https://doc.qt.io/qt-$($QtVersion -replace '\.\d+$', '')/"
$licenseBase = "https://code.qt.io/cgit/pyside/pyside-setup.git/plain/LICENSES/"
foreach ($name in @("LGPL-3.0-only.txt", "GPL-3.0-only.txt", "GPL-2.0-only.txt", "Qt-GPL-exception-1.0.txt", "BSD-3-Clause.txt")) {
    $relative = "pyside-LICENSES/$name"
    $target = Join-Path $destination $relative
    New-Item -ItemType Directory -Force -Path (Split-Path $target -Parent) | Out-Null
    $url = "$licenseBase$($name)?h=v$QtVersion"
    Invoke-WebRequest -Uri $url -OutFile $target -TimeoutSec 60
    $sources[$relative] = @{url=$url; revision="v$QtVersion"; sha256=(Get-FileHash $target -Algorithm SHA256).Hash.ToLowerInvariant()}
}
$indexUrl = "${qtDocs}licenses-used-in-qt.html"
$index = Invoke-WebRequest -Uri $indexUrl -TimeoutSec 60
$notices = @("licenses-used-in-qt.html") + @($index.Links |
    Where-Object href -Match '^(qtcore|qtgui|qtnetwork|qtwidgets|qtqml|qtquick|qtmultimedia|qtimageformats|qtsvg|qtopengl)-attribution[^?#]*\.html$' |
    Select-Object -ExpandProperty href -Unique)
foreach ($name in $notices) {
    $url = "$qtDocs$name"
    $relative = "qt-third-party-notices/$name"
    $target = Join-Path $destination $relative
    New-Item -ItemType Directory -Force -Path (Split-Path $target -Parent) | Out-Null
    Invoke-WebRequest -Uri $url -OutFile $target -TimeoutSec 60
    $sources[$relative] = @{url=$url; revision="Qt $QtVersion documentation"; sha256=(Get-FileHash $target -Algorithm SHA256).Hash.ToLowerInvariant()}
}
$sources | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $destination "sources.json") -Encoding utf8
Invoke-WebRequest -Uri 'https://www.apache.org/licenses/LICENSE-2.0.txt' -OutFile (Join-Path $root "LICENSE") -TimeoutSec 60
Write-Output "Downloaded $($sources.Count) upstream legal documents."

[CmdletBinding()]
param(
    [string]$Python = 'python',
    [switch]$SkipCompile
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
# La versión sale de la ventana nativa (native/Cargo.toml): ZDGE.exe ya no usa Tauri ni WebView2.
$version = ((Get-Content native/Cargo.toml) -match '^version = ' | Select-Object -First 1) -replace '^version = "(.*)"$', '$1'
$cache = Join-Path $root 'build/downloads'
$stage = Join-Path $root ('build/package-' + [guid]::NewGuid().ToString('N'))
$runtime = Join-Path $stage 'runtime'
$output = Join-Path $root 'dist'
New-Item -ItemType Directory -Force -Path $cache,$stage,$runtime,$output | Out-Null

function Run-Native([string]$Command, [string[]]$Arguments) {
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Command failed with exit code $LASTEXITCODE" }
}
function Download-Verified([string]$Url, [string]$Destination, [string]$Sha256) {
    if (!(Test-Path -LiteralPath $Destination)) {
        Run-Native 'curl.exe' @('--fail','--location','--retry','2','--connect-timeout','20','--max-time','180','--output',$Destination,$Url)
    }
    if ((Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash -ne $Sha256) {
        throw "Checksum mismatch: $Destination. Remove the invalid cached download and retry."
    }
}

if (!$SkipCompile) {
    # VCRUNTIME140.dll no viene con Windows: sin esto ZDGE.exe no abre en un Windows recién instalado.
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS = '-C target-feature=+crt-static'
    try { Run-Native 'cargo.exe' @('build','--release','--locked','--manifest-path','native/Cargo.toml') }
    finally { Remove-Item Env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS -ErrorAction SilentlyContinue }
}
foreach ($required in @('native/target/release/zdge-native.exe','LICENSE')) {
    if (!(Test-Path -LiteralPath $required)) { throw "Missing build input: $required" }
}

if ([Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes((Join-Path $root 'native/target/release/zdge-native.exe'))) -match '(?i)vcruntime140|msvcp140') {
    throw 'zdge-native.exe necesita el paquete de Visual C++, que un Windows limpio no tiene. Compila sin -SkipCompile.'
}

# Python's published SHA-256, from python.org/downloads/release/python-31411/.
$archive = Join-Path $cache 'python-3.14.11-embed-amd64.zip'
Download-Verified 'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip' $archive '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
Expand-Archive -LiteralPath $archive -DestinationPath $runtime
# Isolated embedded runtime: only its standard library, bundled dependencies and app root.
@('python314.zip','.', '..','Lib/site-packages','import site') | Set-Content (Join-Path $runtime 'python314._pth') -Encoding ascii
Run-Native $Python @('-m','pip','install','--disable-pip-version-check','--ignore-installed','--no-compile','--only-binary=:all:','--platform','win_amd64','--python-version','3.14','--implementation','cp','--abi','cp314','--abi','abi3','--target',(Join-Path $runtime 'Lib/site-packages'),'-r','requirements.txt')

$modules = @('appinfo','apps','audit','autostart','bench','cleanup','compare','culprit','doctor','dpc','fixes','frames','frametrace','gamemode','games','gm_consts','journal','light','session_osd','session_report','session_services','irq','livefps','matchlog','migrate','native','netopt','overlayfix','noise','pacing','persist','rules','paths','retire','sensors','summary','ui_server','ui_activity','ui_apps','ui_net','ui_overlay','ui_scan','ui_stats','updater','zdge','zsign')
foreach ($module in $modules) { Copy-Item -LiteralPath "$module.py" -Destination $stage }
Copy-Item -LiteralPath 'native/target/release/zdge-native.exe' -Destination (Join-Path $stage 'ZDGE.exe')
Set-Content -LiteralPath (Join-Path $stage 'version.txt') -Value $version -Encoding ascii -NoNewline  # updater.current_version
foreach ($file in @('config.default.json','LICENSE','THIRD_PARTY_NOTICES.md','README.md','README.es.md')) { Copy-Item -LiteralPath $file -Destination $stage }
Copy-Item -LiteralPath 'licenses' -Destination (Join-Path $stage 'licenses') -Recurse  # THIRD_PARTY_NOTICES.md: los textos completos
# PresentMon dentro del instalador, en la carpeta del programa (solo la cambia un administrador): el motor elevado nunca
# ejecuta nada de la carpeta de datos del usuario. Versión fijada con el SHA-256 que publica GitHub para ese archivo.
$pm = Join-Path $cache 'PresentMon-2.6.1-x64.exe'
Download-Verified 'https://github.com/GameTechDev/PresentMon/releases/download/v2.6.1/PresentMon-2.6.1-x64.exe' $pm '809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a'
New-Item -ItemType Directory -Force -Path (Join-Path $stage 'tools') | Out-Null
Copy-Item -LiteralPath $pm -Destination (Join-Path $stage 'tools')
Copy-Item -LiteralPath 'native/ui/img/icon.png' -Destination (Join-Path $stage 'icon.png')  # icono de las notificaciones (summary.py)
Run-Native (Join-Path $runtime 'python.exe') @('-B','-c','import psutil, PIL, compression.zstd, paths, cleanup, apps, ui_server, ui_activity, ui_apps, ui_net, ui_overlay, ui_scan, ui_stats, gamemode, compare, gm_consts, journal, light, session_services, session_osd, session_report, dpc, frametrace, netopt, summary, updater, migrate, livefps, sensors, overlayfix, persist, retire, rules, zsign, zdge; print(1)')

# Instalador propio (setup/): el paquete va dentro del .exe; ZDGE_PAYLOAD_BYTES alimenta la barra de progreso.
$payload = Join-Path $root 'build/payload.zip'
if (Test-Path -LiteralPath $payload) { Remove-Item -LiteralPath $payload }
Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $payload -CompressionLevel Optimal
$env:ZDGE_PAYLOAD = $payload
$env:ZDGE_PAYLOAD_BYTES = [string]((Get-ChildItem -LiteralPath $stage -Recurse -File | Measure-Object Length -Sum).Sum)
$env:CARGO_TARGET_DIR = Join-Path $root 'build/setup-target'
try {
    Run-Native 'cargo.exe' @('build','--release','--locked','--manifest-path','setup/Cargo.toml')
} finally {
    Remove-Item Env:ZDGE_PAYLOAD, Env:ZDGE_PAYLOAD_BYTES, Env:CARGO_TARGET_DIR -ErrorAction SilentlyContinue
}
Copy-Item -LiteralPath (Join-Path $root 'build/setup-target/release/zdge-setup.exe') -Destination (Join-Path $output "ZDGE-$version-setup.exe") -Force
$zip = Join-Path $output "ZDGE-$version-windows-x64.zip"
Copy-Item -LiteralPath $payload -Destination $zip -Force
$assets = @((Join-Path $output "ZDGE-$version-setup.exe"), $zip)
$assets | ForEach-Object { $h=Get-FileHash -LiteralPath $_ -Algorithm SHA256; "$($h.Hash.ToLower())  $([IO.Path]::GetFileName($_))" } | Set-Content (Join-Path $output 'SHA256SUMS.txt') -Encoding ascii
# La app solo instala releases cuya lista de huellas viene firmada con la clave de ZDGE (updater.PUBLIC_KEY). La clave
# privada vive fuera del repositorio: ZDGE_SIGNING_KEY o %USERPROFILE%\.zdge-release\signing.key.
Run-Native (Join-Path $runtime 'python.exe') @('-B', (Join-Path $root 'scripts/sign_release.py'), (Join-Path $output 'SHA256SUMS.txt'))
Write-Host "Release built in $output"
Write-Host "Staged app for smoke testing: $stage"

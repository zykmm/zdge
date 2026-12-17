# Publica una versión nueva de ZDGE en GitHub: las apps instaladas (1.2.5 o más nueva) la ven en unas horas, la
# descargan, comprueban su SHA256 y se actualizan con un clic.
#
# Antes de ejecutarlo:
#   1. Sube la versión en native/Cargo.toml, setup/Cargo.toml y setup/tauri.conf.json (la misma en los tres).
#   2. Escribe lo nuevo en CHANGELOG.md bajo «## [x.y.z] - fecha»: son las notas de la release.
#   3. Haz commit de todo.
# Luego:  powershell -ExecutionPolicy Bypass -File scripts\publish-release.ps1
# Necesita la CLI de GitHub (gh) con sesión iniciada: gh auth login
# GPL-3.0-only.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

$version = ((Get-Content native/Cargo.toml) -match '^version = ' | Select-Object -First 1) -replace '^version = "(.*)"$', '$1'
foreach ($f in @('setup/Cargo.toml')) {
    $v = ((Get-Content $f) -match '^version = ' | Select-Object -First 1) -replace '^version = "(.*)"$', '$1'
    if ($v -ne $version) { throw "$f dice $v y native/Cargo.toml dice ${version}: pon la misma versión en los dos." }
}
if ((Get-Content setup/tauri.conf.json -Raw) -notmatch """version"": ""$([regex]::Escape($version))""") {
    throw "setup/tauri.conf.json no tiene la versión $version."
}
if (git status --porcelain) { throw 'Hay cambios sin commit: haz commit antes de publicar.' }
if (git tag --list "v$version") { throw "La versión $version ya está publicada (tag v$version). Sube el número de versión." }

$log = Get-Content CHANGELOG.md -Raw
$m = [regex]::Match($log, "(?ms)^## \[$([regex]::Escape($version))\][^\n]*\n(.*?)(?=^## \[)")
if (-not $m.Success -or -not $m.Groups[1].Value.Trim()) { throw "CHANGELOG.md no tiene notas para ## [$version]." }
$notes = Join-Path $env:TEMP "zdge-notes-$version.md"
Set-Content -LiteralPath $notes -Value $m.Groups[1].Value.Trim() -Encoding utf8

& powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build-release.ps1
if ($LASTEXITCODE) { throw 'La compilación falló: no se publica nada.' }
$assets = @("dist/ZDGE-$version-setup.exe", "dist/ZDGE-$version-windows-x64.zip", 'dist/SHA256SUMS.txt', 'dist/SHA256SUMS.txt.sig')
foreach ($a in $assets) { if (-not (Test-Path $a)) { throw "Falta $a." } }

git push origin HEAD
if ($LASTEXITCODE) { throw 'git push falló.' }
# el actualizador busca exactamente ZDGE-<versión>-setup.exe, SHA256SUMS.txt y su firma SHA256SUMS.txt.sig
gh release create "v$version" @assets --target (git rev-parse HEAD) --title "ZDGE $version" --notes-file $notes
if ($LASTEXITCODE) { throw 'gh release create falló.' }
Write-Host "ZDGE $version publicada. Las apps instaladas la verán en menos de 6 h (la comprobación se guarda 6 h)."

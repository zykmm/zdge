$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE)" } }
python -c "import sys; assert sys.version_info >= (3,14), 'Python 3.14+ required / Se necesita Python 3.14+'"
Check-Exit
python -m venv .venv
Check-Exit
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
Check-Exit
npm.cmd ci --prefix ui
Check-Exit
npm.cmd run build --prefix ui
Check-Exit
cargo build --release --locked --manifest-path app/Cargo.toml
Check-Exit
Copy-Item -LiteralPath app/target/release/zdge.exe -Destination ZDGE.exe
Write-Host 'Ready / Listo: .\ZDGE.exe'

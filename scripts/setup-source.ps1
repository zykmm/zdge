$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE)" } }
python -c "import sys; assert sys.version_info >= (3,14), 'Python 3.14+ required / Se necesita Python 3.14+'"
Check-Exit
python -m venv .venv
Check-Exit
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
Check-Exit
# ZDGE.exe: ventana nativa en Rust (Slint), sin WebView2 ni Node
cargo build --release --locked --manifest-path native/Cargo.toml
Check-Exit
Copy-Item -LiteralPath native/target/release/zdge-native.exe -Destination ZDGE.exe
Write-Host 'Ready / Listo: .\ZDGE.exe'

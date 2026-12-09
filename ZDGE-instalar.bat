@echo off
rem Instala ZDGE sin abrir la app: queda activo ya y en cada inicio de Windows, sin ninguna ventana.
rem Se apaga en Administrador de tareas > Aplicaciones de arranque > ZDGE. Quitarlo del todo: python zdge.py uninstall
net session >nul 2>&1 || (powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -Verb RunAs -WindowStyle Hidden -FilePath '%~f0'" & exit /b)
cd /d "%~dp0"
python -c "import psutil, PIL" 2>nul || python -m pip install --user --quiet psutil pillow
start "" pythonw zdge.py install

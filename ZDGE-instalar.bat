@echo off
rem Instala ZDGE sin abrir la app: queda activo ya y en cada inicio de Windows, sin ninguna ventana.
rem Se apaga con el interruptor de la app o con clic derecho en el icono junto al reloj. Quitarlo del todo: python zdge.py uninstall
rem Desde esta carpeta el motor corre SIN administrador (cualquier programa podria cambiar este codigo). Con todo: el instalador de la release.
net session >nul 2>&1 || (powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -Verb RunAs -WindowStyle Hidden -FilePath '%~f0'" & exit /b)
cd /d "%~dp0"
rem versiones fijas (requirements.txt): nada de "la ultima" de PyPI en un programa que arranca con Windows
python -c "import psutil, PIL" 2>nul || python -m pip install --user --quiet -r requirements.txt
start "" pythonw zdge.py install

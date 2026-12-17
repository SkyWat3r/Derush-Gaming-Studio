@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ==========================================
echo   Derush Gaming Studio - Installation
 echo ==========================================
where py >nul 2>nul
if errorlevel 1 (
 echo Python est introuvable. Installe Python depuis python.org et coche "Add python to PATH".
 pause
 exit /b 1
)
py -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
 echo.
 echo Installation echouee. Copie les messages rouges pour diagnostic.
 pause
 exit /b 1
)
echo.
echo Installation terminee. Double-clique LANCER.cmd
pause

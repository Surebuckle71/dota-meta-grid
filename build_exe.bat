@echo off
rem Builds dist\DotaMetaGrid.exe from meta_grid.pyw. Double-click to run.
rem PyInstaller bundles Python + requests + beautifulsoup4 + tkinter into one
rem file, so the .exe runs on Windows PCs that don't have Python installed.
cd /d "%~dp0"
python -m pip install --quiet pyinstaller requests beautifulsoup4 || goto :fail
python -m PyInstaller --onefile --windowed --noconfirm --clean --name DotaMetaGrid meta_grid.pyw || goto :fail
echo.
echo Done: %~dp0dist\DotaMetaGrid.exe
pause
exit /b 0

:fail
echo.
echo Build FAILED - see the messages above. Is Python installed and on PATH?
pause
exit /b 1

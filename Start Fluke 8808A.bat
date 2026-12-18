@echo off
rem Double-click to start the Fluke 8808A app using the Python that has pyserial.
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw "fluke8808a_gui.py" & exit /b)
py "fluke8808a_gui.py"
if errorlevel 1 pause

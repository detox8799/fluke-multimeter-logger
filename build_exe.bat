@echo off
rem Builds "Fluke 8808A Meter.exe": a stand-alone app that runs without Python installed.
rem Double-click this file. The finished .exe appears in the "dist" folder.
cd /d "%~dp0"
echo.
echo === Installing build tools (PyInstaller, pyserial, PyVISA) ===
py -m pip install --upgrade pyinstaller pyserial pyvisa pyvisa-py
if errorlevel 1 goto :fail
echo.
echo === Building the app (about a minute) ===
py -m PyInstaller --noconfirm --clean --onefile --windowed --name "Fluke 8808A Meter" --icon fluke8808a.ico --add-data "fluke8808a.ico;." --hidden-import pyvisa_py --collect-submodules pyvisa_py --collect-submodules pyvisa --copy-metadata pyvisa --copy-metadata pyvisa-py fluke8808a_gui.py
if errorlevel 1 goto :fail
echo.
echo === Done ===
echo Your app: "%~dp0dist\Fluke 8808A Meter.exe"
echo Copy it anywhere. Settings and logs are saved next to the .exe.
explorer "%~dp0dist"
pause
exit /b 0
:fail
echo.
echo Build failed - see the messages above.
pause
exit /b 1

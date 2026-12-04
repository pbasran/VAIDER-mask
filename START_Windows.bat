@echo off
rem First run creates a private Python environment in your home folder (%USERPROFILE%\.vaider\envs\VAIDER-mask) and installs pydicom, numpy,
rem and the image decoders ultrasound mode needs (Pillow, pylibjpeg). Older installs get the decoders added on the next start.
set ENV=%USERPROFILE%\.vaider\envs\VAIDER-mask
set PKGS="pydicom>=3" numpy pillow pylibjpeg pylibjpeg-libjpeg pylibjpeg-openjpeg
cd /d "%~dp0scripts"
if not exist "%ENV%\Scripts\python.exe" (
  echo First run: setting up environment, needs internet once...
  python -m venv "%ENV%" || (echo Could not create environment. Is Python 3 installed? & pause & exit /b 1)
  "%ENV%\Scripts\python.exe" -m pip install --quiet %PKGS% || (echo Install failed. & rmdir /s /q "%ENV%" & pause & exit /b 1)
)
"%ENV%\Scripts\python.exe" -c "import pydicom, numpy, PIL, pylibjpeg, libjpeg, openjpeg; assert int(pydicom.__version__.split('.')[0]) >= 3" 2>nul
if errorlevel 1 (
  echo Adding image decoders for ultrasound mode, needs internet once...
  "%ENV%\Scripts\python.exe" -m pip install --quiet --upgrade %PKGS% || echo Could not install the decoders. CT and X-ray mode still work; ultrasound mode needs them.
)
"%ENV%\Scripts\python.exe" server.py
pause

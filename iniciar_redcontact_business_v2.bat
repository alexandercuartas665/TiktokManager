@echo off
setlocal

cd /d "%~dp0"

set "HOST=127.0.0.1"
set "PORT=8010"
set "URL=http://%HOST%:%PORT%/"

if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
    )
)

set "PYTHON_EXE=python"
if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else if exist "venv\Scripts\python.exe" (
    set "PYTHON_EXE=venv\Scripts\python.exe"
)

%PYTHON_EXE% -c "import uvicorn" >nul 2>nul
if errorlevel 1 (
    echo No se encontro uvicorn en el entorno actual.
    echo Instala dependencias con:
    echo   %PYTHON_EXE% -m pip install -r requirements.txt
    pause
    exit /b 1
)

echo Inicializando base de datos...
%PYTHON_EXE% scripts\init_db.py
if errorlevel 1 (
    echo Fallo inicializando la base de datos.
    pause
    exit /b 1
)

echo Iniciando RedContact Business V2 API en %URL%
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":%PORT%" ^| findstr "LISTENING"') do (
    taskkill /PID %%P /F >nul 2>nul
)
start "RedContact Business V2 API" cmd /k "%PYTHON_EXE% -m uvicorn app.main:app --host %HOST% --port %PORT% --reload"

timeout /t 2 >nul
start "" "%URL%"

echo Listo. Si el navegador abre antes de que cargue la API, recarga la pagina.
endlocal

@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "SCRIPTTF_PORT=7860"
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; try { $rows = @(Get-NetTCPConnection -State Listen | Where-Object LocalPort -eq $env:SCRIPTTF_PORT); if ($rows.Count) { Write-Host ('[ERROR] TCP port ' + $env:SCRIPTTF_PORT + ' is already in use.'); $rows | Select-Object LocalAddress, LocalPort, OwningProcess | Format-Table -AutoSize; exit 10 }; $probe=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Parse('0.0.0.0'),[int]$env:SCRIPTTF_PORT); try { $probe.ExclusiveAddressUse=$true; $probe.Start() } finally { $probe.Stop() } } catch { Write-Host ('[ERROR] Cannot confirm TCP port ' + $env:SCRIPTTF_PORT + ' is available: ' + $_.Exception.Message); exit 11 }; Write-Host ('[OK] TCP port ' + $env:SCRIPTTF_PORT + ' is available.'); exit 0"
if errorlevel 1 (
    echo If an earlier Script TF is still running, use Ctrl+C in its terminal.
    echo Closing only the browser tab does not stop the server.
    echo Do not stop an unrelated process. Resolve the conflict and retry.
    if /I not "%~1"=="--check-port" pause
    exit /b 1
)
if /I "%~1"=="--check-port" exit /b 0

pushd "%~dp0" || goto :fail
if not exist "cli.py" goto :fail_pop
if not exist "requirements.txt" goto :fail_pop
set "UV_EXE=uv.exe"
where.exe uv.exe >nul 2>&1
if not errorlevel 1 goto :uv_ready
if not exist "%USERPROFILE%\.local\bin\uv.exe" goto :fail_pop
set "UV_EXE=%USERPROFILE%\.local\bin\uv.exe"

:uv_ready
set "OLLAMA_BASE_URL=http://127.0.0.1:11434"
set "OLLAMA_MODEL=gemma4:e4b"
if /I "%~1"=="--check" goto :check
echo Open http://127.0.0.1:7860 once Script TF has started.
echo If Ollama is OFF, start the Ollama app. Model: %OLLAMA_MODEL%
"%UV_EXE%" run --no-project --python 3.11 --with-requirements requirements.txt -- python cli.py ui
set "RC=%ERRORLEVEL%"
popd
if not "%RC%"=="0" pause
exit /b %RC%

:check
echo Project: "%CD%"
echo Model: %OLLAMA_MODEL%
"%UV_EXE%" --version
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%

:fail_pop
popd
:fail
echo Missing uv or project files. Keep this file next to cli.py.
pause
exit /b 1

@echo off
setlocal
cd /d "%~dp0"

if not exist "node_modules" (
  echo [Live2D] Installing npm packages...
  call npm install
)

set "NEED_BUILD=1"
set "FORCE_REBUILD="
for %%A in (%*) do if "%%~A"=="--rebuild" set "FORCE_REBUILD=1"
if defined FORCE_REBUILD goto live2d_need_build
if not exist "dist\index.html" goto live2d_need_build
powershell -NoProfile -Command "try { $dist='dist\index.html'; if (-not (Test-Path $dist)) { exit 1 }; $dt=(Get-Item $dist).LastWriteTime; foreach ($p in @('index.html','package.json')) { if (-not (Test-Path $p)) { exit 1 }; if ((Get-Item $p).LastWriteTime -gt $dt) { exit 1 } }; foreach ($d in @('src','public')) { if (Test-Path $d) { if ((Get-Item $d).LastWriteTime -gt $dt) { exit 1 }; if (Get-ChildItem $d -Recurse -File -ErrorAction Stop | Where-Object { $_.LastWriteTime -gt $dt }) { exit 1 }; if (Get-ChildItem $d -Recurse -Directory -ErrorAction Stop | Where-Object { $_.LastWriteTime -gt $dt }) { exit 1 } } }; exit 0 } catch { exit 1 }"
if errorlevel 1 goto live2d_need_build
set "NEED_BUILD=0"
goto live2d_build_done
:live2d_need_build
echo [Live2D] Building production dist...
call npm run build
if errorlevel 1 exit /b 1
:live2d_build_done
if "%NEED_BUILD%"=="0" echo [Live2D] dist is up to date. Skipping build. Use --rebuild to force a rebuild.

powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8765/api/health' -TimeoutSec 1; exit 0 } catch { exit 1 }"
if errorlevel 1 (
  echo [Live2D] Starting Muse Bridge...
  start "MuseBridge" /min cmd /c "cd /d ""%~dp0bridge"" && uv run python main.py"
)

echo [Live2D] Waiting for bridge on 127.0.0.1:8765...
powershell -NoProfile -Command "for ($i=0; $i -lt 40; $i++) { try { $null = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8765/api/health' -TimeoutSec 1; exit 0 } catch { Start-Sleep -Milliseconds 500 } }; exit 1"

set "APP_URL=http://127.0.0.1:8765/?compact=1"
set "EDGE1=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
set "EDGE2=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
set "CHROME1=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
set "CHROME2=%LocalAppData%\Google\Chrome\Application\chrome.exe"

if exist "%EDGE1%" (
  start "" "%EDGE1%" --app="%APP_URL%" --window-size=380,620 --window-position=20,380
) else if exist "%EDGE2%" (
  start "" "%EDGE2%" --app="%APP_URL%" --window-size=380,620 --window-position=20,380
) else if exist "%CHROME1%" (
  start "" "%CHROME1%" --app="%APP_URL%" --window-size=380,620 --window-position=20,380
) else if exist "%CHROME2%" (
  start "" "%CHROME2%" --app="%APP_URL%" --window-size=380,620 --window-position=20,380
) else (
  start "" "%APP_URL%"
)
exit /b 0
endlocal

@echo off
setlocal
cd /d "%~dp0"

if not exist "node_modules" (
  echo [Live2D] Installing npm packages...
  call npm install
)

if not exist "dist\index.html" (
  echo [Live2D] Building production dist...
  call npm run build
)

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
endlocal
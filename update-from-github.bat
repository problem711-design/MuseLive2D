@echo off
rem Download latest ZIP from GitHub and overwrite this folder.
rem Kept as-is: bridge\config.json, bridge\secrets.json, node_modules, dist.
rem This batch file itself is not overwritten while running.
setlocal
cd /d "%~dp0"
set "NOPAUSE="
if /I "%~1"=="/nopause" set "NOPAUSE=1"


set "ZIP_URL=https://github.com/problem711-design/MuseLive2D/archive/refs/heads/main.zip"
set "TMP_DIR=%TEMP%\muselive2d-update"
set "ZIP_FILE=%TMP_DIR%\main.zip"

echo [Update] Downloading latest from GitHub...
if exist "%TMP_DIR%" echo [Update] Decoding avatar images (.png.b64 -^> .png)...
powershell -NoProfile -Command "Get-ChildItem -Path 'public\avatars' -Recurse -Filter '*.png.b64' -ErrorAction SilentlyContinue | ForEach-Object { $out = $_.FullName -replace '\.b64$',''; [IO.File]::WriteAllBytes($out, [Convert]::FromBase64String((Get-Content $_.FullName -Raw))) }"
if errorlevel 1 (
  echo [Update] Avatar image decode failed.
  pause
  exit /b 1
)

rmdir /s /q "%TMP_DIR%"
mkdir "%TMP_DIR%"
powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri $env:ZIP_URL -OutFile $env:ZIP_FILE"
if errorlevel 1 (
  echo [Update] Download failed. Check your internet connection.
  pause
  exit /b 1
)

echo [Update] Extracting...
powershell -NoProfile -Command "Expand-Archive -Path $env:ZIP_FILE -DestinationPath $env:TMP_DIR -Force"
if errorlevel 1 (
  echo [Update] Extract failed.
  pause
  exit /b 1
)

set "SRC_DIR=%TMP_DIR%\MuseLive2D-main"
if not exist "%SRC_DIR%\bridge\main.py" (
  echo [Update] Unexpected ZIP layout. Aborting.
  pause
  exit /b 1
)

echo [Update] Copying files (config/secrets are kept)...
robocopy "%SRC_DIR%" "%~dp0." /E /R:2 /W:1 /XF "%SRC_DIR%\bridge\config.json" "%SRC_DIR%\bridge\secrets.json" "%~nx0" "update-and-build.bat" /XD node_modules dist /NFL /NDL /NJH /NJS /NP /LOG:"%TMP_DIR%\robocopy.log" >nul
if %errorlevel% GEQ 8 (
  echo [Update] Copy failed. Is the bridge still running and locking files?
  type "%TMP_DIR%\robocopy.log"
  pause
  exit /b 1
)

echo [Update] Decoding avatar images (.png.b64 -^> .png)...
powershell -NoProfile -Command "Get-ChildItem -Path 'public\avatars' -Recurse -Filter '*.png.b64' -ErrorAction SilentlyContinue | ForEach-Object { $out = $_.FullName -replace '\.b64$',''; [IO.File]::WriteAllBytes($out, [Convert]::FromBase64String((Get-Content $_.FullName -Raw))) }"
if errorlevel 1 (
  echo [Update] Avatar image decode failed.
  pause
  exit /b 1
)

rmdir /s /q "%TMP_DIR%"
echo [Update] Done. Rebuild the viewer (npm run build) if src changed, then restart the bridge with start-live2d.bat.
if not defined NOPAUSE pause
endlocal

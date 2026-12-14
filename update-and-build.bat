@echo off
rem Update from GitHub, then rebuild the viewer (dist).
rem Run this instead of update-from-github.bat when you want
rem the bridge update and the viewer rebuild in one go.
rem Stop the bridge before running.
rem ASCII only, CRLF line endings: cmd.exe misparses LF-only batch files.
setlocal
cd /d "%~dp0"

echo [Update+Build] Step 1/3: Updating from GitHub...
call "%~dp0update-from-github.bat" /nopause
if errorlevel 1 (
  echo [Update+Build] Update failed. Aborting before build.
  pause
  exit /b 1
)

echo [Update+Build] Step 2/3: Installing dependencies if needed...
if not exist "%~dp0node_modules" (
  call npm install
  if errorlevel 1 (
    echo [Update+Build] npm install failed.
    pause
    exit /b 1
  )
) else (
  echo [Update+Build] node_modules exists, skipping npm install.
)

echo [Update+Build] Step 3/3: Building viewer (npm run build)...
call npm run build
if errorlevel 1 (
  echo [Update+Build] Build failed. Check the errors above.
  pause
  exit /b 1
)

echo [Update+Build] Done. Start the bridge with start-live2d.bat.
pause
endlocal
exit /b 0

@echo off
rem Uncensored Muse Glimmer 1.5 (IQ3_XXS) on the llama.cpp bundled with LM Studio, port 8080
rem Used by SituationEditor (settings.json llm.baseUrl). Stop: Ctrl+C or close this window. Keep this file ASCII only.
setlocal
title Muse Glimmer (llama.cpp :8080)

rem If an LM Studio update renames this folder, change LLAMA
set "BACKENDS=%USERPROFILE%\.lmstudio\extensions\backends"
set "LLAMA=%BACKENDS%\llama.cpp-win-x86_64-nvidia-cuda12-avx2-2.89.0"
set "VENDOR=%BACKENDS%\vendor\win-llama-cuda12-vendor-v2"
set "MODELS=D:\100_AI\Strata-data\models\glimmer"
set "MODEL=%MODELS%\Muse-Glimmer-1.5-30B-GSQ-RCO-CHiPS-Abliterated-IQ3_XXS.gguf"
set "MMPROJ=%MODELS%\mmproj-Muse-Glimmer-1.5-30B-Q8_0.gguf"

for %%F in ("%LLAMA%\llama-server.exe" "%MODEL%" "%MMPROJ%") do if not exist "%%~F" (
    echo Not found: %%~F
    pause
    exit /b 1
)
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue) { exit 1 }"
if errorlevel 1 (
    echo Port 8080 is already in use. If Strata is running, stop it with: strata launch --stop
    pause
    exit /b 1
)

set "PATH=%LLAMA%;%VENDOR%;%PATH%"
"%LLAMA%\llama-server.exe" -m "%MODEL%" --mmproj "%MMPROJ%" --alias muse-glimmer-chips-iq3_xxs -c 32768 -np 1 -ngl 99 -fa on --image-max-tokens 1024 --jinja --host 127.0.0.1 --port 8080
pause

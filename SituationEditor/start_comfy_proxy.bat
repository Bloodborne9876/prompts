@echo off
rem ComfyUI (:8188) の前段で Comfy API v2 を :8189 に提供する comfy-api-proxy を起動する
rem 前提: pip install comfy-api-proxy / ComfyUI 起動済み (settings.json の backend=comfyui のとき必要)
cd /d "%~dp0"
title comfy-api-proxy
set PYTHONUTF8=1
for /f "usebackq delims=" %%i in (`python -c "import sysconfig;print(sysconfig.get_path('scripts'))"`) do set "PATH=%%i;%PATH%"
comfy-api-proxy run --comfyui http://127.0.0.1:8188 --port 8189
pause
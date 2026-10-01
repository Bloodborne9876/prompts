@echo off
chcp 65001 > nul
rem 動画ファイル(複数可)やフォルダをこのbatにドラッグ&ドロップすると うごイラ用ZIP を作る
python "%~dp0mp4_to_ugoira.py" %*
pause

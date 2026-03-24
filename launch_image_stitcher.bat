@echo off
setlocal
python "%~dp0stitch_images.py" --gui %*
if errorlevel 1 pause

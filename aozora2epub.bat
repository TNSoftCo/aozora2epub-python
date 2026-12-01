@echo off
rem aozora2epub launcher (no installation required).
rem   - Double-click            : interactive mode
rem   - Drag and drop a .txt    : build an anthology from the recipe file
rem   - From a command prompt   : aozora2epub.bat 000879/card127.html
chcp 65001 > nul
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
set PYTHONUTF8=1
set AOZORA2EPUB_PAUSE=
rem Keep the window open when started from Explorer (double-click / drag and drop).
echo %cmdcmdline% | find /i "%~nx0" > nul && set AOZORA2EPUB_PAUSE=1
python -m aozora2epub %*

@echo off
setlocal
pushd "%~dp0" || exit /b 1
python -X utf8 -m runtime --chat
set "chat_exit_code=%errorlevel%"
if not "%chat_exit_code%"=="0" pause
popd
exit /b %chat_exit_code%

@echo off
rem Copy this file to the Windows desktop. Signs in to Claude again (even if it still works, to renew it early), then checks it.
title Claude Login
wsl.exe -d Ubuntu-24.04 --cd /home/jscherb1/projects/scherbring-family-assistant -- .venv/bin/python scripts/connection_refresh.py claude
echo.
echo Done. Check the result above, then close this window.
pause

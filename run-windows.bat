@echo off
rem Double-click to start the NorwinDoss desktop companion (no console window).
cd /d "%~dp0"
start "" pythonw -m norwindoss --gui %*

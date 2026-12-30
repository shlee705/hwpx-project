@echo off
cd /d "%~dp0"
py -c "import lxml" 2>nul || py -m pip install lxml
start "" http://127.0.0.1:8000
py server.py --port 8000

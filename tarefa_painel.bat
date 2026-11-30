@echo off
rem Mantém o painel no ar (waitress em 127.0.0.1:5000). Iniciado com o Windows (Apêndice G).
cd /d "%~dp0"
if not exist logs mkdir logs
py servidor.py >> logs\painel.log 2>&1

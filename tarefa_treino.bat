@echo off
rem Retreino mensal do modelo e reinício do painel para carregar o modelo novo (Apêndice G).
cd /d "%~dp0"
if not exist logs mkdir logs
py treinar_modelo.py >> logs\treino.log 2>&1
schtasks /end /tn "VivaOSUS-painel" >nul 2>&1
schtasks /run /tn "VivaOSUS-painel" >nul 2>&1

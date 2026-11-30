@echo off
rem Extração diária do e-SUS APS (somente leitura). Agendada pelo Agendador de Tarefas (Apêndice G).
cd /d "%~dp0"
if not exist logs mkdir logs
py 02_extracao.py >> logs\extracao.log 2>&1

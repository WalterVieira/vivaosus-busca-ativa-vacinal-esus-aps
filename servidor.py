"""
Servidor de produção do painel (waitress), para deixar o painel no ar no servidor do município.

Uso:  py servidor.py
  - escuta em 127.0.0.1:5000 (o HTTPS fica na frente: proxy reverso ou túnel, veja o Apêndice G);
  - para mudar: variáveis HOST e PORT;
  - para iniciar junto com o Windows: Agendador de Tarefas (Apêndice G).
Antes, rode a extração (02_extracao.py) e o treino do modelo (04_teste_pipeline.py ou modelo_ml.py).
"""
import os
import secrets
import sys
from pathlib import Path

from waitress import serve

PASTA = Path(__file__).resolve().parent
os.chdir(PASTA)
os.environ.setdefault('VIVA_DATASET_A', str(PASTA / 'dados_restritos' / 'Dataset A - Extração do e-SUS APS.xlsx'))
os.environ.setdefault('MODELO', str(PASTA / 'dados_restritos' / 'resultados' / 'modelo_campeao.joblib'))
os.environ.setdefault('VIVA_DATA_REF', 'hoje')
arq_chave = PASTA / 'chave_sessao.txt'            # chave fixa: as sessões sobrevivem a um reinício
if 'VIVA_SECRET_KEY' not in os.environ:
    if not arq_chave.exists():
        arq_chave.write_text(secrets.token_hex(32), encoding='utf-8')
    os.environ['VIVA_SECRET_KEY'] = arq_chave.read_text(encoding='utf-8').strip()
for rotulo, var in [('extração', 'VIVA_DATASET_A'), ('modelo', 'MODELO')]:
    if not Path(os.environ[var]).exists():
        sys.exit(f'Falta o arquivo da {rotulo}: {os.environ[var]}')

import app  # noqa: E402

host, porta = os.environ.get('HOST', '127.0.0.1'), int(os.environ.get('PORT', 5000))
print(f'Painel no ar em http://{host}:{porta} (Ctrl+C para parar)')
serve(app.app, host=host, port=porta, threads=8)

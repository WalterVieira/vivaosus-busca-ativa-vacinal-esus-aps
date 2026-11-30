"""
Treina o modelo de priorização (Regressão Logística) com a extração do próprio município e o salva
para o painel. Roda depois de 02_extracao.py; recomenda-se repetir todo mês (Apêndice G).

Uso:  py treinar_modelo.py
Lê:   dados_restritos/Dataset A - Extração do e-SUS APS.xlsx  e  dados/Dataset D - ...xlsx
Grava (só nesta máquina): dados_restritos/resultados/modelo_campeao.joblib e metricas.json
Na tela aparecem só métricas agregadas (nenhum dado de criança).
"""
import json
import os
import warnings
from pathlib import Path

PASTA = Path(__file__).resolve().parent
os.chdir(PASTA)
os.environ.setdefault('VIVA_DATASET_A', str(PASTA / 'dados_restritos' / 'Dataset A - Extração do e-SUS APS.xlsx'))
warnings.filterwarnings('ignore')

import joblib  # noqa: E402
import motor_equivalencias as me  # noqa: E402
import modelo_ml as ml  # noqa: E402

regras = me.carregar_regras(ml.ARQ_D)
doses, atd, vis = me.carregar_dataset_a(ml.ARQ_A)
criancas = me.carregar_criancas(ml.ARQ_A, doses)
sit = me.classificar(doses, regras, criancas=criancas)
base = ml.montar_base(sit, atd, vis, criancas.set_index('co_seq_cidadao')['equipe'])
dados, split, melhores, res = ml.treinar_e_avaliar(base)

saida = PASTA / 'dados_restritos' / 'resultados'
saida.mkdir(parents=True, exist_ok=True)
joblib.dump(melhores[ml.CAMPEAO], saida / 'modelo_campeao.joblib')
r = res[ml.CAMPEAO]
(saida / 'metricas.json').write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
print(f'Modelo salvo: {saida / "modelo_campeao.joblib"}')
print(f'{ml.CAMPEAO} – validação cruzada: ' + ', '.join(f'{k}={v[0]:.2f}' for k, v in r['validacao_cruzada'].items()))

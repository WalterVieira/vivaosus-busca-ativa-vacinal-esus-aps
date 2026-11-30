"""Gera as figuras do relatório final a partir de resultados/ (rodar após modelo_ml.py)."""
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import motor_equivalencias as me
from modelo_ml import ARQ_A, ARQ_D, DADOS

ARQ_C = DADOS / 'Dataset C - Lista do relatório nativo de busca ativa de vacinação (e-SUS APS).xlsx'
OUT = Path('figuras'); OUT.mkdir(exist_ok=True)
plt.rcParams.update({'font.family': 'Liberation Sans', 'font.size': 9, 'axes.edgecolor': '#8a8984',
                     'xtick.color': '#52514e', 'ytick.color': '#52514e', 'axes.spines.top': False,
                     'axes.spines.right': False, 'axes.grid': True, 'grid.color': '#e6e5e1',
                     'grid.linewidth': 0.6, 'axes.axisbelow': True, 'savefig.dpi': 300})
AZUL, LARANJA, AQUA, CINZA = '#2a78d6', '#eb6834', '#1baf7a', '#a8a7a2'
BOM, ALERTA, CRITICO = '#0ca30c', '#fab219', '#d03b3b'

regras = me.carregar_regras(ARQ_D)
doses, atd, vis = me.carregar_dataset_a(ARQ_A)
sit = pd.read_csv('resultados/situacao_vacinal.csv')
res = json.load(open('resultados/metricas.json'))
crian = sit.groupby('co_seq_cidadao').agg(idade=('idade_meses', 'first'))
crian = crian.join(me.totais_por_crianca(atd, vis, me.DATA_REFERENCIA)).fillna(0)   # totais até a data de referência
# atraso desconsiderando BCG e Hepatite B ao nascer (doses de maternidade, sujeitas a viés de registro)
atraso_sem_mat = sit[(sit.situacao_vacinal_real == 'Apta em atraso') &
                     ~sit.dose.str.startswith(('BCG', 'Hepatite B'))].co_seq_cidadao.unique()
crian['atraso_sem_mat'] = crian.index.isin(atraso_sem_mat)

# Figura 1 – distribuições
fig, axs = plt.subplots(1, 3, figsize=(6.3, 2.2))
for ax, col, tit, bins in ((axs[0], 'idade', 'Idade (meses)', range(0, 25, 2)),
                           (axs[1], 'total_atendimentos', 'Atendimentos individuais', range(0, 42, 3)),
                           (axs[2], 'total_visitas', 'Visitas de agentes', range(0, 22, 2))):
    ax.hist(crian[col], bins=list(bins), color=AZUL, edgecolor='white', linewidth=1.2)
    ax.set_title(tit, fontsize=9); ax.grid(axis='x', visible=False)
axs[0].set_ylabel('Nº de crianças')
fig.tight_layout(); fig.savefig(OUT / 'fig01_distribuicoes.png'); plt.close(fig)

# Figura 2 – situação vacinal por dose
ordem = [r['nome'] for r in regras][::-1]
t = sit.pivot_table(index='dose', columns='situacao_vacinal_real', aggfunc='size', fill_value=0).reindex(ordem)
fig, ax = plt.subplots(figsize=(6.3, 5.2))
y = np.arange(len(t)); a, b, c = t.get('Em dia', 0), t.get('Apta em dia', 0), t.get('Apta em atraso', 0)
ax.barh(y, a, color=BOM, edgecolor='white', label='Em dia')
ax.barh(y, b, left=a, color=ALERTA, edgecolor='white', label='Apta em dia')
ax.barh(y, c, left=a + b, color=CRITICO, edgecolor='white', label='Apta em atraso')
for k, (aa, bb, cc) in enumerate(zip(a, b, c)):
    if cc: ax.text(aa + bb + cc + 1.5, k, str(cc), va='center', fontsize=7.5, color='#52514e')
ax.set_yticks(y); ax.set_yticklabels([n.replace('Rotavirus', 'Rotavírus') for n in t.index], fontsize=8)
ax.set_xlabel('Nº de crianças elegíveis para a dose'); ax.grid(axis='y', visible=False); ax.set_xlim(0, 160)
ax.legend(loc='lower center', bbox_to_anchor=(0.45, 1.0), ncol=3, frameon=False, fontsize=8)
fig.tight_layout(); fig.savefig(OUT / 'fig02_situacao_por_dose.png'); plt.close(fig)

# Figura 3 – atendimentos e visitas x atraso (sem BCG e Hepatite B)
fig, axs = plt.subplots(1, 2, figsize=(6.3, 2.6))
for ax, col, tit in ((axs[0], 'total_atendimentos', 'Atendimentos individuais'), (axs[1], 'total_visitas', 'Visitas de agentes')):
    g0, g1 = crian.loc[~crian.atraso_sem_mat, col], crian.loc[crian.atraso_sem_mat, col]
    bp = ax.boxplot([g0, g1], widths=0.5, patch_artist=True, medianprops=dict(color='#0b0b0b', linewidth=1.5),
                    flierprops=dict(marker='o', markersize=4, markerfacecolor='white', markeredgecolor='#52514e'))
    for p, cor in zip(bp['boxes'], (AZUL, LARANJA)): p.set_facecolor(cor); p.set_edgecolor('white')
    ax.set_xticks([1, 2]); ax.set_xticklabels([f'Sem atraso\n(n={len(g0)})', f'Com atraso\n(n={len(g1)})'])
    ax.set_title(tit, fontsize=9); ax.grid(axis='x', visible=False)
axs[0].set_ylabel('Quantidade por criança')
fig.tight_layout(); fig.savefig(OUT / 'fig03_atendimentos_visitas_atraso.png'); plt.close(fig)

# Figura 4 – lista nativa x motor
c = me.comparar_lista_nativa(ARQ_C, sit, regras)
c = c[c.classificacao != 'fora da base atual']
nome = {r['padrao']: r['nome'] for r in regras}
nome.update({(107, 9): 'Pneumo20 DU', (56, 9): 'Tetraviral DU', (41, 38): 'Meningo C REF', (26, 1): 'Pneumo10 D1',
             (26, 38): 'Pneumo10 REF', (107, 2): 'Pneumo20 D2'})
c['dose'] = [nome.get((int(i), int(d)), f'{i}/{d}') for i, d in zip(c.id_imuno, c.id_dose)]
tt = c.pivot_table(index='dose', columns='classificacao', aggfunc='size', fill_value=0)
tt = tt.loc[tt.sum(axis=1).sort_values(ascending=False).index[:10]][::-1]
fig, ax = plt.subplots(figsize=(6.3, 3.4)); y = np.arange(len(tt))
fp, pc = tt.get('falso positivo', 0), tt.get('pendência confirmada', 0)
ne = tt.get('não elegível pelo motor', 0 * fp)
ax.barh(y, fp, color=LARANJA, edgecolor='white', label='Falso positivo')
ax.barh(y, pc, left=fp, color=AZUL, edgecolor='white', label='Pendência confirmada')
if (ne > 0).any():
    ax.barh(y, ne, left=fp + pc, color=CINZA, edgecolor='white', label='Não elegível pelo motor')
for k, v in enumerate(fp):
    if v >= 3: ax.text(v / 2, k, str(v), va='center', ha='center', fontsize=7.5, color='white', fontweight='bold')
ax.set_yticks(y); ax.set_yticklabels(tt.index, fontsize=8); ax.grid(axis='y', visible=False)
ax.set_xlabel('Itens da lista nativa (crianças presentes no Dataset A)'); ax.set_xlim(0, (fp + pc + ne).max() * 1.08)
ax.legend(loc='lower center', bbox_to_anchor=(0.45, 1.0), ncol=3, frameon=False, fontsize=7.5)
fig.tight_layout(); fig.savefig(OUT / 'fig04_lista_nativa.png'); plt.close(fig)

# Figura 5 – matriz de confusão (modelo campeão, teste)
cm = np.array(res[res['campeao']]['matriz_confusao_teste'])
fig, ax = plt.subplots(figsize=(3.4, 2.9))
ax.imshow(cm, cmap='Blues', vmin=0, vmax=cm.max() * 1.3); ax.grid(False)
for i in range(2):
    for j in range(2):
        ax.text(j, i, str(cm[i, j]), ha='center', va='center', fontsize=12,
                color='white' if cm[i, j] > cm.max() * 0.6 else '#0b0b0b', fontweight='bold')
ax.set_xticks([0, 1]); ax.set_xticklabels(['Em dia', 'Em atraso']); ax.set_yticks([0, 1]); ax.set_yticklabels(['Em dia', 'Em atraso'])
ax.set_xlabel('Previsto pelo modelo'); ax.set_ylabel('Situação real')
for s in ax.spines.values(): s.set_visible(False)
fig.tight_layout(); fig.savefig(OUT / 'fig05_matriz_confusao.png'); plt.close(fig)

# Figura 6 – curvas ROC (teste)
fig, ax = plt.subplots(figsize=(4.2, 3.4))
for (n, (fpr, tpr)), cor in zip(res['roc_teste'].items(), (CINZA, LARANJA, AZUL)):
    ax.plot(fpr, tpr, color=cor, linewidth=2, label=f"{n} (AUC = {res[n]['teste']['auc']:.2f})")
ax.plot([0, 1], [0, 1], color='#c9c8c3', linewidth=1, linestyle='--')
ax.set_xlabel('Taxa de falsos positivos'); ax.set_ylabel('Taxa de verdadeiros positivos (recall)')
ax.legend(loc='lower right', frameon=False, fontsize=7.5)
fig.tight_layout(); fig.savefig(OUT / 'fig06_roc.png'); plt.close(fig)

# Figura 7 – importância por permutação (modelo campeão, teste)
imp = pd.DataFrame(res['importancia_permutacao'], index=['media', 'dp']).T.sort_values('media')
fig, ax = plt.subplots(figsize=(6.3, 3.0))
ax.barh(imp.index, imp.media, xerr=imp.dp, color=[AZUL if v >= 0 else CINZA for v in imp.media],
        edgecolor='white', error_kw=dict(ecolor='#52514e', lw=0.8, capsize=2))
ax.axvline(0, color='#8a8984', linewidth=0.8); ax.grid(axis='y', visible=False)
ax.set_xlabel('Queda média do F1 ao embaralhar a variável')
fig.tight_layout(); fig.savefig(OUT / 'fig07_importancia.png'); plt.close(fig)
print('figuras geradas em', OUT)

"""
Modelo de Machine Learning – Projeto Viva o SUS (Livramento/PB)

Problema: classificação binária, por dose do esquema, da propensão de a dose ficar
em atraso (alvo = 1 se situacao_vacinal_real == 'Apta em atraso'; 0 se 'Em dia').
Doses 'Apta em dia' ficam fora do treino (desfecho ainda indefinido) e são
pontuadas pelo modelo na implantação, para priorizar a busca ativa.

Execução:  python modelo_ml.py   (gera resultados/ e modelo_campeao.joblib)
Modelo campeão: Regressão Logística (maior recall e menor sobreajuste; Seção 5.2).
Reprodutibilidade: random_state = 42 na divisão, no ajuste e nos modelos; 7 na validação
cruzada final; 0 na importância por permutação.
"""
import bisect
import json
import os
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score, precision_score,
                             recall_score, roc_auc_score, roc_curve)
from sklearn.model_selection import GridSearchCV, StratifiedGroupKFold, cross_validate
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier

import motor_equivalencias as me

warnings.filterwarnings('ignore')
SEMENTE = 42
DADOS = Path('dados')
# Dataset A: versão manual (Livramento/PB) por padrão; para usar a saída do pipeline automático,
# defina VIVA_DATASET_A com o caminho do arquivo gerado por 02_extracao.py.
ARQ_A = Path(os.environ.get('VIVA_DATASET_A', DADOS / 'Dataset A - Extração do e-SUS APS (Livramento-PB).xlsx'))
CAMPEAO = 'Regressão Logística'
ARQ_D = DADOS / 'Dataset D - Matriz de regras de equivalência simplificada do projeto.xlsx'

NUMERICAS = ['idade_meses', 'idade_indicada', 'meses_desde_indicada', 'qtd_atendimentos',
             'qtd_visitas_agentes', 'atendimentos_mes', 'visitas_mes', 'atrasos_previos']
CATEGORICAS = ['vacina', 'ordem_dose', 'equipe']


def _contar_antes(eventos: pd.DataFrame, col_data: str, chaves, limites) -> list[int]:
    """Para cada (criança, data limite), conta os eventos da criança com data ANTERIOR ao limite."""
    datas = {c: sorted(g[col_data]) for c, g in eventos.groupby('co_seq_cidadao')}
    return [bisect.bisect_left(datas.get(c, []), lim) for c, lim in zip(chaves, limites)]


def montar_base(situacao, atd, vis, equipe):
    """
    Constrói a base de modelagem a partir da saída do motor de equivalências.
    Variáveis criadas (feature engineering):
      vacina, ordem_dose        separação do nome da dose (ex.: 'Pentavalente' e 'D2')
      meses_desde_indicada      idade atual – idade indicada da dose
      qtd_atendimentos,         com a data de cada registro (extração automática): atendimentos
      qtd_visitas_agentes       e visitas ANTERIORES à data em que a dose ficou devida
                                (nascimento + idade indicada), sem vazamento temporal;
                                com totais (extração manual): total até a data da extração
      atendimentos_mes,         quantidade / meses de vida até a data considerada (mínimo 1):
      visitas_mes               idade indicada da dose (datada) ou idade atual (totais)
      atrasos_previos           nº de doses do esquema com idade indicada menor que a
                                desta dose e classificadas como 'Apta em atraso'
    """
    s = situacao.copy()
    datado = 'dt_atendimento' in atd.columns
    if datado:
        devida = [me.somar_meses(n, int(i)) for n, i in zip(s['dt_nascimento'], s['idade_indicada'])]
        s['qtd_atendimentos'] = _contar_antes(atd, 'dt_atendimento', s['co_seq_cidadao'], devida)
        s['qtd_visitas_agentes'] = _contar_antes(vis, 'dt_visita', s['co_seq_cidadao'], devida)
        meses = s['idade_indicada'].clip(lower=1)
    else:
        s = s.merge(atd.rename(columns={'total_atendimentos': 'qtd_atendimentos'}), on='co_seq_cidadao', how='left')
        s = s.merge(vis.rename(columns={'total_visitas': 'qtd_visitas_agentes'}), on='co_seq_cidadao', how='left')
        meses = s['idade_meses'].clip(lower=1)
    s[['qtd_atendimentos', 'qtd_visitas_agentes']] = s[['qtd_atendimentos', 'qtd_visitas_agentes']].fillna(0)
    s['equipe'] = s['co_seq_cidadao'].map(equipe)
    s['vacina'] = s['dose'].str.rsplit(' ', n=1).str[0]
    s['ordem_dose'] = s['dose'].str.rsplit(' ', n=1).str[1]
    s['meses_desde_indicada'] = s['idade_meses'] - s['idade_indicada']
    s['atendimentos_mes'] = s['qtd_atendimentos'] / meses
    s['visitas_mes'] = s['qtd_visitas_agentes'] / meses
    atraso = s['situacao_vacinal_real'].eq('Apta em atraso')
    s['atrasos_previos'] = [
        int(((s['co_seq_cidadao'] == c) & (s['idade_indicada'] < ii) & atraso).sum())
        for c, ii in zip(s['co_seq_cidadao'], s['idade_indicada'])]
    return s


def preprocessador():
    return ColumnTransformer([('num', StandardScaler(), NUMERICAS),
                              ('cat', OneHotEncoder(handle_unknown='ignore'), CATEGORICAS)])


MODELOS = {
    'Árvore de Decisão (baseline)': (
        DecisionTreeClassifier(random_state=SEMENTE, class_weight='balanced'),
        {'clf__max_depth': [2, 3, 4, 5, None], 'clf__min_samples_leaf': [1, 5, 10, 20]}),
    'Regressão Logística': (
        LogisticRegression(max_iter=2000, class_weight='balanced'),
        {'clf__C': [0.01, 0.1, 1, 10]}),
    'Random Forest': (
        RandomForestClassifier(random_state=SEMENTE, class_weight='balanced', n_jobs=-1),
        {'clf__n_estimators': [200, 500], 'clf__max_depth': [3, 5, 8, None],
         'clf__min_samples_leaf': [1, 5, 10]}),
}


def metricas(modelo, X, y):
    p = modelo.predict(X)
    pr = modelo.predict_proba(X)[:, 1]
    return dict(acuracia=accuracy_score(y, p), precisao=precision_score(y, p, zero_division=0),
                recall=recall_score(y, p), f1=f1_score(y, p), auc=roc_auc_score(y, pr))


def treinar_e_avaliar(base):
    dados = base[base['situacao_vacinal_real'].isin(['Em dia', 'Apta em atraso'])].reset_index(drop=True)
    X = dados[NUMERICAS + CATEGORICAS]
    y = dados['situacao_vacinal_real'].eq('Apta em atraso').astype(int)
    grupos = dados['co_seq_cidadao']

    # Divisão treino/teste por criança (~67%/33%), preservando a proporção de atrasos
    divisor = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=SEMENTE)
    idx_tr, idx_te = next(divisor.split(X, y, grupos))
    Xtr, Xte, ytr, yte = X.iloc[idx_tr], X.iloc[idx_te], y.iloc[idx_tr], y.iloc[idx_te]

    cv_ajuste = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=SEMENTE)
    cv_total = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=7)
    resultados, melhores = {}, {}
    resultados['base'] = dict(registros=len(dados), positivos=int(y.sum()), criancas=int(grupos.nunique()),
                              treino=len(idx_tr), teste=len(idx_te), pos_treino=int(ytr.sum()),
                              pos_teste=int(yte.sum()), criancas_treino=int(grupos.iloc[idx_tr].nunique()),
                              criancas_teste=int(grupos.iloc[idx_te].nunique()))
    for nome, (clf, grade) in MODELOS.items():
        pipe = Pipeline([('pre', preprocessador()), ('clf', clf)])
        busca = GridSearchCV(pipe, grade, scoring='f1', cv=cv_ajuste, n_jobs=-1)
        busca.fit(Xtr, ytr, groups=grupos.iloc[idx_tr])
        m = busca.best_estimator_
        melhores[nome] = m
        cvr = cross_validate(m, X, y, groups=grupos, cv=cv_total,
                             scoring=['accuracy', 'precision', 'recall', 'f1', 'roc_auc'])
        resultados[nome] = dict(
            melhores_parametros={k.replace('clf__', ''): v for k, v in busca.best_params_.items()},
            f1_validacao_ajuste=busca.best_score_,
            treino=metricas(m, Xtr, ytr), teste=metricas(m, Xte, yte),
            matriz_confusao_teste=confusion_matrix(yte, m.predict(Xte)).tolist(),
            validacao_cruzada={k[5:]: [float(np.mean(v)), float(np.std(v))]
                               for k, v in cvr.items() if k.startswith('test_')})
    return dados, (Xtr, Xte, ytr, yte, idx_tr, idx_te), melhores, resultados


if __name__ == '__main__':
    regras = me.carregar_regras(ARQ_D)
    doses, atd, vis = me.carregar_dataset_a(ARQ_A)
    criancas = me.carregar_criancas(ARQ_A, doses)
    situacao = me.classificar(doses, regras, criancas=criancas)
    base = montar_base(situacao, atd, vis, criancas.set_index('co_seq_cidadao')['equipe'])
    dados, split, melhores, res = treinar_e_avaliar(base)
    Xtr, Xte, ytr, yte, idx_tr, idx_te = split

    campeao = melhores[CAMPEAO]
    res['campeao'] = CAMPEAO
    imp = permutation_importance(campeao, Xte, yte, scoring='f1', n_repeats=20, random_state=0)
    res['importancia_permutacao'] = {c: [float(m), float(s)] for c, m, s in
                                     zip(Xte.columns, imp.importances_mean, imp.importances_std)}
    # coeficientes da Regressão Logística (variáveis padronizadas / one-hot)
    nomes = campeao.named_steps['pre'].get_feature_names_out()
    res['coeficientes'] = dict(sorted(zip(nomes, map(float, campeao.named_steps['clf'].coef_[0])),
                                      key=lambda x: -abs(x[1])))
    res['roc_teste'] = {n: [list(map(float, a)) for a in roc_curve(yte, m.predict_proba(Xte)[:, 1])[:2]]
                        for n, m in melhores.items()}

    # Análise de erros do modelo campeão no teste
    teste = dados.iloc[idx_te].copy()
    teste['previsto'] = campeao.predict(Xte)
    teste['real'] = yte.values
    teste['erro'] = np.select([(teste.previsto == 1) & (teste.real == 0), (teste.previsto == 0) & (teste.real == 1)],
                              ['falso positivo', 'falso negativo'], 'acerto')
    res['erros_por_vacina'] = {f'{e} | {v}': int(n) for (e, v), n in
                              teste[teste.erro != 'acerto'].groupby(['erro', 'vacina']).size().items()}

    Path('resultados').mkdir(exist_ok=True)
    situacao.to_csv('resultados/situacao_vacinal.csv', index=False)
    teste.to_csv('resultados/teste_campeao.csv', index=False)
    json.dump(res, open('resultados/metricas.json', 'w'), ensure_ascii=False, indent=1,
              default=lambda o: str(o))
    joblib.dump(campeao, 'modelo_campeao.joblib')
    print(json.dumps({k: v for k, v in res.items() if k not in ('roc_teste',)}, ensure_ascii=False,
                     indent=1, default=str))

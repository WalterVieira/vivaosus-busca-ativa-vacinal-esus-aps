"""
Motor de equivalências vacinais – Projeto Viva o SUS (Livramento/PB)

Classifica, para cada criança de 0 e 1 ano e cada dose do esquema (Dataset D),
a situação vacinal real após aplicar as regras de equivalência do PNI, e valida
se as doses registradas contam para a cobertura do PNI e para o indicador C2.

Entradas (arquivos .xlsx anonimizados, na pasta indicada em PASTA_DADOS):
  - Dataset A: abas "doses_aplicadas", "atendimentos" e "visitas" e, na versão gerada pelo
    pipeline automático (extracao), também "criancas" (todas as crianças vinculadas a uma
    equipe, inclusive as sem nenhuma dose). Atendimentos e visitas podem vir como total por
    criança (versão manual) ou com a data de cada registro (versão automática).
  - Dataset D: matriz de regras de equivalência simplificada do projeto
Data de referência (extração das bases): 24/10/2026.
"""
import calendar
import datetime as dt
import re
from pathlib import Path

import pandas as pd

PASTA_DADOS = Path('dados')
DATA_REFERENCIA = dt.date(2026, 10, 24)


# --------------------------------------------------------------------------
# 1. Funções de data
# --------------------------------------------------------------------------
def meses_completos(inicio: dt.date, fim: dt.date) -> int:
    """Idade em meses completos entre duas datas (ex.: 01/01 a 31/03 = 2 meses)."""
    m = (fim.year - inicio.year) * 12 + (fim.month - inicio.month)
    if fim.day < inicio.day:
        m -= 1
    return m


def somar_meses(data: dt.date, meses: int) -> dt.date:
    """Soma meses a uma data, ajustando o dia ao último dia do mês quando necessário."""
    ano = data.year + (data.month - 1 + meses) // 12
    mes = (data.month - 1 + meses) % 12 + 1
    dia = min(data.day, calendar.monthrange(ano, mes)[1])
    return dt.date(ano, mes, dia)


def para_data(valor) -> dt.date:
    """Converte datas do Excel (datetime) ou texto dd/mm/aaaa em datetime.date."""
    if isinstance(valor, (dt.datetime, pd.Timestamp)):
        return valor.date()
    if isinstance(valor, dt.date):
        return valor
    return dt.datetime.strptime(str(valor).strip(), '%d/%m/%Y').date()


# --------------------------------------------------------------------------
# 2. Leitura da matriz de regras (Dataset D)
# --------------------------------------------------------------------------
def carregar_regras(arquivo_d) -> list[dict]:
    """
    Lê o Dataset D e devolve uma lista de regras, uma por dose do esquema.
    Cada regra contém:
      nome          ex.: 'Pentavalente D2'
      padrao        par (código da vacina, código da dose) da dose padrão
      codigos       conjunto de pares (código da vacina, código da dose) que
                    atendem a dose: a dose padrão e todas as equivalentes
      idade_ind     idade indicada para a dose, em meses (coluna 'Período indicado para registro')
      validade      ('dias', 0, 30) ou ('meses', mín, máx): janela de idade na aplicação
                    em que a dose conta para a cobertura do PNI e para o C2
      ref           nome da dose de referência para o intervalo de 30 dias (ou None)
    """
    d = pd.read_excel(arquivo_d, sheet_name=0)
    d = d.dropna(subset=['Código Vacina Padrão'])
    regras = []
    for _, r in d.iterrows():
        nome = f"{r['Vacina Padrão']} {r['Dose Padrão']}"
        padrao = (int(r['Código Vacina Padrão']), int(r['Código dose padrão']))
        codigos = {padrao}
        k = 1
        while f'Código Vacina Equivalente {k}' in d.columns:
            cv, cd = r[f'Código Vacina Equivalente {k}'], r[f'Código doses equivalentes {k}']
            if pd.notna(cv) and pd.notna(cd):
                codigos.add((int(cv), int(cd)))
            k += 1
        periodo = str(r['Período indicado para registro']).strip().lower()
        idade_ind = 0 if periodo.startswith('ao nascer') else int(re.match(r'(\d+)', periodo).group(1))
        val = str(r['Validade da dose para cobertura e indicadores da APS (data de aplicação)']).lower()
        if '30 dias' in val:
            validade = ('dias', 0, 30)
        elif val.startswith('até 11'):
            validade = ('meses', 0, 11)
        else:                                   # 'Entre 12 e 23 meses de idade'
            validade = ('meses', 12, 23)
        m = re.search(r'com (?:a )?(.+?) ou equivalente', str(r['Validação de 30 dias entre doses']))
        regras.append(dict(nome=nome, padrao=padrao, codigos=codigos, idade_ind=idade_ind,
                           validade=validade, ref=m.group(1).strip() if m else None))
    por_nome = {r['nome'].replace(' ', ''): r for r in regras}
    for r in regras:                            # liga cada regra à sua dose de referência
        r['regra_ref'] = por_nome[r['ref'].replace(' ', '')] if r['ref'] else None
    return regras


def regras_para_exibir(arquivo_d) -> list[dict]:
    """Versão das regras do Dataset D para explicar na tela (nomes, não códigos)."""
    d = pd.read_excel(arquivo_d, sheet_name=0).dropna(subset=['Código Vacina Padrão'])
    saida = []
    for _, r in d.iterrows():
        padrao = f"{r['Vacina Padrão']} {r['Dose Padrão']}"
        equiv, k = [], 1
        while f'Vacina Equivalente {k}' in d.columns:
            v, ds = r[f'Vacina Equivalente {k}'], r.get(f'Doses equivalentes {k}')
            if pd.notna(v):
                nome = f'{v} {ds}' if pd.notna(ds) else str(v)
                if nome.replace(' ', '') != padrao.replace(' ', '') and nome not in equiv:
                    equiv.append(nome)
            k += 1
        m = re.search(r'com (?:a )?(.+?) ou equivalente', str(r['Validação de 30 dias entre doses']))
        saida.append(dict(dose=padrao, idade=str(r['Período indicado para registro']).strip(),
                          equivalentes=equiv,
                          validade=str(r['Validade da dose para cobertura e indicadores da APS (data de aplicação)']).strip(),
                          intervalo=m.group(1).strip() if m else None))
    return saida


# --------------------------------------------------------------------------
# 3. Leitura do Dataset A
# --------------------------------------------------------------------------
def carregar_dataset_a(arquivo_a):
    """
    Devolve (doses, atendimentos, visitas) como DataFrames.
    Atendimentos e visitas saem com a data de cada registro (colunas dt_atendimento e dt_visita)
    quando o arquivo as traz; senão, com o total por criança (total_atendimentos, total_visitas).
    """
    xls = pd.ExcelFile(arquivo_a)
    doses = pd.read_excel(xls, 'doses_aplicadas')
    doses['co_seq_cidadao'] = doses['co_seq_cidadao'].astype(int)
    doses['dt_nascimento'] = doses['dt_nascimento'].map(para_data)
    doses['dt_aplicacao'] = doses['dt_aplicacao'].map(para_data)
    doses['co_vacina'] = doses['co_vacina'].astype(int)
    doses['co_dose_imunobiologico'] = doses['co_dose_imunobiologico'].astype(int)
    aba_visitas = 'visitas' if 'visitas' in xls.sheet_names else 'vacinas'   # nome antigo da aba
    atd = pd.read_excel(xls, 'atendimentos').dropna(subset=['co_seq_cidadao'])
    vis = pd.read_excel(xls, aba_visitas).dropna(subset=['co_seq_cidadao'])
    atd['co_seq_cidadao'] = atd['co_seq_cidadao'].astype(int)
    vis['co_seq_cidadao'] = vis['co_seq_cidadao'].astype(int)
    if 'dt_atendimento' in atd.columns:
        atd['dt_atendimento'] = atd['dt_atendimento'].map(para_data)
        atd = atd[['co_seq_cidadao', 'dt_atendimento']]
    else:
        atd = atd.astype({'total_atendimentos': int})[['co_seq_cidadao', 'total_atendimentos']]
    if 'dt_visita' in vis.columns:
        vis['dt_visita'] = vis['dt_visita'].map(para_data)
        vis = vis[['co_seq_cidadao', 'dt_visita']]
    else:
        vis = vis.astype({'total_visitas': int})[['co_seq_cidadao', 'total_visitas']]
    return doses, atd, vis


def carregar_criancas(arquivo_a, doses: pd.DataFrame | None = None) -> pd.DataFrame:
    """
    Lista de crianças (co_seq_cidadao, dt_nascimento, equipe, microarea).
    microarea: microárea do cadastro do cidadão ('FA' = fora de área); vazia na versão manual.
    Versão automática: aba "criancas", que inclui as crianças sem nenhuma dose registrada.
    Versão manual (sem a aba): crianças que aparecem nas doses, com a equipe da coluna no_equipe_fci.
    """
    xls = pd.ExcelFile(arquivo_a)
    if 'criancas' in xls.sheet_names:
        c = pd.read_excel(xls, 'criancas', dtype={'microarea': str}).rename(columns={'no_equipe': 'equipe'})
        c['co_seq_cidadao'] = c['co_seq_cidadao'].astype(int)
        c['dt_nascimento'] = c['dt_nascimento'].map(para_data)
        if 'microarea' not in c.columns:
            c['microarea'] = None
        c['microarea'] = c['microarea'].where(c['microarea'].notna(), None)
        return c[['co_seq_cidadao', 'dt_nascimento', 'equipe', 'microarea']]
    if doses is None:
        doses = carregar_dataset_a(arquivo_a)[0]
    c = doses.groupby('co_seq_cidadao').agg(dt_nascimento=('dt_nascimento', 'first')).reset_index()
    c['equipe'] = c['co_seq_cidadao'].map(equipe_do_cidadao(doses))
    c['microarea'] = None
    return c


def totais_por_crianca(atd: pd.DataFrame, vis: pd.DataFrame, ate: dt.date | None = None) -> pd.DataFrame:
    """Total de atendimentos e de visitas por criança (até a data 'ate', se informada)."""
    def total(df, col_dt, col_tot, nome):
        if col_tot in df.columns:
            return df.set_index('co_seq_cidadao')[col_tot].rename(nome)
        x = df if ate is None else df[df[col_dt] <= ate]
        return x.groupby('co_seq_cidadao').size().rename(nome)
    t = pd.concat([total(atd, 'dt_atendimento', 'total_atendimentos', 'total_atendimentos'),
                   total(vis, 'dt_visita', 'total_visitas', 'total_visitas')], axis=1)
    return t.fillna(0).astype(int)


# --------------------------------------------------------------------------
# 4. Regras de validade das doses
# --------------------------------------------------------------------------
def data_aplicacao_valida(regra, nascimento, aplicacao) -> bool:
    """A dose foi aplicada dentro da janela de idade que conta para o PNI e o C2?"""
    unidade, minimo, maximo = regra['validade']
    if unidade == 'dias':
        return (aplicacao - nascimento).days <= maximo
    return minimo <= meses_completos(nascimento, aplicacao) <= maximo


def classificar(doses: pd.DataFrame, regras: list[dict], data_ref=DATA_REFERENCIA,
                criancas: pd.DataFrame | None = None) -> pd.DataFrame:
    """
    Aplica o motor de equivalências e devolve uma linha por (criança, dose do esquema) com:
      situacao_vacinal_real   'Em dia' | 'Apta em dia' | 'Apta em atraso' | None (fora do relatório)
      data_aplicacao_valida   True/False (só para doses em dia)
      intervalo_dias_valido   True/False/None (None quando a dose não exige intervalo)
      dose_valida_indicadores True/False (só para doses em dia)
      sem_dose_anterior       True quando a dose está em dia, exige dose de referência (regra de
                              30 dias) e nenhum registro dessa dose de referência (padrão ou
                              equivalente) tem data igual ou anterior; None quando não se aplica
    criancas: lista de crianças (co_seq_cidadao, dt_nascimento); quando informada, as crianças
    sem nenhuma dose registrada também são classificadas (todas as doses devidas ficam pendentes).
    Regras:
      - Em dia: existe registro da dose padrão ou de qualquer equivalente.
      - Sem registro e idade < idade indicada: não classificada (fora do relatório).
      - Hepatite B ao nascer sem registro após 30 dias de vida: segue a regra geral
        ('Apta em atraso'). A dose não pode mais ser aplicada, mas pode ter sido
        aplicada e não registrada, devendo ser conferida na caderneta e transcrita.
      - Apta em dia: atingiu a idade indicada há menos de 1 mês.
      - Apta em atraso: 1 mês ou mais após a idade indicada.
      - Intervalo: >= 30 dias em relação à dose de referência (padrão ou equivalente),
        desconsiderando o próprio registro (ex.: pneumocócica em dose única).
      - Uma dose em dia é válida para os indicadores se ao menos um registro que a
        atende cumpre a janela de idade e o intervalo.
      - Completude do esquema: quando não há registro da dose anterior, o intervalo não
        pode ser verificado (é considerado válido por falta de data para comparar) e a
        dose é sinalizada em sem_dose_anterior, para conferência da caderneta (dose
        anterior não transcrita ou dose registrada com o código errado).
    """
    saida = []
    por_crianca = {cid: g for cid, g in doses.groupby('co_seq_cidadao')}
    if criancas is None:
        lista = [(cid, g['dt_nascimento'].iloc[0]) for cid, g in por_crianca.items()]
    else:
        lista = list(criancas[['co_seq_cidadao', 'dt_nascimento']].itertuples(index=False, name=None))
    vazio = doses.iloc[0:0]
    for cid, nasc in lista:
        grupo = por_crianca.get(cid, vazio)
        idade = meses_completos(nasc, data_ref)
        registros = list(grupo[['co_vacina', 'co_dose_imunobiologico', 'dt_aplicacao']].itertuples(index=False))
        for regra in regras:
            linha = dict(co_seq_cidadao=cid, dt_nascimento=nasc, dose=regra['nome'], idade_meses=idade,
                         idade_indicada=regra['idade_ind'], situacao_vacinal_real=None,
                         data_aplicacao_valida=None, intervalo_dias_valido=None,
                         dose_valida_indicadores=None, sem_dose_anterior=None)
            atendem = [x for x in registros if (x[0], x[1]) in regra['codigos']]
            if atendem:
                linha['situacao_vacinal_real'] = 'Em dia'
                avaliacoes, tem_anterior = [], []
                for x in atendem:
                    ok_data = data_aplicacao_valida(regra, nasc, x[2])
                    ok_int = None
                    if regra['regra_ref']:
                        refs = [y[2] for y in registros
                                if (y[0], y[1]) in regra['regra_ref']['codigos'] and y[2] <= x[2] and y is not x]
                        ok_int = (x[2] - max(refs)).days >= 30 if refs else True
                        tem_anterior.append(bool(refs))
                    avaliacoes.append((ok_data, ok_int))
                linha['data_aplicacao_valida'] = any(a for a, _ in avaliacoes)
                linha['intervalo_dias_valido'] = None if regra['regra_ref'] is None else any(b for _, b in avaliacoes)
                linha['dose_valida_indicadores'] = any(a and (b is None or b) for a, b in avaliacoes)
                if regra['regra_ref']:
                    linha['sem_dose_anterior'] = not any(tem_anterior)
            elif idade < regra['idade_ind']:
                pass                                            # ainda não atingiu a idade indicada
            else:
                devida = somar_meses(nasc, regra['idade_ind'])
                linha['situacao_vacinal_real'] = ('Apta em dia' if data_ref < somar_meses(devida, 1)
                                                  else 'Apta em atraso')
            saida.append(linha)
    return pd.DataFrame(saida)


def equipe_do_cidadao(doses: pd.DataFrame) -> pd.Series:
    """
    Equipe da criança = equipe do cadastro individual atual do cidadão, informada
    na coluna no_equipe_fci do Dataset A (um único valor por criança). Por segurança, se
    houver mais de um valor para a mesma criança, usa o do registro mais recente.
    """
    ult = doses.sort_values('dt_aplicacao').groupby('co_seq_cidadao').tail(1)
    return ult.set_index('co_seq_cidadao')['no_equipe_fci']



# --------------------------------------------------------------------------
# 5. Comparação com a lista nativa de busca ativa (Dataset C)
# --------------------------------------------------------------------------
def comparar_lista_nativa(arquivo_c, situacao: pd.DataFrame, regras: list[dict]) -> pd.DataFrame:
    """
    Classifica cada item da lista nativa do e-SUS APS como:
      'falso positivo'             o motor considera a dose em dia (padrão ou equivalente)
      'pendência confirmada'       o motor também aponta a dose como pendente
      'não elegível pelo motor'    dose não classificada (criança abaixo da idade indicada)
      'fora da base atual'         criança que não está na extração (sem vínculo atual com equipe)
    O item é ligado à dose do esquema da qual é a dose padrão; se não for padrão de nenhuma,
    às doses das quais é equivalente (ex.: Tetraviral DU -> Varicela D1 e SCR D2).
    """
    c = pd.read_excel(arquivo_c)
    c = c.rename(columns={'ID': 'co_seq_cidadao'})
    sit = situacao.set_index(['co_seq_cidadao', 'dose'])['situacao_vacinal_real']
    ids_a = set(situacao['co_seq_cidadao'])
    classes = []
    for _, x in c.iterrows():
        par = (int(x['id_imuno']), int(x['id_dose']))
        alvo = [r['nome'] for r in regras if r['padrao'] == par] or \
               [r['nome'] for r in regras if par in r['codigos']]
        cid = None if pd.isna(x['co_seq_cidadao']) else int(x['co_seq_cidadao'])
        if cid not in ids_a:
            classes.append('fora da base atual')
        elif not alvo:
            classes.append('fora do Dataset D')
        else:
            s = [sit.get((cid, n)) for n in alvo]
            if all(v == 'Em dia' for v in s):
                classes.append('falso positivo')
            elif any(v in ('Apta em dia', 'Apta em atraso') for v in s):
                classes.append('pendência confirmada')
            else:
                classes.append('não elegível pelo motor')
    c['classificacao'] = classes
    return c


"""
Etapa 2 – Pipeline de extração diária, direto do PostgreSQL do e-SUS APS (somente leitura).

Substitui as etapas manuais do relatório (Seção 3.1.2):
  - recorte das crianças de 0 e 1 ano na data de referência;
  - vínculo cidadão x registros: tb_fat_cidadao_pec.co_cidadao = tb_cidadao.co_seq_cidadao
    (substitui o vínculo manual por CPF ou CNS);
  - equipe do CADASTRO INDIVIDUAL atual (tb_cidadao_vinculacao_equipe). Como no relatório nativo
    de busca ativa do e-SUS APS, só entram as crianças VINCULADAS a uma equipe;
  - inclusão das crianças SEM NENHUMA DOSE registrada (pedido do professor);
  - atendimentos e visitas COM A DATA de cada registro (para contar só o que ocorreu até a
    data em que cada dose era devida);
  - anonimização: só saem co_seq_cidadao (pseudônimo interno), data de nascimento, equipe,
    códigos de vacina e dose e datas. Nome, CPF, CNS, endereço e telefone nunca são lidos.

Saídas:
  dados_restritos/Dataset A - Extração do e-SUS APS.xlsx  -> fica só nesta máquina
      abas: criancas, doses_aplicadas, atendimentos, visitas
  saida_para_claude/02_resumo.txt                          -> apenas contagens agregadas

Uso:  py 02_extracao.py                  (data de referência = hoje)
      py 02_extracao.py 2026-10-24       (data de referência fixa, para reproduzir o relatório)
"""
import datetime as dt
import sys
from pathlib import Path

import pandas as pd

from conexao import conectar

PASTA = Path(__file__).resolve().parent
DATA_REF = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
INICIO = DATA_REF.replace(year=DATA_REF.year - 2) + dt.timedelta(days=1)   # 0 e 1 ano completos

IMUNOS = ['9', '14', '15', '22', '24', '26', '28', '29', '34', '39', '41', '42', '43', '45', '46', '47',
          '55', '56', '58', '59', '65', '73', '74', '106', '107']
CBO_AGENTES = ['515105', '322255', '515140', '5151F1']      # ACS, TACS, ACE, ACE

SQL_CRIANCAS = """
with vinc as (                      -- cadastro individual atual de cada cidadão
    select distinct on (v.co_cidadao) v.co_cidadao, v.nu_ine
    from tb_cidadao_vinculacao_equipe v
    where coalesce(v.st_saida_cadastro_obito, 0) = 0 and coalesce(v.st_saida_cadastro_territorio, 0) = 0
    order by v.co_cidadao, v.dt_atualizacao_cadastro desc nulls last
)
select c.co_seq_cidadao, c.dt_nascimento,
       eq.no_equipe,
       case when coalesce(c.st_fora_area, 0) = 1 then 'FA'      -- fora de área
            else nullif(trim(c.nu_micro_area), '') end as microarea
from tb_cidadao c
left join vinc on vinc.co_cidadao = c.co_seq_cidadao
left join (select distinct on (nu_ine) nu_ine, no_equipe from tb_equipe
           order by nu_ine, st_ativo desc nulls last) eq on eq.nu_ine = vinc.nu_ine
where c.dt_nascimento between %(ini)s and %(ref)s
  and coalesce(c.st_ativo, 1) = 1 and coalesce(c.st_faleceu, 0) = 0 and coalesce(c.st_unificado, 0) = 0
"""

SQL_PEC = """select p.co_seq_fat_cidadao_pec, p.co_cidadao
             from tb_fat_cidadao_pec p where p.co_cidadao = any(%(ids)s)"""

SQL_DOSES = """
select t1.co_fat_cidadao_pec,
       t4.nu_identificador::int as co_vacina,
       t3.nu_identificador::int as co_dose_imunobiologico,
       to_date(t2.co_dim_tempo_vacina_aplicada::text, 'yyyymmdd') as dt_aplicacao,
       t2.st_registro_anterior
from tb_fat_vacinacao t1
join tb_fat_vacinacao_vacina t2 on t2.co_fat_vacinacao = t1.co_seq_fat_vacinacao
join tb_dim_dose_imunobiologico t3 on t3.co_seq_dim_dose_imunobiologico = t2.co_dim_dose_imunobiologico
join tb_dim_imunobiologico t4 on t4.co_seq_dim_imunobiologico = t2.co_dim_imunobiologico
where t1.co_fat_cidadao_pec = any(%(pec)s) and t4.nu_identificador = any(%(imunos)s)
"""

SQL_ATEND = """select t1.co_fat_cidadao_pec, to_date(t1.co_dim_tempo::text, 'yyyymmdd') as dt_atendimento
               from tb_fat_atendimento_individual t1
               where t1.co_fat_cidadao_pec = any(%(pec)s)"""

SQL_VISITAS = """select t1.co_fat_cidadao_pec, to_date(t1.co_dim_tempo::text, 'yyyymmdd') as dt_visita
                 from tb_fat_visita_domiciliar t1
                 join tb_dim_cbo t2 on t2.co_seq_dim_cbo = t1.co_dim_cbo
                 where t1.co_fat_cidadao_pec = any(%(pec)s) and t2.nu_cbo = any(%(cbo)s)
                   and t1.co_dim_desfecho_visita = 1"""


def consulta(cur, sql, **p):
    cur.execute(sql, p)
    return pd.DataFrame(cur.fetchall(), columns=[d[0] for d in cur.description])


con = conectar()
cur = con.cursor()
todas = consulta(cur, SQL_CRIANCAS, ini=INICIO, ref=DATA_REF)
criancas = todas[todas['no_equipe'].notna()].copy()          # só crianças vinculadas a uma equipe
ids = [int(x) for x in criancas['co_seq_cidadao']]
pec = consulta(cur, SQL_PEC, ids=ids)
mapa = dict(zip(pec['co_seq_fat_cidadao_pec'], pec['co_cidadao']))
lista_pec = [int(x) for x in mapa]
doses = consulta(cur, SQL_DOSES, pec=lista_pec, imunos=IMUNOS)
atend = consulta(cur, SQL_ATEND, pec=lista_pec)
visitas = consulta(cur, SQL_VISITAS, pec=lista_pec, cbo=CBO_AGENTES)
con.close()

for df in (doses, atend, visitas):              # troca o identificador do fato pelo cidadão
    df.insert(0, 'co_seq_cidadao', df.pop('co_fat_cidadao_pec').map(mapa))
doses = doses[doses['dt_aplicacao'] <= DATA_REF].drop_duplicates(
    ['co_seq_cidadao', 'co_vacina', 'co_dose_imunobiologico', 'dt_aplicacao'])
atend = atend[atend['dt_atendimento'] <= DATA_REF]
visitas = visitas[visitas['dt_visita'] <= DATA_REF]
doses = doses.merge(criancas[['co_seq_cidadao', 'dt_nascimento', 'no_equipe']], on='co_seq_cidadao')
doses = doses.rename(columns={'no_equipe': 'no_equipe_fci'})[
    ['co_seq_cidadao', 'dt_nascimento', 'co_vacina', 'co_dose_imunobiologico', 'dt_aplicacao',
     'no_equipe_fci', 'st_registro_anterior']].sort_values(['co_seq_cidadao', 'dt_aplicacao'])

destino = PASTA / 'dados_restritos' / 'Dataset A - Extração do e-SUS APS.xlsx'
destino.parent.mkdir(exist_ok=True)
with pd.ExcelWriter(destino) as xw:
    criancas.to_excel(xw, sheet_name='criancas', index=False)
    doses.to_excel(xw, sheet_name='doses_aplicadas', index=False)
    atend.to_excel(xw, sheet_name='atendimentos', index=False)
    visitas.to_excel(xw, sheet_name='visitas', index=False)

# ---- resumo agregado (sem nenhum dado de linha)
com_dose = criancas['co_seq_cidadao'].isin(doses['co_seq_cidadao'])
idade = criancas['dt_nascimento'].map(lambda d: (DATA_REF.year - d.year) * 12 + DATA_REF.month - d.month
                                      - (DATA_REF.day < d.day))
equipes = criancas['no_equipe'].fillna('(sem equipe)')
rot = {e: f'Equipe {i + 1}' for i, e in enumerate(sorted(equipes.unique()))}
res = [f'Data de referência: {DATA_REF:%d/%m/%Y}  (nascidos de {INICIO:%d/%m/%Y} a {DATA_REF:%d/%m/%Y})', '',
       f'Crianças de 0 e 1 ano ativas no cadastro: {len(todas)}  -> fora por não ter equipe: {len(todas) - len(criancas)}',
       f'Crianças vinculadas a uma equipe (base da busca ativa): {len(criancas)}',
       f'  0 ano: {(idade < 12).sum()}   1 ano: {(idade >= 12).sum()}',
       f'  com ao menos 1 dose registrada: {com_dose.sum()}   sem nenhuma dose: {(~com_dose).sum()}',
       '  por equipe (nomes trocados por rótulos): ' + ', '.join(f'{rot[k]}={v}' for k, v in equipes.value_counts().items()),
       f'Registros tb_fat_cidadao_pec ligados às crianças: {len(pec)}  (crianças sem nenhum: {len(set(ids) - set(pec.co_cidadao))})',
       '',
       f'Doses do calendário infantil: {len(doses)}  de {doses.co_seq_cidadao.nunique()} crianças',
       f'  período das aplicações: {doses.dt_aplicacao.min()} a {doses.dt_aplicacao.max()}',
       f'  registros anteriores (transcrição): {int((doses.st_registro_anterior == 1).sum())}',
       f'Atendimentos individuais: {len(atend)}  de {atend.co_seq_cidadao.nunique()} crianças',
       f'Visitas de agentes (realizadas): {len(visitas)}  de {visitas.co_seq_cidadao.nunique()} crianças',
       '', 'Códigos de vacina e dose encontrados (contagem):']
res += [f'  {a}/{b}: {n}' for (a, b), n in doses.groupby(['co_vacina', 'co_dose_imunobiologico']).size().items()]
(PASTA / 'saida_para_claude' / '02_resumo.txt').write_text('\n'.join(res), encoding='utf-8')
print('OK: extração gravada em dados_restritos e resumo em saida_para_claude\\02_resumo.txt')

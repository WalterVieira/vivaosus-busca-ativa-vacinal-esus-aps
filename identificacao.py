"""
Identificação das crianças na tela, somente para profissionais autenticados pelo e-SUS APS.

A extração (02_extracao.py) e o modelo trabalham só com o código da criança (co_seq_cidadao).
Na hora de montar a tela de um profissional, o painel consulta no banco do e-SUS APS, em modo
somente leitura, o nome da criança e os nomes da mãe e do pai, apenas das crianças das equipes
liberadas para ele. Quando a criança tem nome social cadastrado (no_social), ele é o nome
exibido, como prevê a Carta dos Direitos dos Usuários da Saúde. Esses nomes ficam só na memória durante a montagem da página: não são
gravados em arquivo nem no registro de acesso. O admin vê apenas o código.
"""
SQL_NOMES = """
select c.co_seq_cidadao, coalesce(nullif(trim(c.no_social), ''), c.no_cidadao) as nome, c.no_mae, c.no_pai
from tb_cidadao c
where c.co_seq_cidadao = any(%(ids)s)
"""


def nomes(con, ids) -> dict:
    """{co_seq_cidadao: {"nome": ..., "mae": ..., "pai": ...}}"""
    ids = sorted({int(i) for i in ids})
    if not ids:
        return {}
    cur = con.cursor()
    cur.execute(SQL_NOMES, {'ids': ids})
    limpa = lambda v: ' '.join(str(v).split()).title() if v and str(v).strip() else None
    return {cid: dict(nome=limpa(n), mae=limpa(m), pai=limpa(p)) for cid, n, m, p in cur.fetchall()}

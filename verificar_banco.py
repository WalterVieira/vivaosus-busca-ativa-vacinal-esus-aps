"""
Confere se o usuário do banco informado no config.ini pode ler tudo o que o sistema usa,
sem ler nenhum dado de pessoas (só consulta o catálogo de permissões do PostgreSQL).

Uso:  py verificar_banco.py
Na instalação padrão do e-SUS APS já existe o usuário esus_leitura, somente leitura.
Se ele não existir (por exemplo, banco instalado em outro servidor), veja o Apêndice G
do relatório: criação de um usuário só de leitura com CREATE ROLE e GRANT SELECT.
"""
TABELAS_EXTRACAO = ['tb_cidadao', 'tb_cidadao_vinculacao_equipe', 'tb_dim_cbo', 'tb_dim_dose_imunobiologico',
                    'tb_dim_imunobiologico', 'tb_equipe', 'tb_fat_atendimento_individual', 'tb_fat_cidadao_pec',
                    'tb_fat_vacinacao', 'tb_fat_vacinacao_vacina', 'tb_fat_visita_domiciliar']
TABELAS_LOGIN = ['tb_usuario', 'tb_prof', 'tb_lotacao', 'tb_ator_papel', 'tb_equipe', 'tb_tipo_equipe']
TABELAS = list(dict.fromkeys(TABELAS_EXTRACAO + TABELAS_LOGIN))

SQL = """
select t.nome,
       to_regclass(t.nome) is not null as existe,
       case when to_regclass(t.nome) is null then false
            else has_table_privilege(current_user, t.nome, 'SELECT') end as leitura,
       case when to_regclass(t.nome) is null then false
            else has_table_privilege(current_user, t.nome, 'INSERT')
              or has_table_privilege(current_user, t.nome, 'UPDATE')
              or has_table_privilege(current_user, t.nome, 'DELETE') end as escrita
from unnest(%(tabelas)s::text[]) as t(nome)
"""


def verificar(con) -> dict:
    cur = con.cursor()
    cur.execute('select current_user, (select rolsuper from pg_roles where rolname = current_user)')
    usuario, superusuario = cur.fetchone()
    cur.execute(SQL, {'tabelas': TABELAS})
    linhas = [dict(tabela=n, existe=e, leitura=l, escrita=w,
                   uso='login' if n in TABELAS_LOGIN and n not in TABELAS_EXTRACAO else
                       ('extração e login' if n in TABELAS_LOGIN else 'extração'))
              for n, e, l, w in cur.fetchall()]
    ok = all(x['existe'] and x['leitura'] for x in linhas)
    so_leitura = not superusuario and not any(x['escrita'] for x in linhas)
    return dict(usuario=usuario, superusuario=bool(superusuario), tabelas=linhas, ok=ok, so_leitura=so_leitura)


if __name__ == '__main__':
    from conexao import conectar
    r = verificar(conectar())
    print(f"Usuário do banco: {r['usuario']}")
    for x in r['tabelas']:
        st = 'OK' if x['existe'] and x['leitura'] else ('NÃO EXISTE' if not x['existe'] else 'SEM PERMISSÃO DE LEITURA')
        print(f"  {x['tabela']:<32} {x['uso']:<17} {st}{'  (atenção: também pode alterar)' if x['escrita'] else ''}")
    print('Leitura: tudo certo.' if r['ok'] else 'Leitura: faltam permissões (veja o Apêndice G).')
    print('Usuário somente leitura: sim.' if r['so_leitura'] else
          'Atenção: este usuário pode alterar o banco. Use o esus_leitura ou um usuário só de leitura.')

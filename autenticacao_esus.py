"""
Autenticação de profissionais com a conta do e-SUS APS (somente leitura).

Formato do ds_senha em tb_usuario (verificado no banco):
  algoritmo:iteracoes:tamanho:sal_base64:hash_base64
  ex.: sha256:64000:32:<sal>:<hash>  ->  PBKDF2-HMAC-SHA256, 64000 iterações, 32 bytes
       sha1:64000:18:<sal>:<hash>    ->  PBKDF2-HMAC-SHA1 (contas mais antigas)
Hashes em formato antigo (32 caracteres hexadecimais) e senhas vazias não são aceitos.
O login é o CPF (ds_login), e o usuário não pode estar bloqueado (st_bloqueado = 0).
A senha digitada só é usada para recalcular o hash; nada é gravado.
"""
import base64
import hashlib
import hmac
import re

SQL_USUARIO = """select u.co_seq_usuario, u.ds_senha
                 from tb_usuario u where u.ds_login = %(cpf)s and coalesce(u.st_bloqueado, 0) = 0"""

SQL_EQUIPES = """
select distinct e.no_equipe, te.sg_tipo_equipe
from tb_prof p
join tb_lotacao l on l.co_prof = p.co_seq_prof
join tb_ator_papel ap on ap.co_seq_ator_papel = l.co_ator_papel
join tb_equipe e on e.co_seq_equipe = l.co_equipe
join tb_tipo_equipe te on te.co_seq_tipo_equipe = e.tp_equipe
where p.co_usuario = %(usuario)s
  and coalesce(ap.st_ativo, 0) = 1 and l.dt_desativacao_lotacao is null
  and coalesce(e.st_ativo, 1) = 1
  and upper(te.sg_tipo_equipe) in ('ESF', 'EAP')
"""


def senha_confere(senha: str, armazenado: str | None) -> bool:
    if not armazenado:
        return False
    partes = armazenado.split(':')
    if len(partes) != 5:
        return False                                 # formato antigo: não aceito
    alg, it, tam, sal, esperado = partes
    if alg not in ('sha256', 'sha1'):
        return False
    try:
        calc = hashlib.pbkdf2_hmac(alg, senha.encode('utf-8'), base64.b64decode(sal), int(it), int(tam))
        return hmac.compare_digest(calc, base64.b64decode(esperado))
    except (ValueError, TypeError):
        return False


def equipes_do_usuario(con, co_usuario) -> list:
    """Equipes ESF/eAP em que o usuário tem lotação ativa (nomes em ordem alfabética)."""
    cur = con.cursor()
    cur.execute(SQL_EQUIPES, {'usuario': co_usuario})
    return sorted(n for n, _ in cur.fetchall())


def equipes_do_cpf(con, cpf: str):
    """Usado na entrada pelo e-SUS APS (Sistemas Externos): o CPF já chega assinado pelo
    próprio e-SUS APS, por isso não há senha a conferir. Devolve None se não houver usuário
    ativo (não bloqueado) com esse CPF; senão, a lista de equipes ESF/eAP liberadas."""
    cpf = re.sub(r'\D', '', cpf or '')
    if len(cpf) != 11:
        return None
    cur = con.cursor()
    cur.execute(SQL_USUARIO, {'cpf': cpf})
    usuarios = [u for u, _ in cur.fetchall()]
    if not usuarios:
        return None
    return sorted({e for u in usuarios for e in equipes_do_usuario(con, u)})


def autenticar(con, cpf: str, senha: str):
    """Devolve a lista de equipes (ESF/eAP) liberadas, ou None se o login falhar."""
    cpf = re.sub(r'\D', '', cpf or '')
    if len(cpf) != 11 or not senha:
        return None
    cur = con.cursor()
    cur.execute(SQL_USUARIO, {'cpf': cpf})
    linhas = cur.fetchall()
    usuario = next((u for u, h in linhas if senha_confere(senha, h)), None)
    if usuario is None:
        return None
    return equipes_do_usuario(con, usuario)


SQL_NOME_PROF = """
select coalesce(nullif(trim(p.no_social_profissional), ''), p.no_civil_profissional)
from tb_usuario u
join tb_prof p on p.co_usuario = u.co_seq_usuario
where u.ds_login = %(cpf)s and coalesce(u.st_bloqueado, 0) = 0
limit 1
"""


def nome_profissional(con, cpf: str):
    """Nome do profissional no e-SUS APS (rodapé do PDF): o nome social, se houver; senão, o civil."""
    cur = con.cursor()
    cur.execute(SQL_NOME_PROF, {'cpf': re.sub(r'\D', '', cpf or '')})
    linha = cur.fetchone()
    return ' '.join(linha[0].split()).title() if linha and linha[0] else None

"""
Painel de busca ativa vacinal qualificada – Projeto Viva o SUS

Aplicação Flask que roda no servidor do e-SUS APS do município e é aberta dentro do próprio
e-SUS APS pela funcionalidade "Sistemas Externos" (menu lateral).

O que o painel mostra, por equipe:
  1. Crianças com doses pendentes após aplicar as equivalências do PNI
     ('Apta em atraso' e 'Apta em dia');
  2. Para as doses 'Apta em dia', a probabilidade de atraso estimada pelo modelo campeão
     (Regressão Logística, modelo_campeao.joblib), usada para priorizar a busca;
  3. Doses registradas que não são válidas para a cobertura do PNI e para o C2
     (intervalo inferior a 30 dias ou aplicação após o prazo máximo);
  4. Doses registradas sem a dose anterior do esquema, para conferência da caderneta.

Formas de entrada (LGPD, arts. 6º, 37, 46 e 47):
  1) pelo e-SUS APS (Sistemas Externos): o e-SUS APS abre /esus com o CPF do profissional e uma
     assinatura HMAC-SHA256; com a assinatura válida, o profissional entra sem digitar senha
     (sistemas_externos.py);
  2) pela tela de login: CPF e a mesma senha do e-SUS APS, conferida no banco do e-SUS APS
     (autenticacao_esus.py). O admin pode desligar essa forma na tela Configurações;
  3) admin: único usuário local (senha em hash no usuarios.json, criada com
     python criar_usuario.py admin). Vê todas as equipes e acessa a tela Configurações.
  Nas formas 1 e 2, o profissional vê somente as equipes ESF e eAP da sua lotação ativa e, só
  para ele, o nome da criança e os nomes da mãe e do pai, lidos no banco na hora (identificacao.py;
  nada é gravado). O admin vê apenas o código da criança. As equipes são lidas no banco a cada
  entrada. Sessão com tempo limite, bloqueio após 5 senhas erradas, proteção CSRF nos formulários e registro de cada acesso em acessos.log (CPF mascarado).

Configurações (tela /admin/configuracoes, arquivo configuracoes.json): endereço público do painel,
endereço do e-SUS APS, chave de assinatura, validade do link, formas de entrada, modo iFrame e
tempo da sessão.

Execução local:  python app.py   ->  http://127.0.0.1:5000   (produção: python servidor.py)
Variáveis de ambiente:
  VIVA_SECRET_KEY  chave das sessões        VIVA_DATASET_A  arquivo da extração diária
  VIVA_DATA_REF    AAAA-MM-DD ou "hoje"     VIVA_HTTPS=1    cookie só por HTTPS
"""
import datetime as dt
import functools
import json
import os
import secrets
import time
from urllib.parse import urlsplit

import joblib
import pandas as pd
from flask import Flask, abort, jsonify, redirect, render_template_string, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import configuracoes
import motor_equivalencias as me
import sistemas_externos
from autenticacao_esus import autenticar, equipes_do_cpf, nome_profissional
import relatorio_pdf
from identificacao import nomes as nomes_criancas
from modelo_ml import ARQ_A, ARQ_D, CATEGORICAS, NUMERICAS, montar_base

app = Flask(__name__)
app.config.update(SECRET_KEY=os.environ.get('VIVA_SECRET_KEY') or secrets.token_hex(32),
                  SESSION_COOKIE_HTTPONLY=True)
ARQ_USUARIOS = os.environ.get('VIVA_USUARIOS', 'usuarios.json')
ARQ_LOG = os.environ.get('VIVA_LOG', 'acessos.log')
MAX_TENTATIVAS, BLOQUEIO_S = 5, 15 * 60
_falhas = {}                                   # login -> (tentativas, instante da última falha)
ADMIN = 'admin'
MSG_FALHA = ('CPF ou senha inválidos. Use o CPF e a senha do e-SUS APS. Se a sua senha é muito antiga '
             'ou nunca foi definida, troque-a no e-SUS APS antes de acessar o painel.')
MSG_SEM_LOTACAO = 'Seu usuário não tem lotação ativa em equipe ESF ou eAP. Procure a coordenação da APS.'
GRATUITO = ('Projeto Viva o SUS: solução totalmente gratuita para municípios que usam o e-SUS APS com '
            'banco de dados PostgreSQL. Testada na versão 9.6 do PostgreSQL, a padrão da instalação do e-SUS APS.')
app.jinja_env.globals['gratuito'] = GRATUITO
MSG_SO_ESUS = 'O acesso dos profissionais é feito pelo e-SUS APS, no menu lateral, em Sistemas externos.'


def aplicar_configuracoes(cfg: dict):
    """Leva para o Flask o que depende das configurações (vale na hora, sem reiniciar)."""
    app.config['PERMANENT_SESSION_LIFETIME'] = dt.timedelta(minutes=int(cfg['sessao_minutos']))
    if cfg['modo_iframe']:                    # dentro do e-SUS APS o cookie precisa ser cross-site
        app.config.update(SESSION_COOKIE_SAMESITE='None', SESSION_COOKIE_SECURE=True)
    else:
        app.config.update(SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.environ.get('VIVA_HTTPS') == '1')


CFG = configuracoes.carregar()
aplicar_configuracoes(CFG)


def data_referencia() -> dt.date:
    v = os.environ.get('VIVA_DATA_REF', '')
    if v.lower() == 'hoje':
        return dt.date.today()
    return dt.date.fromisoformat(v) if v else me.DATA_REFERENCIA
MODELO = joblib.load(os.environ.get('MODELO', 'modelo_campeao.joblib'))
_cache = {}


def carregar_bases():
    """Protótipo: lê o Dataset A e o Dataset D. Em produção: consultas SQL somente leitura."""
    regras = me.carregar_regras(ARQ_D)
    doses, atd, vis = me.carregar_dataset_a(ARQ_A)
    criancas = me.carregar_criancas(ARQ_A, doses)     # inclui crianças sem nenhuma dose
    return regras, doses, atd, vis, criancas


def processar(data_ref: dt.date):
    """Executa o motor de equivalências e o modelo; o resultado fica em cache por dia."""
    chave = (data_ref, os.path.getmtime(ARQ_A))       # nova extração do dia -> recalcula
    if chave in _cache:
        return _cache[chave]
    regras, doses, atd, vis, criancas = carregar_bases()
    situacao = me.classificar(doses, regras, data_ref, criancas=criancas)
    base = montar_base(situacao, atd, vis, criancas.set_index('co_seq_cidadao')['equipe'])
    base['microarea'] = base['co_seq_cidadao'].map(criancas.set_index('co_seq_cidadao')['microarea'])
    pend = base[base['situacao_vacinal_real'].isin(['Apta em dia', 'Apta em atraso'])].copy()
    pend['prob_atraso'] = None
    m = pend['situacao_vacinal_real'].eq('Apta em dia')
    if m.any():
        pend.loc[m, 'prob_atraso'] = MODELO.predict_proba(pend.loc[m, NUMERICAS + CATEGORICAS])[:, 1].round(2)
    pend['observacao'] = pend['dose'].map(
        lambda d: 'Não aplicar: conferir caderneta e transcrever' if d.startswith('Hepatite B') else '')
    invalidas = base[base['dose_valida_indicadores'].eq(False)].copy()
    invalidas['motivo'] = invalidas.apply(
        lambda r: 'Aplicada após o prazo máximo' if r['data_aplicacao_valida'] == False
        else 'Intervalo inferior a 30 dias', axis=1)
    sem_ant = base[base['sem_dose_anterior'].eq(True)].copy()
    sem_ant['dose_anterior'] = sem_ant['dose'].map({r['nome']: r['ref'] for r in regras})
    _cache.clear()
    _cache[chave] = (pend, invalidas, sem_ant)
    return pend, invalidas, sem_ant


# --------------------------------------------------------------------------
# Segurança: cabeçalhos, CSRF, usuários e registro de acesso
# --------------------------------------------------------------------------
def origem(url: str) -> str:
    p = urlsplit(url.strip())
    return f'{p.scheme}://{p.netloc}' if p.scheme in ('http', 'https') and p.netloc else ''


@app.after_request
def cabecalhos(resp):
    """Só o próprio painel e o e-SUS APS configurado podem abrir o painel em iFrame."""
    quem = "'self'" + (f" {origem(CFG['endereco_esus'])}" if CFG['modo_iframe'] and origem(CFG['endereco_esus']) else '')
    resp.headers['Content-Security-Policy'] = f'frame-ancestors {quem}'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Referrer-Policy'] = 'no-referrer'          # o CPF da URL não vaza para outros sites
    resp.headers['Cache-Control'] = 'no-store'
    return resp


def token_csrf() -> str:
    if '_csrf' not in session:
        session['_csrf'] = secrets.token_hex(16)
    return session['_csrf']


app.jinja_env.globals['csrf'] = token_csrf


@app.before_request
def conferir_csrf():
    if request.method == 'POST':
        enviado = request.form.get('_csrf', '')
        if not enviado or not secrets.compare_digest(enviado, session.get('_csrf', '')):
            if request.path == url_for('login'):
                return render_template_string(LOGIN, erro='A página expirou. Digite os dados de novo.',
                                              senha_ligada=CFG['login_senha'], so_esus=MSG_SO_ESUS)
            abort(400, 'Formulário expirado. Volte e tente de novo.')


def usuarios() -> dict:
    """Usuário local (apenas o admin): {"admin": {"hash": ...}}."""
    try:
        with open(ARQ_USUARIOS, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def mascarar_cpf(cpf: str) -> str:
    """O CPF não aparece inteiro na tela nem no log: 12345678901 -> ***.456.789-**"""
    return f'***.{cpf[3:6]}.{cpf[6:9]}-**'


def chave_login(digitado: str) -> str:
    d = digitado.strip()
    return ADMIN if d.lower() == ADMIN else ''.join(c for c in d if c.isdigit())


def entrar_admin(senha: str):
    u = usuarios().get(ADMIN)
    return 'TODAS' if u and check_password_hash(u['hash'], senha) else None


def com_banco(funcao, *args):
    from conexao import conectar               # só é preciso quando há banco configurado
    con = conectar()
    try:
        return funcao(con, *args)
    finally:
        con.close()


def entrar_esus(cpf: str, senha: str):
    return com_banco(autenticar, cpf, senha)


def equipes_assinado(cpf: str):
    return com_banco(equipes_do_cpf, cpf)


def registrar(evento: str):
    linha = (f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}\t{session.get('usuario', '-')}\t"
             f"{request.remote_addr}\t{request.path}\t{evento}\n")
    with open(ARQ_LOG, 'a', encoding='utf-8') as f:
        f.write(linha)


def abrir_sessao(rotulo: str, equipes, forma: str, cpf: str | None = None):
    nome = None
    if cpf:                                       # nome do profissional, para o rodapé do PDF
        try:
            nome = com_banco(nome_profissional, cpf)
        except Exception as exc:
            registrar(f'erro ao buscar o nome do profissional: {type(exc).__name__}')
    csrf = session.get('_csrf')
    session.clear()
    session.update(usuario=rotulo, nome=nome, equipes=equipes, forma=forma, _csrf=csrf or secrets.token_hex(16))
    session.permanent = True
    registrar(f'login ({forma})' + ('' if equipes == 'TODAS' else f' – {len(equipes)} equipe(s)'))


def login_obrigatorio(view):
    @functools.wraps(view)
    def envolve(*args, **kwargs):
        if 'usuario' not in session:
            return redirect(url_for('login', proxima=request.path))
        session.permanent = True               # renova o tempo da sessão a cada uso
        return view(*args, **kwargs)
    return envolve


def so_admin(view):
    @functools.wraps(view)
    def envolve(*args, **kwargs):
        if session.get('usuario') != ADMIN:
            abort(403)
        return view(*args, **kwargs)
    return login_obrigatorio(envolve)


def _norm(nome) -> str:
    return ' '.join(str(nome).upper().split())


def equipes_filtradas(pedida: str):
    """(lista de equipes a mostrar ou None = todas, rótulo para o log). O admin escolhe qualquer
    equipe; o profissional só escolhe entre as suas e, se não escolher, vê todas as suas."""
    liberadas = session.get('equipes')
    if liberadas == 'TODAS':
        return ([pedida] if pedida else None), (pedida or 'todas')
    if pedida and _norm(pedida) in {_norm(e) for e in liberadas}:
        return [pedida], pedida
    return list(liberadas), 'minhas equipes'


def filtrar(df: pd.DataFrame, equipes):
    if equipes is None:
        return df
    alvo = {_norm(e) for e in equipes}
    return df[df['equipe'].map(_norm).isin(alvo)]


ESTILO = """
 body{font-family:Arial,sans-serif;background:#f5f7fa;color:#1b1b1b}
 .caixa{max-width:360px;margin:80px auto;background:#fff;padding:28px;border:1px solid #dce3ec;border-radius:8px}
 h1{font-size:18px;color:#003366;margin-top:0} label{display:block;font-size:13px;margin-top:12px}
 input{width:100%;box-sizing:border-box;padding:8px;margin-top:4px;border:1px solid #c5ced9;border-radius:4px}
 button{margin-top:18px;width:100%;padding:9px;background:#003366;color:#fff;border:0;border-radius:4px;cursor:pointer}
 .erro{color:#b42318;font-size:13px} .ok{color:#067647;font-size:13px} .nota{color:#555;font-size:11px;margin-top:14px}
"""

LOGIN = """
<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<title>Entrar – Viva o SUS</title><link rel="icon" type="image/png" href="/static/favicon.png">
<style>""" + ESTILO + """</style></head><body>
<form method="post" class="caixa">
 <img src="/static/logo.png" alt="Viva o SUS" style="width:100%;margin-bottom:10px">
 <h1>Busca ativa vacinal qualificada</h1>
 {% if erro %}<p class="erro">{{ erro }}</p>{% endif %}
 <input type="hidden" name="_csrf" value="{{ csrf() }}">
 <label>CPF{% if not senha_ligada %} (ou admin){% endif %}<input name="usuario" autocomplete="username" required
   {% if senha_ligada %}placeholder="somente números"{% else %}placeholder="admin"{% endif %}></label>
 <label>Senha<input name="senha" type="password" autocomplete="current-password" required></label>
 <button type="submit">Entrar</button>
 <p class="nota">{% if senha_ligada %}Use o CPF e a senha do e-SUS APS. Cada profissional vê somente as equipes
 ESF e eAP da sua lotação ativa.{% else %}{{ so_esus }} Esta tela é só para o admin.{% endif %}
 Acesso restrito; os acessos são registrados (LGPD).</p>
 <p class="nota" style="border-top:1px solid #dce3ec;padding-top:10px">{{ gratuito }}</p>
</form></body></html>
"""

AVISO = """
<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<title>Viva o SUS</title><link rel="icon" type="image/png" href="/static/favicon.png">
<style>""" + ESTILO + """</style></head><body>
<div class="caixa"><img src="/static/logo.png" alt="Viva o SUS" style="width:100%;margin-bottom:10px"><h1>Busca ativa vacinal qualificada</h1><p class="erro">{{ msg }}</p>
<p class="nota">Se o problema continuar, procure o administrador do painel.</p></div></body></html>
"""


@app.route('/login', methods=['GET', 'POST'])
def login():
    erro = None
    if request.method == 'POST':
        chave = chave_login(request.form.get('usuario', ''))
        senha = request.form.get('senha', '')
        rotulo = ADMIN if chave == ADMIN else (mascarar_cpf(chave) if len(chave) == 11 else 'login inválido')
        n, quando = _falhas.get(chave, (0, 0.0))
        if n >= MAX_TENTATIVAS and time.time() - quando < BLOQUEIO_S:
            registrar(f'login bloqueado: {rotulo}')
            erro = 'Muitas tentativas. Tente novamente em 15 minutos.'
        elif chave != ADMIN and not CFG['login_senha']:
            registrar(f'login por senha desligado: {rotulo}')
            erro = MSG_SO_ESUS
        else:
            try:
                equipes = entrar_admin(senha) if chave == ADMIN else entrar_esus(chave, senha)
            except Exception as exc:              # banco desligado, config.ini ausente etc.
                registrar(f'erro ao consultar o e-SUS APS: {type(exc).__name__}')
                equipes, erro = None, 'Não foi possível consultar o e-SUS APS agora. Tente novamente em instantes.'
            if erro is None and equipes is None:
                _falhas[chave] = (n + 1 if n < MAX_TENTATIVAS else 1, time.time())
                registrar(f'falha de login: {rotulo}')
                erro = 'Usuário ou senha inválidos.' if chave == ADMIN else MSG_FALHA
            elif erro is None and not equipes:
                _falhas.pop(chave, None)
                registrar(f'sem lotação ESF/eAP: {rotulo}')
                erro = MSG_SEM_LOTACAO
            elif erro is None:
                _falhas.pop(chave, None)
                abrir_sessao(rotulo, equipes, 'admin' if chave == ADMIN else 'CPF e senha', None if chave == ADMIN else chave)
                padrao = url_for('inicio_admin') if chave == ADMIN else '/'
                destino = request.args.get('proxima', padrao)
                if destino == '/' and chave == ADMIN:
                    destino = padrao
                return redirect(destino if destino.startswith('/') and not destino.startswith('//') else padrao)
    return render_template_string(LOGIN, erro=erro, senha_ligada=CFG['login_senha'], so_esus=MSG_SO_ESUS)


@app.route('/esus')
def entrada_esus():
    """Entrada pelo e-SUS APS (Sistemas Externos): confere a assinatura e abre a sessão."""
    if not CFG['entrada_esus']:
        return render_template_string(AVISO, msg='A entrada pelo e-SUS APS está desligada neste painel.'), 403
    endereco = CFG['endereco_publico'] or request.host_url
    url = sistemas_externos.url_assinada(endereco, request.path, request.query_string.decode('utf-8', 'replace'))
    valido, motivo = sistemas_externos.conferir(url, CFG['chave_assinatura'], int(CFG['janela_minutos']) * 60)
    if not valido:
        registrar(f'entrada e-SUS APS recusada: {motivo}')
        msg = ('O link de acesso expirou. Feche esta tela e abra o painel de novo pelo e-SUS APS.'
               if motivo in ('link expirado', 'link já utilizado')
               else 'Não foi possível confirmar que o acesso veio do e-SUS APS. Abra o painel pelo menu do e-SUS APS.')
        return render_template_string(AVISO, msg=msg), 403
    cpf = ''.join(c for c in request.args.get('documento-profissional', '') if c.isdigit())
    if len(cpf) != 11:                              # sem CPF, o e-SUS APS envia o CNS
        registrar('entrada e-SUS APS sem CPF')
        return render_template_string(AVISO, msg='Seu cadastro no e-SUS APS não tem CPF. Procure o administrador.'), 403
    try:
        equipes = equipes_assinado(cpf)
    except Exception as exc:
        registrar(f'erro ao consultar o e-SUS APS: {type(exc).__name__}')
        return render_template_string(AVISO, msg='Não foi possível consultar o e-SUS APS agora. Tente novamente.'), 503
    if equipes is None:
        registrar(f'entrada e-SUS APS: usuário inativo ou bloqueado {mascarar_cpf(cpf)}')
        return render_template_string(AVISO, msg='Seu usuário está bloqueado ou não foi encontrado no e-SUS APS.'), 403
    if not equipes:
        registrar(f'sem lotação ESF/eAP: {mascarar_cpf(cpf)}')
        return render_template_string(AVISO, msg=MSG_SEM_LOTACAO), 403
    abrir_sessao(mascarar_cpf(cpf), equipes, 'e-SUS APS', cpf)
    return redirect(url_for('painel'))


@app.route('/sair')
def sair():
    registrar('logout')
    vinha_do_esus = session.get('forma') == 'e-SUS APS'
    session.clear()
    if vinha_do_esus:
        return render_template_string(AVISO, msg='Você saiu do painel. Para voltar, abra-o de novo pelo e-SUS APS.')
    return redirect(url_for('login'))


# --------------------------------------------------------------------------
# Tela Configurações (somente admin)
# --------------------------------------------------------------------------
CONFIG = """
<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<title>Configurações – Viva o SUS</title>
<style>
 body{font-family:Arial,sans-serif;margin:24px;color:#1b1b1b;max-width:900px}
 h1{font-size:20px} h2{font-size:16px;margin-top:28px;color:#003366}
 fieldset{border:1px solid #dce3ec;border-radius:8px;padding:14px 18px;margin-top:14px}
 label{display:block;font-size:13px;margin-top:10px} .ajuda{color:#555;font-size:12px;margin:4px 0 0;line-height:1.9}
 input[type=text],input[type=password],input[type=number]{width:100%;box-sizing:border-box;padding:7px;border:1px solid #c5ced9;border-radius:4px}
 input[type=number]{width:120px} code{background:#f2f4f7;padding:2px 4px;border-radius:3px;word-break:break-all}
 button{margin-top:14px;padding:8px 16px;background:#003366;color:#fff;border:0;border-radius:4px;cursor:pointer}
 .ok{color:#067647} .erro{color:#b42318} table{border-collapse:collapse;font-size:13px;margin-top:8px}
 td,th{border-bottom:1px solid #ddd;padding:4px 10px;text-align:left}
</style></head><body>
<h1>Configurações do painel</h1>
<p style="font-size:12px;color:#1f5130;background:#eef8f0;border:1px solid #cfe3d3;border-radius:6px;padding:8px 12px">{{ gratuito }}</p>
<p><a href="/admin">← Início</a> · <a href="/">Relatório de busca ativa</a> · <a href="/sair">Sair</a></p>
{% if msg %}<p class="{{ 'erro' if erro else 'ok' }}">{{ msg }}</p>{% endif %}

<form method="post"><input type="hidden" name="_csrf" value="{{ csrf() }}"><input type="hidden" name="acao" value="salvar">
<fieldset><legend><b>1. Endereços</b></legend>
 <label>Endereço público do painel (HTTPS)<input type="text" name="endereco_publico" value="{{ c.endereco_publico }}" placeholder="https://buscaativa.municipio.gov.br"></label>
 <p class="ajuda">O endereço que o navegador usa para abrir o painel. É usado para conferir a assinatura do e-SUS APS.</p>
 <label>Endereço do e-SUS APS<input type="text" name="endereco_esus" value="{{ c.endereco_esus }}" placeholder="https://esus.municipio.gov.br"></label>
 <p class="ajuda">Único site, além do próprio painel, que pode exibir o painel dentro de uma janela (iFrame).</p>
</fieldset>
<fieldset><legend><b>2. Integração com o e-SUS APS (Sistemas Externos)</b></legend>
 <label><input type="checkbox" name="entrada_esus" {{ 'checked' if c.entrada_esus }}> Aceitar a entrada pelo e-SUS APS (sem digitar senha)</label>
 <label>Chave de assinatura <span class="{{ 'ok' if c.chave_assinatura else 'erro' }}">({{ 'definida' if c.chave_assinatura else 'não definida' }})</span>
  <input type="password" name="chave_assinatura" autocomplete="off" placeholder="cole aqui para definir ou trocar; deixe vazio para manter"></label>
 <p class="ajuda">Gerada pelo e-SUS APS ao cadastrar o sistema externo. Ela não aparece de novo nesta tela.</p>
 <label>Validade do link assinado (minutos)<input type="number" name="janela_minutos" min="1" max="120" value="{{ c.janela_minutos }}"></label>
 <label><input type="checkbox" name="modo_iframe" {{ 'checked' if c.modo_iframe }}> Painel aberto dentro do e-SUS APS (iFrame; exige HTTPS)</label>
 <p class="ajuda">URL para cadastrar no e-SUS APS (Integração &gt; Sistemas externos, local de acesso: menu lateral):<br>
 <code>{{ url_cadastro }}</code></p>
</fieldset>
<fieldset><legend><b>3. Acesso</b></legend>
 <label><input type="checkbox" name="login_senha" {{ 'checked' if c.login_senha }}> Permitir login com CPF e senha do e-SUS APS na tela do painel</label>
 <p class="ajuda">Desligue para que os profissionais só entrem pelo e-SUS APS. O admin sempre pode entrar pela tela de login.</p>
 <label>Tempo sem uso até a sessão expirar (minutos)<input type="number" name="sessao_minutos" min="5" max="240" value="{{ c.sessao_minutos }}"></label>
</fieldset>
<button type="submit">Salvar configurações</button>
</form>

<h2>Banco de dados</h2>
<form method="post"><input type="hidden" name="_csrf" value="{{ csrf() }}"><input type="hidden" name="acao" value="banco">
<p class="ajuda">Confere se o usuário do config.ini lê todas as tabelas usadas pelo sistema (sem ler dados de pessoas).</p>
<button type="submit">Testar conexão e permissões</button></form>
{% if banco %}
 {% if banco.erro %}<p class="erro">Falha na conexão: {{ banco.erro }}</p>{% else %}
 <p>Usuário do banco: <b>{{ banco.usuario }}</b> ·
  <span class="{{ 'ok' if banco.ok else 'erro' }}">{{ 'leitura OK' if banco.ok else 'faltam permissões' }}</span> ·
  <span class="{{ 'ok' if banco.so_leitura else 'erro' }}">{{ 'somente leitura' if banco.so_leitura else 'ATENÇÃO: usuário pode alterar o banco' }}</span></p>
 <table><tr><th>Tabela</th><th>Uso</th><th>Situação</th></tr>
 {% for t in banco.tabelas %}<tr><td>{{ t.tabela }}</td><td>{{ t.uso }}</td>
 <td class="{{ 'ok' if t.existe and t.leitura else 'erro' }}">{{ 'OK' if t.existe and t.leitura else ('não existe' if not t.existe else 'sem permissão') }}</td></tr>{% endfor %}
 </table>{% endif %}
{% endif %}

<h2>Senha do admin</h2>
<form method="post" style="max-width:360px"><input type="hidden" name="_csrf" value="{{ csrf() }}"><input type="hidden" name="acao" value="senha">
 <label>Senha atual<input type="password" name="atual" required></label>
 <label>Nova senha (mínimo 10 caracteres)<input type="password" name="nova" required minlength="10"></label>
 <label>Repita a nova senha<input type="password" name="repete" required minlength="10"></label>
 <button type="submit">Trocar senha</button>
</form>
</body></html>
"""


INICIO_ADMIN = """
<!doctype html><html lang="pt-br"><head><meta charset="utf-8"><title>Admin – Viva o SUS</title>
<link rel="icon" type="image/png" href="/static/favicon.png">
<style>
 body{font-family:Arial,sans-serif;background:#f5f7fa;color:#1b1b1b;margin:0}
 .topo{max-width:860px;margin:50px auto 0;text-align:center} .topo img{width:360px;max-width:80%}
 .topo p{color:#5b6675;font-size:14px} .topo a{color:#4a80c4}
 .opcoes{max-width:860px;margin:24px auto;display:grid;grid-template-columns:1fr 1fr;gap:20px;padding:0 16px}
 .op{display:block;background:#fff;border:1px solid #dce3ec;border-radius:12px;padding:34px 28px;text-decoration:none;color:#1e3a5c}
 .op:hover{border-color:#4a80c4;background:#f7faff} .op .ic{font-size:44px;line-height:1}
 .op h2{margin:14px 0 8px;font-size:21px} .op span{color:#5b6675;font-size:14px;line-height:1.5}
 .gratis{max-width:828px;margin:10px auto 40px;padding:10px 14px;border:1px solid #cfe3d3;background:#eef8f0;color:#1f5130;border-radius:6px;font-size:12px}
 @media(max-width:640px){.opcoes{grid-template-columns:1fr}}
</style></head><body>
<div class="topo"><img src="/static/logo.png" alt="Viva o SUS">
<p>Você entrou como <b>admin</b>. O que deseja fazer? · <a href="/sair">Sair</a></p></div>
<div class="opcoes">
 <a class="op" href="/admin/configuracoes"><div class="ic" aria-hidden="true">&#9881;</div><h2>Configurações do sistema</h2>
  <span>Integração com o e-SUS APS (Sistemas Externos), chave de assinatura, endereços, formas de entrada,
  tempo da sessão, teste do banco de dados e senha do admin.</span></a>
 <a class="op" href="/"><div class="ic" aria-hidden="true">&#128203;</div><h2>Relatório de busca ativa</h2>
  <span>Lista de todas as equipes com as doses pendentes, doses que não valem para o PNI e o C2 e doses sem a
  anterior. Para o admin, as crianças aparecem só pelo código.</span></a>
</div>
<div class="gratis">{{ gratuito }}</div>
</body></html>
"""


@app.route('/admin')
@so_admin
def inicio_admin():
    return render_template_string(INICIO_ADMIN)


@app.route('/admin/configuracoes', methods=['GET', 'POST'])
@so_admin
def tela_configuracoes():
    global CFG
    msg, erro, banco = None, False, None
    acao = request.form.get('acao') if request.method == 'POST' else None
    if acao == 'salvar':
        f = request.form
        novo = dict(CFG)
        for campo in ('endereco_publico', 'endereco_esus'):
            v = f.get(campo, '').strip().rstrip('/')
            if v and not origem(v):
                msg, erro = f'Endereço inválido: {v}. Use o formato https://servidor', True
            novo[campo] = v
        if f.get('chave_assinatura', '').strip():
            novo['chave_assinatura'] = f['chave_assinatura'].strip()
        for campo, (mn, mx) in {'janela_minutos': (1, 120), 'sessao_minutos': (5, 240)}.items():
            try:
                novo[campo] = min(mx, max(mn, int(f.get(campo, CFG[campo]))))
            except ValueError:
                pass
        for campo in ('entrada_esus', 'login_senha', 'modo_iframe'):
            novo[campo] = campo in f
        if novo['modo_iframe'] and not (novo['endereco_esus'].startswith('https://') and novo['endereco_publico'].startswith('https://')):
            msg, erro = 'O modo iFrame exige os dois endereços com https://.', True
        if not erro:
            mudou = [k for k in novo if novo[k] != CFG[k]]     # só os nomes; a chave nunca vai para o log
            configuracoes.salvar(novo)
            CFG = novo
            aplicar_configuracoes(CFG)
            registrar('configurações alteradas: ' + (', '.join(mudou) or 'nenhuma'))
            msg = 'Configurações salvas.'
    elif acao == 'banco':
        from verificar_banco import verificar
        try:
            banco = com_banco(verificar)
        except Exception as exc:
            banco = {'erro': type(exc).__name__}
        registrar('teste do banco')
    elif acao == 'senha':
        f = request.form
        if not entrar_admin(f.get('atual', '')):
            msg, erro = 'Senha atual incorreta.', True
        elif len(f.get('nova', '')) < 10 or f.get('nova') != f.get('repete'):
            msg, erro = 'A nova senha precisa ter 10 caracteres ou mais e ser igual nos dois campos.', True
        else:
            with open(ARQ_USUARIOS, 'w', encoding='utf-8') as arq:
                json.dump({ADMIN: {'hash': generate_password_hash(f['nova'])}}, arq, ensure_ascii=False, indent=1)
            registrar('senha do admin trocada')
            msg = 'Senha do admin trocada.'
    base = CFG['endereco_publico'] or request.host_url.rstrip('/')
    url_cadastro = f'{base}/esus?documento-profissional=[documentoProfissional]'
    return render_template_string(CONFIG, c=CFG, msg=msg, erro=erro, banco=banco, url_cadastro=url_cadastro)


PAGINA = r"""
<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Busca ativa vacinal qualificada – Viva o SUS</title>
<link rel="icon" type="image/png" href="{{ url_for('static', filename='favicon.png') }}">
<style>
 :root{--navy:#1e3a5c;--azul:#4a80c4;--borda:#dfe5ec;--cinza:#5b6675;--fundo:#f5f7fa}
 *{box-sizing:border-box} [hidden]{display:none!important} body{font-family:Arial,sans-serif;margin:0;color:#1b1b1b;background:#fff}
 header{display:flex;align-items:center;gap:14px;padding:14px 24px;border-bottom:1px solid var(--borda)}
 header img{height:52px} header h1{font-size:19px;margin:0;color:var(--navy)}
 header .sub{font-size:12px;color:var(--cinza);margin-top:3px} header .sub a{color:var(--azul)}
 .info{margin-left:auto;width:38px;height:38px;border-radius:50%;border:1.5px solid var(--azul);background:#fff;
   color:var(--azul);font:bold 18px Georgia,serif;cursor:pointer} .info:hover{background:#eaf2fc}
 main{padding:16px 24px 40px}
 .filtros{display:flex;flex-wrap:wrap;align-items:center;gap:10px 18px;background:var(--fundo);border:1px solid var(--borda);
   border-radius:8px;padding:10px 14px;font-size:13px}
 .filtros select,.filtros input{padding:5px 6px;border:1px solid #c5ced9;border-radius:4px;font-size:13px}
 .filtros input[type=number]{width:60px}
 .pdf{margin-left:auto;background:var(--navy);color:#fff;text-decoration:none;border-radius:5px;padding:7px 14px;font-weight:bold}
 .pdf:hover{background:var(--azul)}
 .st{border:1px solid transparent;border-radius:14px;padding:4px 10px;font-size:12px;cursor:pointer;opacity:.35}
 .st[aria-pressed=true]{opacity:1} .st:focus-visible{outline:2px solid var(--azul)}
 .a{background:#fde8e8;color:#9b1c1c} .d{background:#fdf1d7;color:#7a4b00} .h{background:#eceff3;color:#3f4a57}
 .v{background:#e8eefb;color:#1e3a8a} .s{background:#efe9fb;color:#4b2a8a}
 .resumo{font-size:12px;color:var(--cinza);margin:10px 2px}
 h2{font-size:15px;color:var(--navy);margin:26px 0 6px}
 table{border-collapse:collapse;width:100%;font-size:13px}
 th{background:#f2f4f7;text-align:left;font-weight:bold;padding:7px 8px;border-bottom:1px solid var(--borda)}
 td{padding:8px;border-bottom:1px solid #edf0f3;vertical-align:top} tr:hover td{background:#fafbfd}
 .nome{font-weight:bold} .m{color:var(--cinza);font-size:12px;margin-top:2px}
 .c{display:inline-block;border-radius:5px;padding:2px 7px;font-size:12px;margin:0 4px 4px 0}
 .vazio{color:var(--cinza);font-size:13px;padding:10px 2px}
 .aviso{background:#fff7e6;border:1px solid #f3d9a4;color:#7a4b00;border-radius:6px;padding:8px 12px;font-size:13px;margin-bottom:10px}
 .nota{color:var(--cinza);font-size:12px;margin-top:22px;line-height:1.5}
 .gratis{margin-top:18px;padding:10px 14px;border:1px solid #cfe3d3;background:#eef8f0;color:#1f5130;border-radius:6px;font-size:12px}
 #modal{display:none;position:fixed;inset:0;background:rgba(20,30,45,.45);z-index:10;overflow:auto;padding:30px 16px}
 #modal .caixa{background:#fff;max-width:980px;margin:0 auto;border-radius:10px;padding:22px 26px}
 #modal h3{margin:0 0 4px;color:var(--navy);font-size:18px} #modal h4{color:var(--navy);margin:22px 0 8px;font-size:14px}
 .fechar{float:right;border:0;background:none;font-size:26px;cursor:pointer;color:var(--cinza)}
 .passos{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:10px}
 .passo{border:1px solid var(--borda);border-radius:8px;padding:10px 12px;font-size:13px;line-height:1.45}
 .passo b{display:block;color:var(--navy);margin-bottom:4px} .passo .n{display:inline-block;width:22px;height:22px;border-radius:50%;
   background:var(--azul);color:#fff;text-align:center;line-height:22px;font-size:12px;margin-right:6px}
 .linha{display:flex;flex-wrap:wrap;align-items:center;gap:6px;font-size:13px;margin:6px 0}
 .seta{color:var(--cinza)}
</style></head><body>
<header>
 <img src="{{ url_for('static', filename='icone.png') }}" alt="Viva o SUS">
 <div><h1>Busca ativa vacinal qualificada - Crianças menores de 2 anos</h1>
  <div class="sub">{{ usuario }}{% if forma %} (entrada: {{ forma }}){% endif %} · Data de referência: {{ data }} ·
   {% if admin %}<a href="/admin">Início</a> · <a href="/admin/configuracoes">Configurações</a> · {% endif %}<a href="/sair">Sair</a></div></div>
 <button class="info" id="abrir" title="Como o painel decide a situação de cada dose" aria-label="Regras de equivalência de doses">i</button>
</header>
<main>
{% if aviso %}<div class="aviso">{{ aviso }}</div>{% endif %}
<div class="filtros">
 <span>Equipe:
 {% if equipes|length > 1 %}<form style="display:inline"><select name="equipe" onchange="this.form.submit()">
  <option value="">{{ 'Todas' if admin else 'Todas as minhas equipes' }}</option>
  {% for e in equipes %}<option {% if e==equipe %}selected{% endif %}>{{ e }}</option>{% endfor %}
 </select></form>{% else %}<b>{{ equipes[0] if equipes else '—' }}</b>{% endif %}</span>
 <span>Situação:
  <button class="st a" data-st="atraso" aria-pressed="true">Em atraso</button>
  <button class="st d" data-st="dia" aria-pressed="true">Em dia · prob. de atraso</button>
  <button class="st h" data-st="caderneta" aria-pressed="true">Conferir caderneta</button></span>
 <span>Microárea: <select id="micro"><option value="*">Todas</option>
  {% for m in micros %}<option value="{{ m }}">{{ 'FA (fora de área)' if m=='FA' else (m or 'Não informada') }}</option>{% endfor %}</select></span>
 <span>Idade entre <input type="number" id="imin" min="0" max="23" value="0"> e
  <input type="number" id="imax" min="0" max="23" value="23"> meses</span>
 {% if not admin %}<a class="pdf" id="pdf" href="/relatorio.pdf" data-equipe="{{ equipe }}">Gerar PDF</a>{% endif %}
</div>
<p class="resumo" id="resumo"></p>

<h2>Doses pendentes após aplicar as equivalências do PNI</h2>
<table id="tpend"><tr><th style="width:27%">Criança</th><th style="width:13%">Idade</th>{% if ident %}<th style="width:20%">Mãe / pai</th>{% endif %}<th>Doses pendentes</th></tr>
{% for c in pend %}<tr data-idade="{{ c.meses }}" data-micro="{{ c.micro }}">
 <td>{% if ident %}<div class="nome">{{ c.nome or 'Nome não encontrado' }}</div><div class="m">cód. {{ c.id }} · {{ c.equipe }} · <b>{{ c.micro_txt }}</b></div>
     {% else %}<div class="nome">Cód. {{ c.id }}</div><div class="m">{{ c.equipe }} · <b>{{ c.micro_txt }}</b></div>{% endif %}</td>
 <td>{{ c.idade_txt }}<div class="m">{{ c.meses }} meses</div></td>
 {% if ident %}<td>{{ c.mae or 'Mãe não informada' }}<div class="m">{{ c.pai or 'Pai não informado' }}</div></td>{% endif %}
 <td>{% for d in c.doses %}<span class="c {{ {'atraso':'a','dia':'d','caderneta':'h'}[d.st] }}" data-st="{{ d.st }}">{{ d.dose }}{% if d.st=='dia' and d.prob is not none %} · {{ '%.0f'|format(d.prob*100) }}%{% endif %}{% if d.st=='caderneta' %} · não aplicar, transcrever{% endif %}</span>{% endfor %}</td>
</tr>{% endfor %}
</table>
<p class="vazio" id="vpend" hidden>Nenhuma criança com esses filtros.</p>

<h2>Doses registradas que não valem para a cobertura do PNI e o C2</h2>
<table id="tinv"><tr><th style="width:27%">Criança</th><th style="width:13%">Idade</th>{% if ident %}<th style="width:20%">Mãe / pai</th>{% endif %}<th>Doses e motivo</th></tr>
{% for c in inv %}<tr data-idade="{{ c.meses }}" data-micro="{{ c.micro }}">
 <td>{% if ident %}<div class="nome">{{ c.nome or 'Nome não encontrado' }}</div><div class="m">cód. {{ c.id }} · {{ c.equipe }} · <b>{{ c.micro_txt }}</b></div>
     {% else %}<div class="nome">Cód. {{ c.id }}</div><div class="m">{{ c.equipe }} · <b>{{ c.micro_txt }}</b></div>{% endif %}</td>
 <td>{{ c.idade_txt }}<div class="m">{{ c.meses }} meses</div></td>
 {% if ident %}<td>{{ c.mae or 'Mãe não informada' }}<div class="m">{{ c.pai or 'Pai não informado' }}</div></td>{% endif %}
 <td>{% for d in c.doses %}<span class="c v">{{ d.dose }} · {{ d.texto }}</span>{% endfor %}</td></tr>{% endfor %}
</table>
<p class="vazio" id="vinv" hidden>Nenhuma criança com esses filtros.</p>

<h2>Doses registradas sem a dose anterior do esquema – conferir caderneta</h2>
<table id="tsem"><tr><th style="width:27%">Criança</th><th style="width:13%">Idade</th>{% if ident %}<th style="width:20%">Mãe / pai</th>{% endif %}<th>Dose registrada (dose anterior sem registro)</th></tr>
{% for c in sem %}<tr data-idade="{{ c.meses }}" data-micro="{{ c.micro }}">
 <td>{% if ident %}<div class="nome">{{ c.nome or 'Nome não encontrado' }}</div><div class="m">cód. {{ c.id }} · {{ c.equipe }} · <b>{{ c.micro_txt }}</b></div>
     {% else %}<div class="nome">Cód. {{ c.id }}</div><div class="m">{{ c.equipe }} · <b>{{ c.micro_txt }}</b></div>{% endif %}</td>
 <td>{{ c.idade_txt }}<div class="m">{{ c.meses }} meses</div></td>
 {% if ident %}<td>{{ c.mae or 'Mãe não informada' }}<div class="m">{{ c.pai or 'Pai não informado' }}</div></td>{% endif %}
 <td>{% for d in c.doses %}<span class="c s">{{ d.dose }} (falta {{ d.texto }})</span>{% endfor %}</td></tr>{% endfor %}
</table>
<p class="vazio" id="vsem" hidden>Nenhuma criança com esses filtros.</p>

<p class="nota">A probabilidade de atraso é estimada pelo modelo só para doses que acabaram de ficar devidas (“em dia”):
quanto maior, mais cedo a família deve ser procurada. Crianças sem registro de BCG ou de Hepatite B podem ter a dose
registrada no SIPNI ou ainda não transcrita: confira a caderneta antes da visita. A Hepatite B ao nascer não pode ser
aplicada após 30 dias de vida, mas, se tiver sido aplicada, deve ser transcrita.</p>
<footer class="gratis">{{ gratuito }}</footer>
</main>

<div id="modal" role="dialog" aria-modal="true" aria-labelledby="titulo-regras"><div class="caixa">
 <button class="fechar" id="fechar" aria-label="Fechar">×</button>
 <h3 id="titulo-regras">Como o painel decide a situação de cada dose</h3>
 <p class="m">Regras do Programa Nacional de Imunizações aplicadas pelo motor de equivalências (Dataset D).</p>
 <h4>Passo a passo</h4>
 <div class="passos">
  <div class="passo"><b><span class="n">1</span>A dose já foi feita?</b>Conta como feita se houver registro da dose do
   calendário <i>ou de qualquer vacina equivalente</i>. Ex.: a Hexavalente D1 vale como Pentavalente D1 e como VIP D1.</div>
  <div class="passo"><b><span class="n">2</span>Já está na idade?</b>Sem registro e antes da idade indicada, a dose ainda
   não aparece. Ex.: a Febre Amarela só entra aos 9 meses.</div>
  <div class="passo"><b><span class="n">3</span>Em dia ou em atraso?</b><span class="c d">Em dia</span> no primeiro mês
   depois da idade indicada; <span class="c a">Em atraso</span> a partir de 1 mês depois dela.</div>
  <div class="passo"><b><span class="n">4</span>A dose feita vale para o PNI e o C2?</b>Só se foi aplicada na idade
   permitida e, quando exigido, 30 dias ou mais depois da dose anterior. Senão, aparece na lista de doses que não valem.</div>
  <div class="passo"><b><span class="n">5</span>Hepatite B ao nascer</b>Não pode ser aplicada depois de 30 dias de vida.
   Sem registro, <span class="c h">confira a caderneta</span> e transcreva se ela foi feita.</div>
 </div>
 <h4>Exemplo</h4>
 <div class="linha"><span class="c v">Criança de 5 meses</span><span class="seta">→</span>
  <span>registro de Hexavalente D1 e D2</span><span class="seta">→</span>
  <span class="c h">Pentavalente D1 e D2, VIP D1 e D2: feitas</span><span class="seta">→</span>
  <span class="c d">Meningo C D2 (5 meses): em dia</span></div>
 <h4>Doses do calendário e o que vale no lugar de cada uma</h4>
 <table><tr><th>Dose do calendário</th><th>Idade indicada</th><th>Também vale (equivalentes)</th><th>Vale para PNI e C2 se aplicada</th><th>30 dias após</th></tr>
 {% for r in regras %}<tr><td><b>{{ r.dose }}</b></td><td>{{ r.idade }}</td>
  <td>{% for e in r.equivalentes %}<span class="c v">{{ e }}</span>{% else %}<span class="m">—</span>{% endfor %}</td>
  <td>{{ r.validade }}</td><td>{{ r.intervalo or '—' }}</td></tr>{% endfor %}
 </table>
</div></div>

<script>
(function(){
 var bt=document.querySelectorAll('.st'), imin=document.getElementById('imin'), imax=document.getElementById('imax'), micro=document.getElementById('micro');
 function mOk(tr){return micro.value==='*'||tr.dataset.micro===micro.value}
 function ativos(){var a={};bt.forEach(function(b){a[b.dataset.st]=b.getAttribute('aria-pressed')==='true'});return a}
 function aplicar(){
  var a=ativos(), lo=parseInt(imin.value||0,10), hi=parseInt(imax.value||23,10), np=0, nd=0;
  if(lo>hi){var t=lo;lo=hi;hi=t}
  document.querySelectorAll('#tpend tr[data-idade]').forEach(function(tr){
   var idade=parseInt(tr.dataset.idade,10), vis=0;
   tr.querySelectorAll('.c[data-st]').forEach(function(c){var on=a[c.dataset.st];c.hidden=!on;if(on)vis++});
   var mostra=vis>0&&idade>=lo&&idade<=hi&&mOk(tr); tr.hidden=!mostra; if(mostra){np++;nd+=vis}});
  document.getElementById('vpend').hidden=np>0;
  ['tinv','tsem'].forEach(function(id){var n=0;
   document.querySelectorAll('#'+id+' tr[data-idade]').forEach(function(tr){
    var i=parseInt(tr.dataset.idade,10), m=i>=lo&&i<=hi&&mOk(tr); tr.hidden=!m; if(m)n++});
   document.getElementById('v'+id.slice(1)).hidden=n>0});
  var pdf=document.getElementById('pdf');
  if(pdf){var st=Object.keys(a).filter(function(k){return a[k]});
   pdf.href='/relatorio.pdf?'+new URLSearchParams({equipe:pdf.dataset.equipe,st:st.join(','),imin:lo,imax:hi,micro:micro.value}).toString()}
  document.getElementById('resumo').textContent=np+(np==1?' criança':' crianças')+' e '+nd+(nd==1?' dose pendente':' doses pendentes')+' com os filtros atuais';
 }
 bt.forEach(function(b){b.addEventListener('click',function(){
  b.setAttribute('aria-pressed',b.getAttribute('aria-pressed')==='true'?'false':'true');aplicar()})});
 [imin,imax].forEach(function(i){i.addEventListener('input',aplicar)});
 micro.addEventListener('change',aplicar);
 var modal=document.getElementById('modal');
 document.getElementById('abrir').addEventListener('click',function(){modal.style.display='block'});
 document.getElementById('fechar').addEventListener('click',function(){modal.style.display='none'});
 modal.addEventListener('click',function(e){if(e.target===modal)modal.style.display='none'});
 document.addEventListener('keydown',function(e){if(e.key==='Escape')modal.style.display='none'});
 aplicar();
})();
</script>
</body></html>
"""


def idade_texto(meses: int) -> str:
    anos, m = divmod(int(meses), 12)
    if anos == 0:
        return f"{m} {'mês' if m == 1 else 'meses'}"
    t = f"{anos} {'ano' if anos == 1 else 'anos'}"
    return t if m == 0 else f"{t} e {m} {'mês' if m == 1 else 'meses'}"


def agrupar(df: pd.DataFrame, itens, ident: dict | None) -> list[dict]:
    """Uma linha por criança, com a lista de doses (itens(linha) -> dict da dose)."""
    grupos = []
    for cid, g in df.groupby('co_seq_cidadao', sort=False):
        p = (ident or {}).get(int(cid), {})
        meses = int(g['idade_meses'].iloc[0])
        mi = g['microarea'].iloc[0] if 'microarea' in g.columns else None
        mi = None if mi is None or (isinstance(mi, float) and pd.isna(mi)) else str(mi).strip()
        grupos.append(dict(id=int(cid), equipe=g['equipe'].iloc[0], meses=meses, idade_txt=idade_texto(meses),
                           micro=mi or '', micro_txt=('FA' if mi == 'FA' else (f'Microárea {mi}' if mi else 'Microárea não informada')),
                           nome=p.get('nome'), mae=p.get('mae'), pai=p.get('pai'),
                           doses=[itens(r) for r in g.itertuples()]))
    return grupos


def dose_pendente(r) -> dict:
    if r.dose.startswith('Hepatite B'):
        st = 'caderneta'
    else:
        st = 'atraso' if r.situacao_vacinal_real == 'Apta em atraso' else 'dia'
    prob = None if r.prob_atraso is None or pd.isna(r.prob_atraso) else float(r.prob_atraso)
    return dict(dose=r.dose, st=st, prob=prob)


def ordenar_pendencias(grupos: list[dict]) -> list[dict]:
    """Primeiro quem tem dose em atraso; depois a maior probabilidade de atraso; Hepatite B só por último."""
    def chave(c):
        sts = [d['st'] for d in c['doses']]
        probs = [d['prob'] or 0 for d in c['doses'] if d['st'] == 'dia']
        nivel = 0 if 'atraso' in sts else (1 if 'dia' in sts else 2)
        return (nivel, -max(probs or [0]), -sts.count('atraso'), c['id'])
    ordem = {'atraso': 0, 'dia': 1, 'caderneta': 2}
    for c in grupos:
        c['doses'].sort(key=lambda d: (ordem[d['st']], -(d['prob'] or 0)))
    return sorted(grupos, key=chave)


STATUS = {'atraso': 'Em atraso', 'dia': 'Em dia', 'caderneta': 'Conferir caderneta'}


def dados_tela(pedida: str) -> dict:
    """Tudo o que a tela e o PDF mostram, já filtrado pelas equipes liberadas ao usuário."""
    data_ref = data_referencia()
    pend, inv, sem = processar(data_ref)
    filtro, rotulo = equipes_filtradas(pedida)
    pend, inv, sem = (filtrar(x, filtro) for x in (pend, inv, sem))
    admin = session.get('equipes') == 'TODAS'
    ident, aviso = None, None
    if not admin:                                  # nomes só para profissional autenticado pelo e-SUS APS
        ids = set(pend['co_seq_cidadao']) | set(inv['co_seq_cidadao']) | set(sem['co_seq_cidadao'])
        try:
            ident = com_banco(nomes_criancas, ids)
        except Exception as exc:
            registrar(f'erro ao buscar nomes: {type(exc).__name__}')
            ident, aviso = {}, 'Não foi possível buscar os nomes no e-SUS APS agora; a lista mostra só os códigos.'
    equipes = (sorted(processar(data_ref)[0]['equipe'].dropna().unique()) if admin
               else list(session['equipes']))
    return dict(data_ref=data_ref, admin=admin, ident=ident, aviso=aviso, rotulo=rotulo, equipes=equipes,
                equipe=pedida if filtro and len(filtro) == 1 and pedida else '',
                pend=ordenar_pendencias(agrupar(pend, dose_pendente, ident)),
                inv=agrupar(inv, lambda r: dict(dose=r.dose, texto=r.motivo.lower()), ident),
                sem=agrupar(sem, lambda r: dict(dose=r.dose, texto=r.dose_anterior), ident))


def ordem_micro(v: str):
    return (v == '', v == 'FA', int(v) if v.isdigit() else 0, v)


def microareas(d: dict) -> list:
    return sorted({c['micro'] for k in ('pend', 'inv', 'sem') for c in d[k]}, key=ordem_micro)


def aplicar_filtros(d: dict, situacoes: set, imin: int, imax: int, micro: str = '*') -> dict:
    """Os mesmos filtros da tela (situação, idade em meses e microárea), para o PDF."""
    if imin > imax:
        imin, imax = imax, imin
    na_idade = lambda c: imin <= c['meses'] <= imax and (micro == '*' or c['micro'] == micro)
    pend = []
    for c in d['pend']:
        doses = [x for x in c['doses'] if x['st'] in situacoes]
        if doses and na_idade(c):
            pend.append(dict(c, doses=doses))
    return dict(d, pend=pend, inv=[c for c in d['inv'] if na_idade(c)], sem=[c for c in d['sem'] if na_idade(c)])


@app.route('/')
@login_obrigatorio
def painel():
    d = dados_tela(request.args.get('equipe', ''))
    registrar(f"painel equipe={d['rotulo']}")
    return render_template_string(PAGINA, data=d['data_ref'].strftime('%d/%m/%Y'), equipes=d['equipes'],
                                  equipe=d['equipe'], usuario=session['usuario'], admin=d['admin'],
                                  forma=session.get('forma', ''), ident=d['ident'] is not None, aviso=d['aviso'],
                                  regras=regras_tela(), pend=d['pend'], inv=d['inv'], sem=d['sem'],
                                  micros=microareas(d))


@app.route('/relatorio.pdf')
@login_obrigatorio
def relatorio():
    """PDF com o que a tela mostra, nos filtros aplicados. O admin não gera PDF."""
    if session.get('equipes') == 'TODAS':
        abort(403)
    a = request.args
    situacoes = {x for x in a.get('st', 'atraso,dia,caderneta').split(',') if x in STATUS}
    try:
        imin, imax = int(a.get('imin', 0)), int(a.get('imax', 23))
    except ValueError:
        imin, imax = 0, 23
    micro = a.get('micro', '*')
    d = aplicar_filtros(dados_tela(a.get('equipe', '')), situacoes, imin, imax, micro)
    partes = []
    if d['equipe']:
        partes.append(f"equipe {d['equipe']}")
    if situacoes != set(STATUS):
        partes.append('situação ' + ', '.join(STATUS[k] for k in STATUS if k in situacoes) if situacoes
                      else 'nenhuma situação marcada')
    if micro != '*':
        partes.append('fora de área (FA)' if micro == 'FA' else (f'microárea {micro}' if micro else 'microárea não informada'))
    if (min(imin, imax), max(imin, imax)) != (0, 23):
        partes.append(f'idade entre {min(imin, imax)} e {max(imin, imax)} meses')
    agora = dt.datetime.now()
    quem = f"{session.get('nome') or 'Profissional'} ({session['usuario']})"
    equipe_txt = d['equipe'] or ', '.join(d['equipes'])
    pdf = relatorio_pdf.gerar(d['pend'], d['inv'], d['sem'], ident=d['ident'] is not None, data_ref=d['data_ref'],
                              equipe=equipe_txt, filtros='; '.join(partes) or 'nenhum (lista completa)',
                              gerado_por=quem, gerado_em=agora)
    registrar(f"pdf gerado equipe={d['rotulo']} filtros={'; '.join(partes) or 'nenhum'} crianças={len(d['pend'])}")
    return app.response_class(pdf, mimetype='application/pdf', headers={
        'Content-Disposition': f'attachment; filename="busca_ativa_{agora:%Y-%m-%d_%H%M}.pdf"'})


@functools.lru_cache(maxsize=1)
def regras_tela():
    return me.regras_para_exibir(ARQ_D)


@app.route('/api/busca-ativa')
@login_obrigatorio
def api():
    pend, inv, sem = processar(data_referencia())
    filtro, rotulo = equipes_filtradas(request.args.get('equipe', ''))
    registrar(f'api equipe={rotulo}')
    pend, inv, sem = (filtrar(x, filtro) for x in (pend, inv, sem))
    cols = ['co_seq_cidadao', 'idade_meses', 'dose', 'situacao_vacinal_real', 'prob_atraso', 'equipe', 'microarea', 'observacao']
    return jsonify(pendencias=pend[cols].to_dict(orient='records'),
                   doses_nao_validas=inv[['co_seq_cidadao', 'dose', 'motivo', 'equipe', 'microarea']].to_dict(orient='records'),
                   doses_sem_anterior=sem[['co_seq_cidadao', 'dose', 'dose_anterior', 'equipe', 'microarea']].to_dict(orient='records'))


if __name__ == '__main__':
    # desenvolvimento; em produção use python servidor.py (waitress)
    app.run(host=os.environ.get('HOST', '127.0.0.1'), port=int(os.environ.get('PORT', 5000)))

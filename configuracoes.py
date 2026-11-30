"""
Configurações do painel que o admin altera pela tela Configurações (arquivo configuracoes.json).
O arquivo fica só no servidor e não deve ser compartilhado (guarda a chave de assinatura).
"""
import json
import os

ARQ = os.environ.get('VIVA_CONFIG', 'configuracoes.json')

PADRAO = {
    'endereco_publico': '',       # ex.: https://buscaativa.municipio.gov.br (usado na conferência da assinatura)
    'endereco_esus': '',          # ex.: https://esus.municipio.gov.br (único site que pode abrir o painel em iFrame)
    'chave_assinatura': '',       # gerada pelo e-SUS APS no cadastro do sistema externo
    'janela_minutos': 30,         # validade do link assinado
    'entrada_esus': True,         # aceita a entrada direta pelo e-SUS APS (Sistemas Externos)
    'login_senha': True,          # aceita login com CPF e senha do e-SUS APS na tela do painel
    'modo_iframe': False,         # painel aberto dentro do e-SUS APS (exige HTTPS)
    'sessao_minutos': 30,         # tempo sem uso até a sessão expirar
}


def carregar() -> dict:
    cfg = dict(PADRAO)
    try:
        with open(ARQ, encoding='utf-8') as f:
            cfg.update({k: v for k, v in json.load(f).items() if k in PADRAO})
    except FileNotFoundError:
        pass
    return cfg


def salvar(cfg: dict):
    dados = {k: cfg.get(k, v) for k, v in PADRAO.items()}
    tmp = ARQ + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, ARQ)

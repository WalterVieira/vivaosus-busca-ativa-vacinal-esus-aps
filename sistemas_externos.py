"""
Entrada pelo e-SUS APS – funcionalidade "Sistemas Externos" (módulo Integração).

Como funciona (manual "Integração com Sistemas Externos no Prontuário Eletrônico e-SUS APS",
2ª versão, 06/11/2026):
  1. O Administrador da Instalação do e-SUS APS (que precisa estar com HTTPS) cadastra o painel em
     Integração > Sistemas externos, com o local de acesso "menu lateral" e a URL abaixo
     (o e-SUS APS troca [documentoProfissional] pelo CPF do profissional no momento do acesso):
        https://<endereço público do painel>/esus?documento-profissional=[documentoProfissional]
     Só o documento do profissional é pedido: o painel não precisa do CNES nem do cidadão
     (minimização de dados, LGPD art. 6º, III).
  2. No cadastro, o e-SUS APS gera uma CHAVE DE ASSINATURA, que não pode ser recuperada depois.
     O admin do painel a informa na tela Configurações.
  3. A cada acesso, o e-SUS APS acrescenta ao fim da URL:
        &pec_timestamp=<segundos desde 1970>&pec_sign=<HMAC-SHA256 em hexadecimal>
     A assinatura é calculada sobre a URL completa até o pec_timestamp (inclusive).
  4. O painel remove tudo a partir de "&pec_sign=", refaz o HMAC-SHA256 com a mesma chave,
     compara em tempo constante e só aceita se a assinatura conferir e o horário estiver dentro
     da janela (padrão: 30 minutos). Além do que o manual pede, cada assinatura vale uma única vez
     (proteção contra o reaproveitamento de um link copiado).
"""
import hashlib
import hmac
import time

MARCA = '&pec_sign='
_usadas = {}                                       # assinatura -> instante em que expira


def url_assinada(endereco_publico: str, caminho: str, consulta_bruta: str) -> str:
    """Remonta a URL como o e-SUS APS a assinou: endereço público + caminho + consulta original."""
    return endereco_publico.rstrip('/') + caminho + '?' + consulta_bruta


def conferir(url_completa: str, chave: str, janela_s: int = 1800, agora: float | None = None):
    """Devolve (True, '') se a URL veio do e-SUS APS e ainda vale; senão (False, motivo)."""
    if not chave:
        return False, 'chave de assinatura não configurada'
    if MARCA not in url_completa:
        return False, 'URL sem assinatura'
    base, assinatura = url_completa.rsplit(MARCA, 1)
    assinatura = assinatura.split('&', 1)[0].strip().lower()
    esperado = hmac.new(chave.encode('utf-8'), base.encode('utf-8'), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(esperado, assinatura):
        return False, 'assinatura não confere'
    try:
        ts = int(base.rsplit('pec_timestamp=', 1)[1].split('&', 1)[0])
    except (IndexError, ValueError):
        return False, 'URL sem pec_timestamp'
    agora = time.time() if agora is None else agora
    if abs(agora - ts) > janela_s:
        return False, 'link expirado'
    for a, exp in list(_usadas.items()):             # limpa as assinaturas já vencidas
        if exp < agora:
            _usadas.pop(a, None)
    if assinatura in _usadas:
        return False, 'link já utilizado'
    _usadas[assinatura] = ts + janela_s
    return True, ''

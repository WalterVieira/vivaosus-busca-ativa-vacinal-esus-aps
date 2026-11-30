"""
Teste local da entrada pelo e-SUS APS, sem precisar do e-SUS APS com HTTPS.

Gera um link assinado exatamente como o e-SUS APS faz (HMAC-SHA256 da URL até o pec_timestamp,
com a chave de assinatura salva na tela Configurações) e mostra o link para abrir no navegador.

Uso:  py simular_esus.py
  1. Com o painel no ar, entre como admin, abra Configurações e defina:
     endereço público = http://127.0.0.1:5000 e uma chave de assinatura de teste qualquer.
  2. Rode este script, digite o CPF de um profissional e abra o link exibido.
O link vale uma única vez e só dentro da validade configurada.
"""
import getpass
import hashlib
import hmac
import re
import time

import configuracoes

cfg = configuracoes.carregar()
if not cfg['chave_assinatura'] or not cfg['endereco_publico']:
    raise SystemExit('Defina antes, na tela Configurações, o endereço público e a chave de assinatura.')
cpf = re.sub(r'\D', '', getpass.getpass('CPF do profissional (não aparece na tela): '))
base = (f"{cfg['endereco_publico']}/esus?documento-profissional={cpf}"
        f"&pec_timestamp={int(time.time())}")
assinatura = hmac.new(cfg['chave_assinatura'].encode('utf-8'), base.encode('utf-8'), hashlib.sha256).hexdigest()
print('\nAbra este link no navegador (vale uma vez):\n')
print(base + '&pec_sign=' + assinatura)

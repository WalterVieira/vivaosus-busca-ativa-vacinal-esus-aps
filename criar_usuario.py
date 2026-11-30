"""
Cria ou troca a senha do usuário local "admin" do painel (senha guardada apenas como hash).

Uso:  python criar_usuario.py admin

O admin é o único usuário com senha própria do painel: serve à gestão e à manutenção e vê
todas as equipes. Os profissionais NÃO são cadastrados aqui: entram com o CPF e a senha do
e-SUS APS, conferidos no banco do e-SUS APS a cada login (autenticacao_esus.py).
A senha é digitada sem aparecer na tela. O arquivo usuarios.json não deve ser publicado.
"""
import getpass
import json
import os
import sys

from werkzeug.security import generate_password_hash

ARQ = os.environ.get('VIVA_USUARIOS', 'usuarios.json')

if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1].lower() != 'admin':
        sys.exit(__doc__)
    senha = getpass.getpass('Senha do admin (mínimo 10 caracteres): ')
    if len(senha) < 10 or senha != getpass.getpass('Repita a senha: '):
        sys.exit('Senha curta ou diferente na confirmação.')
    with open(ARQ, 'w', encoding='utf-8') as f:          # o arquivo passa a ter só o admin
        json.dump({'admin': {'hash': generate_password_hash(senha)}}, f, ensure_ascii=False, indent=1)
    print('Senha do admin salva (apenas o hash) em', ARQ)

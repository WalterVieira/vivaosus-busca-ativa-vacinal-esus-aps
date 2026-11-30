"""Conexão somente leitura com o banco do e-SUS APS, lendo os dados de config.ini."""
import configparser
from pathlib import Path

import psycopg2

PASTA = Path(__file__).resolve().parent


def conectar():
    cfg = configparser.ConfigParser()
    cfg.read(PASTA / 'config.ini', encoding='utf-8')
    b = cfg['banco']
    con = psycopg2.connect(host=b['host'], port=int(b['port']), dbname=b['dbname'],
                           user=b['user'], password=b.get('password', ''))
    con.set_session(readonly=True, autocommit=True)   # garante que nada é alterado no banco
    return con

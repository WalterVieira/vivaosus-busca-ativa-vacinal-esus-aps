<p align="center"><img src="docs/img/logo.png" alt="Viva o SUS" width="420"></p>

# Busca ativa vacinal qualificada no e-SUS APS – crianças menores de 2 anos

**Solução totalmente gratuita** para municípios que usam o **e-SUS APS** com banco de dados **PostgreSQL**
(testada na versão **9.6**, a padrão da instalação do e-SUS APS).

O relatório de busca ativa vacinal do e-SUS APS não aplica todas as regras de equivalência de doses do
Programa Nacional de Imunizações (PNI): uma criança vacinada com a Hexavalente, por exemplo, pode continuar
aparecendo como pendente de Pentavalente e de VIP. O **Viva o SUS** lê o banco do e-SUS APS (somente leitura),
aplica as equivalências do PNI, aponta as doses que não valem para a cobertura e para o indicador C2 e usa um
modelo de Machine Learning (Regressão Logística) para priorizar as crianças com maior probabilidade de atraso.
O painel abre dentro do próprio e-SUS APS, pela funcionalidade **Sistemas Externos**.

> Projeto acadêmico da disciplina *Data Project: Modeling & Implementation* (Faculdade Impacta, 2026),
> desenvolvido com a metodologia CRISP-DM e validado com dados reais de Livramento/PB.

## O que o painel faz

- **Uma linha por criança**, com equipe, microárea (FA = fora de área), idade e doses pendentes em etiquetas:
  🔴 em atraso · 🟡 em dia, com a probabilidade de atraso · ⚪ Hepatite B ao nascer (conferir caderneta e transcrever).
- **Filtros** por equipe, microárea, situação (clique nas etiquetas) e idade (entre X e Y meses).
- **Doses que não valem** para o PNI e o C2 (fora da idade ou com intervalo menor que 30 dias) e **doses sem a anterior** do esquema.
- **Botão "i"** que explica de forma visual as regras de equivalência, lidas da matriz de regras (Dataset D).
- **PDF** com o que está na tela, com cabeçalho do projeto e, no rodapé, filtros, data, hora e quem gerou.

<p align="center"><img src="docs/img/login_e_painel.png" alt="Login e painel (dados fictícios)" width="900"></p>

## Segurança e LGPD

- **Entrada pelo e-SUS APS** (Sistemas Externos): o e-SUS APS envia o CPF do profissional com assinatura
  **HMAC-SHA256**; o painel confere a assinatura e a validade (30 min) e cada link vale uma única vez.
- **Ou login com CPF e senha do e-SUS APS**, conferidos no próprio banco (PBKDF2); o painel não guarda senhas.
- Cada profissional vê **só as equipes ESF/eAP da sua lotação ativa**; nomes da criança, da mãe e do pai
  aparecem só para ele e **não são gravados**. O **admin** configura o sistema e vê só os códigos.
- Sessão com tempo limite, bloqueio após 5 senhas erradas, proteção CSRF, cabeçalhos de segurança e registro de acesso com CPF mascarado.
- A extração e o modelo trabalham só com dados pseudonimizados, que ficam no servidor do município.

## Instalação (resumo – Windows)

O passo a passo completo, com HTTPS gratuito (Cloudflare Tunnel, Caddy ou Nginx + Certbot) e o cadastro no
e-SUS APS, está no **Apêndice G do relatório final**.

```bat
:: 1. Python 3.11+  (marcar "Add python.exe to PATH" e "py.exe para todos os usuários")
:: 2. Copiar esta pasta para C:\viva_o_sus e instalar as bibliotecas
cd /d C:\viva_o_sus
py -m pip install -r requirements.txt
:: 3. Copiar config.exemplo.ini para config.ini e preencher (usuário esus_leitura, somente leitura)
copy config.exemplo.ini config.ini
:: 4. Conferir permissões, extrair, treinar e criar a senha do admin
py verificar_banco.py
py 02_extracao.py
py treinar_modelo.py
py criar_usuario.py admin
:: 5. Agendar (Prompt de Comando como administrador)
schtasks /create /tn "VivaOSUS-extracao" /tr "C:\viva_o_sus\tarefa_extracao.bat" /sc daily /st 05:30 /ru SYSTEM
schtasks /create /tn "VivaOSUS-treino" /tr "C:\viva_o_sus\tarefa_treino.bat" /sc monthly /d 1 /st 05:45 /ru SYSTEM
schtasks /create /tn "VivaOSUS-painel" /tr "C:\viva_o_sus\tarefa_painel.bat" /sc onstart /ru SYSTEM
schtasks /run /tn "VivaOSUS-painel"
```

Depois: publicar o painel com HTTPS, entrar como **admin** em **Configurações** (endereço público, endereço do
e-SUS APS e chave de assinatura) e cadastrar o painel no e-SUS APS em **Integração > Sistemas externos**,
local de acesso "menu lateral", com a URL mostrada na tela Configurações.

Teste local, sem HTTPS: `py app.py` e `py simular_esus.py`.

## Estrutura

| Arquivo | Função |
|---|---|
| `02_extracao.py`, `conexao.py` | extração diária somente leitura do PostgreSQL do e-SUS APS |
| `motor_equivalencias.py` | motor de regras de equivalência do PNI (lê `dados/Dataset D …xlsx`) |
| `modelo_ml.py`, `treinar_modelo.py` | modelo de priorização (Regressão Logística) e retreino mensal |
| `app.py`, `servidor.py` | painel Flask e servidor de produção (waitress) |
| `autenticacao_esus.py`, `sistemas_externos.py`, `identificacao.py` | login pelo e-SUS APS, assinatura HMAC e nomes só para o profissional |
| `configuracoes.py`, `criar_usuario.py`, `verificar_banco.py` | tela de configurações, senha do admin e conferência de permissões |
| `relatorio_pdf.py` | PDF da busca ativa |
| `tarefa_*.bat` | tarefas do Agendador do Windows |
| `figuras.py`, `viva_o_sus_reproducao.ipynb` | reprodução dos resultados do relatório |

**Nunca publique** `config.ini`, `configuracoes.json`, `usuarios.json`, `acessos.log` nem a pasta
`dados_restritos` (o `.gitignore` já os exclui).

## Equipe

Grupo **Viva o SUS** – Faculdade Impacta de Tecnologia, disciplina *Data Project: Modeling & Implementation*,
prof. Gilberto Alves Pereira: Cristiano Rodrigues de Souza, Danilo Pereira da Silva, Erickson Santos da Silva,
Marcos Cavalcante de Araujo Filho, Raphael Hideki Asuma e Walter Augusto Alcântara Vieira.

## Licença

[GNU Affero General Public License v3.0](LICENSE): uso, cópia e adaptação livres; quem modificar e oferecer o
sistema em rede deve disponibilizar o código das modificações.

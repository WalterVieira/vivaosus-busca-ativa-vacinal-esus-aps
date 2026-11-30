"""
PDF da busca ativa, igual ao que o profissional vê na tela com os filtros aplicados.

Só profissionais autenticados pelo e-SUS APS geram o PDF (o admin não). O cabeçalho traz o logo
do projeto; o rodapé traz os filtros aplicados, a data e a hora da geração, quem gerou e o
número da página. O arquivo é montado na memória e enviado ao navegador: nada fica gravado
no servidor.
"""
import io
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

NAVY, AZUL, CINZA = colors.HexColor('#1e3a5c'), colors.HexColor('#4a80c4'), colors.HexColor('#5b6675')
BORDA, FUNDO = colors.HexColor('#dfe5ec'), colors.HexColor('#f5f7fa')
CHIP = {'atraso': ('#fde8e8', '#9b1c1c'), 'dia': ('#fdf1d7', '#7a4b00'), 'caderneta': ('#eceff3', '#3f4a57'),
        'invalida': ('#e8eefb', '#1e3a8a'), 'sem': ('#efe9fb', '#4b2a8a')}
LOGO = Path(__file__).resolve().parent / 'static' / 'logo_pdf.png'

E = dict(
    txt=ParagraphStyle('txt', fontName='Helvetica', fontSize=8.5, leading=11),
    sub=ParagraphStyle('sub', fontName='Helvetica', fontSize=7.5, leading=9.5, textColor=CINZA),
    nome=ParagraphStyle('nome', fontName='Helvetica-Bold', fontSize=8.5, leading=11),
    chips=ParagraphStyle('chips', fontName='Helvetica', fontSize=7.5, leading=13),
    h2=ParagraphStyle('h2', fontName='Helvetica-Bold', fontSize=11, leading=14, textColor=NAVY, spaceBefore=10, spaceAfter=5),
    th=ParagraphStyle('th', fontName='Helvetica-Bold', fontSize=8, leading=10, textColor=NAVY),
    num=ParagraphStyle('num', fontName='Helvetica-Bold', fontSize=17, leading=20, textColor=NAVY),
    rot=ParagraphStyle('rot', fontName='Helvetica', fontSize=7.5, leading=9, textColor=CINZA),
)


def chip(texto, tipo):
    fundo, cor = CHIP[tipo]
    return f'<font backColor="{fundo}" color="{cor}">&nbsp;{escape(texto)}&nbsp;</font>'


def _crianca(c, ident):
    if ident:
        return [Paragraph(escape(c['nome'] or 'Nome não encontrado'), E['nome']),
                Paragraph(f"cód. {c['id']} · {escape(str(c['equipe']))} · <b>{escape(c.get('micro_txt', ''))}</b>", E['sub'])]
    return [Paragraph(f"Cód. {c['id']}", E['nome']),
            Paragraph(f"{escape(str(c['equipe']))} · <b>{escape(c.get('micro_txt', ''))}</b>", E['sub'])]


def _tabela(grupos, ident, cel_doses, titulo_doses):
    cab = ['Criança', 'Idade'] + (['Mãe / pai'] if ident else []) + [titulo_doses]
    linhas = [[Paragraph(x, E['th']) for x in cab]]
    for c in grupos:
        linha = [_crianca(c, ident),
                 [Paragraph(c['idade_txt'], E['txt']), Paragraph(f"{c['meses']} meses", E['sub'])]]
        if ident:
            linha.append([Paragraph(escape(c['mae'] or 'Mãe não informada'), E['txt']),
                          Paragraph(escape(c['pai'] or 'Pai não informado'), E['sub'])])
        linha.append(Paragraph(' '.join(cel_doses(d) for d in c['doses']), E['chips']))
        linhas.append(linha)
    larg = [6.3 * cm, 3.0 * cm] + ([5.0 * cm] if ident else []) + [None]
    total = landscape(A4)[0] - 3 * cm
    larg[-1] = total - sum(x for x in larg[:-1])
    t = Table(linhas, colWidths=larg, repeatRows=1)
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#eef2f7')),
        ('LINEBELOW', (0, 0), (-1, 0), 0.8, AZUL),
        ('LINEBELOW', (0, 1), (-1, -1), 0.4, BORDA),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#fafbfd')]),
    ]))
    return t


def _cartoes(itens):
    cel = [[Paragraph(str(n), E['num']), Paragraph(r, E['rot'])] for n, r in itens]
    t = Table([cel], colWidths=[(landscape(A4)[0] - 3 * cm) / len(itens)] * len(itens))
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), FUNDO), ('BOX', (0, 0), (-1, -1), 0.5, BORDA),
                           ('LINEAFTER', (0, 0), (-2, -1), 0.5, BORDA), ('LEFTPADDING', (0, 0), (-1, -1), 10),
                           ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))
    return t


def gerar(pend, inv, sem, *, ident, data_ref, equipe, filtros, gerado_por, gerado_em) -> bytes:
    """pend/inv/sem: listas de crianças agrupadas (como na tela), já com os filtros aplicados."""
    W, H = landscape(A4)
    rodape = [f'Filtros aplicados: {filtros}',
              f'Gerado em {gerado_em:%d/%m/%Y às %H:%M} por {gerado_por}',
              'Documento com dados pessoais de saúde: uso restrito à busca ativa vacinal da equipe (LGPD, Lei nº 13.709/2018).']

    class Paginas(rl_canvas.Canvas):                # "Página X de Y" exige saber o total antes
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self._estados = []

        def showPage(self):
            self._estados.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._estados)
            for st in self._estados:
                self.__dict__.update(st)
                self._moldura(total)
                super().showPage()
            super().save()

        def _moldura(self, total):
            if LOGO.exists():
                self.drawImage(str(LOGO), 1.5 * cm, H - 2.15 * cm, height=1.45 * cm, width=4.47 * cm,
                               preserveAspectRatio=True, mask='auto')
            self.setFillColor(NAVY); self.setFont('Helvetica-Bold', 13)
            self.drawRightString(W - 1.5 * cm, H - 1.2 * cm, 'Busca ativa vacinal qualificada')
            self.setFillColor(CINZA); self.setFont('Helvetica', 9)
            self.drawRightString(W - 1.5 * cm, H - 1.68 * cm, 'Crianças menores de 2 anos · '
                                 f'data de referência {data_ref:%d/%m/%Y}')
            self.setStrokeColor(AZUL); self.setLineWidth(1.2); self.line(1.5 * cm, H - 2.4 * cm, W - 1.5 * cm, H - 2.4 * cm)
            self.setStrokeColor(BORDA); self.setLineWidth(0.6); self.line(1.5 * cm, 1.75 * cm, W - 1.5 * cm, 1.75 * cm)
            self.setFillColor(CINZA); self.setFont('Helvetica', 7.5)
            for i, t in enumerate(rodape):
                self.drawString(1.5 * cm, 1.4 * cm - i * 0.34 * cm, t)
            self.setFont('Helvetica-Bold', 8)
            self.drawRightString(W - 1.5 * cm, 1.4 * cm, f'Página {self._pageNumber} de {total}')

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=(W, H), leftMargin=1.5 * cm, rightMargin=1.5 * cm,
                            topMargin=2.8 * cm, bottomMargin=2.2 * cm, title='Busca ativa vacinal qualificada',
                            author='Viva o SUS', subject=f'Equipe: {equipe}')
    sts = [d['st'] for c in pend for d in c['doses']]
    hist = [Paragraph(f'<b>Equipe:</b> {escape(equipe)}', E['txt']), Spacer(1, 6),
            _cartoes([(len(pend), 'crianças com dose pendente'), (sts.count('atraso'), 'doses em atraso'),
                      (sts.count('dia'), 'doses em dia (com probabilidade)'),
                      (sts.count('caderneta'), 'Hepatite B: conferir caderneta')]),
            Paragraph('Doses pendentes após aplicar as equivalências do PNI', E['h2'])]

    def cel_pend(d):
        t = d['dose'] + (f" · {d['prob'] * 100:.0f}%" if d['st'] == 'dia' and d['prob'] is not None else '')
        t += ' · não aplicar, transcrever' if d['st'] == 'caderneta' else ''
        return chip(t, d['st'])
    hist.append(_tabela(pend, ident, cel_pend, 'Doses pendentes') if pend
                else Paragraph('Nenhuma criança com esses filtros.', E['sub']))
    hist.append(Paragraph('Doses registradas que não valem para a cobertura do PNI e o C2', E['h2']))
    hist.append(_tabela(inv, ident, lambda d: chip(f"{d['dose']} · {d['texto']}", 'invalida'), 'Doses e motivo') if inv
                else Paragraph('Nenhuma criança com esses filtros.', E['sub']))
    hist.append(Paragraph('Doses registradas sem a dose anterior do esquema – conferir caderneta', E['h2']))
    hist.append(_tabela(sem, ident, lambda d: chip(f"{d['dose']} (falta {d['texto']})", 'sem'),
                        'Dose registrada (dose anterior sem registro)') if sem
                else Paragraph('Nenhuma criança com esses filtros.', E['sub']))
    hist += [Spacer(1, 10), Paragraph(
        'Legenda: ' + chip('Em atraso', 'atraso') + ' ' + chip('Em dia · probabilidade de atraso', 'dia') + ' ' +
        chip('Conferir caderneta', 'caderneta') + '. A probabilidade de atraso é estimada pelo modelo só para doses que '
        'acabaram de ficar devidas; quanto maior, mais cedo a família deve ser procurada.', E['chips']),
        Spacer(1, 6), Paragraph('Projeto Viva o SUS: solução totalmente gratuita para municípios que usam o e-SUS APS com '
                                'banco de dados PostgreSQL (testada na versão 9.6, a padrão da instalação do e-SUS APS).',
                                E['sub'])]
    doc.build(hist, canvasmaker=Paginas)
    return buf.getvalue()

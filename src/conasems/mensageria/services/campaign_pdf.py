"""Relatório executivo de uma campanha consolidada, gerado em memória.

Recebe o mesmo snapshot de collection_analytics.report que a interface.
Não consulta a Meta, não grava dados e não recebe informações pessoais.
"""
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from html import escape
from zoneinfo import ZoneInfo

TERMINAL = {"completed", "cancelled"}
STATUS = {"completed": "Concluída", "cancelled": "Cancelada", "mixed": "Encerrada (conjuntos em situações distintas)"}
TZ = ZoneInfo("America/Sao_Paulo")


def report_ready(data):
    sets = data.get("sets", [])
    return data.get("status") in ("completed", "cancelled", "mixed") and bool(sets) and all(s.get("status") in TERMINAL for s in sets) and data["metrics"].get("pending", 0)==0


def number(value):
    return "—" if value is None else f"{value:,}".replace(",", ".")


def money(value):
    return "—" if value is None else "R$ " + f"{Decimal(value)/Decimal(1000000):,.2f}".translate(str.maketrans(",.",".,"))


def date_br(value):
    return date.fromisoformat(value).strftime("%d/%m/%Y") if value else "—"


def local_datetime(value):
    if not value:
        return "—"
    dt=datetime.fromisoformat(value.replace("Z","+00:00"))
    return dt.astimezone(TZ).strftime("%d/%m/%Y às %H:%M") if dt.tzinfo else dt.strftime("%d/%m/%Y às %H:%M (UTC não informado)")


def safe(value):
    # Texto vindo do cadastro nunca vira marcação do ReportLab.
    if value is None:
        return "—"
    return escape("".join(ch if ch.isprintable() or ch in "\n\t" else " " for ch in str(value)), quote=False)


def build_pdf(data, logo_path=None):
    if not report_ready(data):
        raise ValueError("A campanha ainda possui conjuntos não concluídos.")
    # Dependência carregada apenas na exportação. A aplicação segue funcional
    # mesmo antes da instalação da biblioteca.
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT, TA_CENTER
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
    )

    blue=colors.HexColor("#2B2F79")
    green=colors.HexColor("#429545")
    gold=colors.HexColor("#F8C947")
    ink=colors.HexColor("#202B3B")
    muted=colors.HexColor("#536277")
    pale=colors.HexColor("#F0F3F7")
    line=colors.HexColor("#DCE2EA")
    white=colors.white
    W,H=A4
    margin=40
    width=W-2*margin-12  # descontos dos paddings do frame Platypus
    logo_path=Path(logo_path) if logo_path else Path(__file__).resolve().parents[1]/"admin/static/images/conasems-horizontal-colorido.png"
    logo=None
    if logo_path.is_file():
        try:
            logo=ImageReader(str(logo_path))
            logo.getSize()
        except (OSError,ValueError):
            logo=None

    styles={
        "title":ParagraphStyle("title",fontName="Helvetica-Bold",fontSize=23,leading=27,textColor=blue,spaceAfter=7),
        "h2":ParagraphStyle("h2",fontName="Helvetica-Bold",fontSize=13,leading=16,textColor=blue,spaceBefore=12,spaceAfter=7,keepWithNext=True),
        "body":ParagraphStyle("body",fontName="Helvetica",fontSize=10,leading=14,textColor=ink,spaceAfter=7),
        "muted":ParagraphStyle("muted",fontName="Helvetica",fontSize=8.6,leading=11.5,textColor=muted,spaceAfter=7),
        "kpi_label":ParagraphStyle("kl",fontName="Helvetica",fontSize=8.6,leading=11,textColor=muted),
        "kpi":ParagraphStyle("kv",fontName="Helvetica-Bold",fontSize=19,leading=23,textColor=blue),
        "table_name":ParagraphStyle("tn",fontName="Helvetica",fontSize=8.5,leading=11,textColor=ink),
        "table_num":ParagraphStyle("tv",fontName="Helvetica",fontSize=8.5,leading=11,textColor=ink,alignment=TA_RIGHT),
        "table_head":ParagraphStyle("th",fontName="Helvetica-Bold",fontSize=8.4,leading=10.3,textColor=white),
        "table_head_num":ParagraphStyle("thn",fontName="Helvetica-Bold",fontSize=8.4,leading=10.3,textColor=white,alignment=TA_RIGHT),
    }

    def p(value, style="body"):
        return Paragraph(safe(value),styles[style])

    def card(label,value):
        return [p(label,"kpi_label"),Spacer(1,4),p(value,"kpi")]

    def cards(entries):
        cols=3
        rows=[]
        for i in range(0,len(entries),cols):
            row=[card(*x) for x in entries[i:i+cols]]
            row.extend([""]*(cols-len(row)))
            rows.append(row)
        result=Table(rows,colWidths=[width/cols]*cols,hAlign="LEFT")
        result.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,-1),pale),("BOX",(0,0),(-1,-1),.7,line),
            ("INNERGRID",(0,0),(-1,-1),3,white),("VALIGN",(0,0),(-1,-1),"TOP"),
            ("LEFTPADDING",(0,0),(-1,-1),11),("RIGHTPADDING",(0,0),(-1,-1),9),
            ("TOPPADDING",(0,0),(-1,-1),10),("BOTTOMPADDING",(0,0),(-1,-1),11)
        ]))
        return result

    def table(headers, rows, fractions, numeric=()):
        rows=[[p(v,"table_head_num" if i in numeric else "table_head") for i,v in enumerate(headers)]]+[
            [p(v,"table_num" if i in numeric else "table_name") for i,v in enumerate(row)] for row in rows
        ]
        t=Table(rows,colWidths=[width*f for f in fractions],repeatRows=1,hAlign="LEFT")
        t.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,0),blue),("ROWBACKGROUNDS",(0,1),(-1,-1),[white,pale]),
            ("VALIGN",(0,0),(-1,-1),"TOP"),("LINEBELOW",(0,0),(-1,0),.7,blue),
            ("LINEBELOW",(0,1),(-1,-1),.35,line),
            ("LEFTPADDING",(0,0),(-1,-1),6),("RIGHTPADDING",(0,0),(-1,-1),6),
            ("TOPPADDING",(0,0),(-1,-1),6),("BOTTOMPADDING",(0,0),(-1,-1),6)
        ]))
        return t

    stamp=local_datetime(data["snapshot_at"])
    status=STATUS.get(data["status"],"Conjuntos encerrados")
    m=data["metrics"]
    start,end=data.get("first_day"),data.get("last_day")
    period=(date_br(start)+" a "+date_br(end)+" (UTC)") if start and end else "Sem registro de envio vinculado"
    story=[
        p(data["name"],"title"),
        p(f"{status}  |  {number(len(data['sets']))} conjuntos  |  {period}"),
        p("Retrato dos dados disponíveis no momento da emissão. Os indicadores de entrega, leitura, participação e cobrança ainda podem mudar. Recomenda-se reavaliar após alguns dias.","muted"),
        cards([("Registros de destinatários",number(m["total"])),("Disparos tentados",number(m["attempted"])),("Entregues (inclui lidas)",number(m["delivered"])),
               ("Lidas",number(m["read"])),("Mensagens recebidas",number(data["inbound"])),("Contatos que retornaram",number(data["respondents"]))]),
        p("Entrega e leitura","h2"),
        table(["Indicador","Resultado","Indicador","Resultado"],[
            ["Taxa de entrega",m["delivery_rate"] or "—","Taxa de leitura",m["read_rate"] or "—"],
            ["Aguardando entrega",number(m["awaiting"]),"Falhas",number(m["failed"])],
            ["Ignorados",number(m["skipped"]),"Cancelados",number(m["cancelled"])],
            ["Resultados incertos",number(m["uncertain"]),"Pendentes",number(m["pending"])],
        ],[.34,.16,.34,.16],(1,3)),
        p("Taxa de entrega = entregues ÷ destinatários com tentativa; taxa de leitura = lidas ÷ entregues. As lidas já estão incluídas nas entregues. Disparos tentados não equivalem à soma de todas as tentativas repetidas.","muted"),
        p("Participação","h2"),
        p(f"A campanha possui {number(data['distinct_contacts'])} contatos distintos. Foram registradas {number(data['inbound'])} mensagens recebidas de {number(data['respondents'])} contatos após envios vinculados à campanha."),
        p("Inclui reações. A associação das mensagens recebidas é temporal e não comprova resposta direta à campanha. Um retorno pode coincidir com outra campanha.","muted"),
    ]
    if "financial" in data:
        f=data["financial"]
        story.extend([
            p("Desempenho financeiro","h2"),
            cards([("Valor comprometido",money(f["committed_micros"])),("Apurado (provisório)",money(f["apured_micros"])),("Confirmado em faturamento",money(f["confirmed_micros"]))]),
            p(f"{number(f['billable'])} registros tarifáveis; {number(f['free'])} gratuitos; {number(f['unresolved'])} sem apuração conclusiva (inclui falhas). Apuração provisória não equivale à fatura. O valor confirmado refere-se somente aos registros reconciliados.","muted")
        ])
    story.extend([PageBreak(),p("Resultados por conjunto","title"),
        p(f"Template: {data['template_name']} ({data['language']})","muted"),
        table(["Conjunto","Destinat.","Tentados","Entregues","Lidas","Falhas","Recebidas","Contatos"],[
            [s["label"],*[number(s["metrics"][k]) for k in ("total","attempted","delivered","read","failed")],number(s["inbound"]),number(s["respondents"])] for s in data["sets"]
        ],[.265,.105,.105,.12,.075,.08,.12,.13],tuple(range(1,8))),
        p("Cada mensagem recebida é associada uma vez dentro desta campanha, ao conjunto do último envio anterior ao retorno. Contatos distintos por conjunto podem se repetir; por isso não devem ser somados como pessoas únicas.","muted")
    ])
    if "financial" in data:
        story.extend([
            p("Apuração por conjunto","h2"),
            table(["Conjunto","Tarifáveis","Gratuitas","Comprometido","Apurado","Confirmado"],[
                [s["label"],number(s["finance"]["billable"]),number(s["finance"]["free"]),
                 *[money(s["finance"][k]) for k in ("committed_micros","apured_micros","confirmed_micros")]] for s in data["sets"]
            ],[.29,.115,.105,.17,.16,.16],tuple(range(1,6))),
            p("Valores em reais; apuração provisória baseada nos eventos e tarifas registrados em todos os meses da campanha.","muted")
        ])
    meta=data["meta"]
    story.extend([
        p("Cliques do template na Meta","h2"),
        p(f"Período consultado: {date_br(meta['start'])} a {date_br(meta['end'])} (UTC)."),
        p("Os números abaixo são agregados por template e dia, não exclusivos desta campanha. Outros envios com o mesmo template podem estar incluídos. A soma de cliques únicos diários não representa pessoas únicas no período.","muted")
    ])
    if not meta["waba_configured"]:
        story.append(p("Conta Meta não configurada para consulta dos indicadores armazenados.","muted"))
    elif not meta["templates"]:
        story.append(p("Nenhum template Meta correspondente disponível.","muted"))
    else:
        requested_days=(date.fromisoformat(meta["end"])-date.fromisoformat(meta["start"])).days+1
        for t in meta["templates"]:
            story.append(p(f"{t['name']} ({t['language']}) | ID Meta: {t['meta_id']}"))
            if not t["rows"]:
                story.append(p("Não há dados armazenados no período. Isso não significa zero cliques.","muted"))
            else:
                story.append(cards([("Cliques em links",number(t["totals"]["clicks"])),("Únicos diários (soma)",number(t["totals"]["unique_clicks"])),("Dias com dados",number(t["days"])+" / "+number(requested_days))]))
                story.append(p("Cobertura parcial: existem dias ou métricas sem dados. Os totais incluem somente os registros disponíveis." if t["partial"] or t["days"]<requested_days else "Os totais incluem os registros disponíveis para os dias consultados.","muted"))
            if t.get("sync"):
                sync=t["sync"]
                sync_status={"ok":"OK","empty":"sem dados","error":"erro"}.get(sync["state"],sync["state"])
                story.append(p(f"Última consulta registrada: {local_datetime(sync['checked_at'])} ({sync_status}).","muted"))
    if data.get("timing"):
        timing = data["timing"]
        story.extend([
            PageBreak(),
            p("Período de execução","title"),
            p("Horário de Brasília","muted"),
            table(["Início dos disparos","Encerramento","Tempo decorrido"],[[timing["start"],timing["end"],timing["elapsed"]]],[.35,.35,.30]),
            p("Horários por conjunto","h2"),
            table(["Conjunto","Agendamento","Início","Encerramento","Tempo","Média msg/s"],[
                [s["label"],*[s["timing"][k] for k in ("scheduled","start","end","elapsed","rate")]]
                for s in data["sets"] if s.get("timing")
            ],[.22,.17,.17,.17,.17,.10],(5,)),
            p("O tempo decorrido inclui pausas e esperas por capacidade; a média considera destinatários com tentativa por segundo decorrido. Encerramento dos disparos não significa confirmação de entrega.","muted")
        ])
    story.append(p("Fontes: registros locais de campanhas, mensagens e apuração financeira (quando autorizada); indicadores agregados da Meta armazenados no sistema. O período de cliques não altera os totais locais da campanha.","muted"))

    def page(c,doc):
        c.saveState()
        c.setTitle("Relatório executivo | "+str(data["name"]))
        c.setAuthor("Conasems Mensageria")
        c.setFillColor(blue); c.rect(0,H-7,W,7,fill=1,stroke=0)
        c.setFillColor(green); c.rect(0,H-10,W,3,fill=1,stroke=0)
        if logo:
            c.drawImage(logo,margin,H-65,width=132,height=39,preserveAspectRatio=True,anchor="w",mask="auto")
        else:
            c.setFillColor(blue); c.setFont("Helvetica-Bold",14); c.drawString(margin,H-45,"CONASEMS")
        c.setFillColor(blue); c.setFont("Helvetica-Bold",9); c.drawRightString(W-margin,H-35,"MENSAGERIA | RELATÓRIO EXECUTIVO")
        c.setFillColor(muted); c.setFont("Helvetica",8); c.drawRightString(W-margin,H-50,"Emitido em "+stamp+" (Brasília)")
        c.setStrokeColor(line); c.line(margin,H-75,W-margin,H-75); c.line(margin,35,W-margin,35)
        c.setFillColor(muted); c.setFont("Helvetica",8)
        c.drawString(margin,22,"Conasems Mensageria  •  Dados sujeitos a atualização")
        c.drawRightString(W-margin,22,f"Página {doc.page}")
        c.restoreState()

    output=BytesIO()
    doc=SimpleDocTemplate(output,pagesize=A4,leftMargin=margin,rightMargin=margin,topMargin=83,bottomMargin=46,
                          title="Relatório executivo | "+str(data["name"]),author="Conasems Mensageria")
    doc.build(story,onFirstPage=page,onLaterPages=page)
    return output.getvalue()

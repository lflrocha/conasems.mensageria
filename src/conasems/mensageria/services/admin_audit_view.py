"""Consulta consolidada de trilhas existentes. Sem gravações ou dados de mensagens."""
import json
from datetime import date, datetime, timedelta, time
from zoneinfo import ZoneInfo

TZ=ZoneInfo("America/Sao_Paulo")
PAGE_SIZE=50
SOURCES={
    "admin": ("Administração", "admin_audit", """
        id, created_at, username AS actor, action, CASE WHEN outcome='failed' THEN 'failure' ELSE outcome END AS outcome,
        CASE WHEN user_id IS NULL THEN '' ELSE 'Conta responsável #'||user_id END AS target,
        ip_address AS ip, details, NULL AS previous, NULL AS next"""),
    "collections": ("Campanhas", "campaign_collection_audit", """
        id, created_at, operator AS actor, action, 'recorded' AS outcome,
        'Campanha #'||collection_id AS target, NULL AS ip, details,
        previous_state AS previous, new_state AS next"""),
    "campaigns": ("Conjuntos", "campaign_audit", """
        id, created_at, operator AS actor, action, 'recorded' AS outcome,
        'Conjunto #'||campaign_id AS target, NULL AS ip, details,
        previous_status AS previous, new_status AS next"""),
    "finance": ("Financeiro", "financial_audit", """
        id, created_at, operator AS actor, action, 'recorded' AS outcome,
        entity_type||' #'||entity_id AS target, NULL AS ip, NULL AS details,
        NULL AS previous, NULL AS next"""),
    "dispatch": ("Recuperação de envios", "dispatch_audit", """
        id, created_at, operator AS actor, action, 'recorded' AS outcome,
        'Conjunto #'||campaign_id||' / Destinatário #'||recipient_id AS target,
        NULL AS ip, details, previous_status AS previous, new_status AS next"""),
    "contacts": ("Entregabilidade", "contact_delivery_actions", """
        id, created_at, operator AS actor, action, 'recorded' AS outcome,
        'Contato #'||contact_id AS target, NULL AS ip, NULL AS details,
        previous_block AS previous, NULL AS next"""),
}
OUTCOMES={"success":"Sucesso","failure":"Falha","blocked":"Bloqueado","recorded":"Registrado"}
ACTIONS={
    "prepare_restore":"Preparação de restauração", "release_restore":"Liberação após conciliação da restauração",
    "session_open":"Abertura de sessão", "session_revoke":"Encerramento de sessão",
    "session_revoke_others":"Encerramento das demais sessões",
    "session_revoke_all":"Revogação administrativa de sessões",
    "login_password":"Senha validada (primeira etapa)", "mfa":"Verificação MFA",
    "mfa_challenge":"Desafio MFA", "mfa_enroll":"Ativação MFA",
    "mfa_recovery":"Uso de código de recuperação", "mfa_lock":"Bloqueio de MFA",
    "mfa_reset":"Redefinição MFA pelo terminal",
    "package_updates_request":"Solicitação de consulta de atualizações",
    "mfa_reset_web":"Redefinição administrativa do MFA", "mfa_reset_notice":"Aviso de redefinição MFA por e-mail", "mfa_disable":"Desativação MFA de consulta",
    "login_lock":"Bloqueio temporário de acesso","unlock_login":"Desbloqueio administrativo de acesso",
    "login":"Entrada no sistema","logout":"Saída do sistema","create_user":"Cadastro de usuário",
    "update_user":"Alteração de usuário","change_password":"Alteração de senha",
    "password_reset_request":"Solicitação de recuperação de senha",
    "password_reset_delivery":"Envio de e-mail de recuperação",
    "password_reset_complete":"Redefinição de senha por e-mail",
    "campaign.delete":"Exclusão de campanha","delete_budget":"Exclusão de orçamento",
    "create_rate":"Cadastro de tarifa","set_budget":"Autorização de orçamento",
    "record_monthly_billing":"Conciliação mensal","recover_interrupted":"Recuperação de envio interrompido",
    "block":"Bloqueio de contato","reactivate":"Reativação de contato","replace_phone":"Substituição de telefone",
    "export_contacts":"Exportação de contatos","export_messages":"Exportação de mensagens",
    "export_campaign_recipients":"Exportação de destinatários da campanha",
    "export_set_recipients":"Exportação de destinatários do conjunto",
    "export_contact_quality":"Exportação de qualidade dos contatos",
    "export_contact_quality_errors":"Exportação de erros de correção",
    "approve":"Aprovação","schedule":"Agendamento","pause":"Pausa","resume":"Retomada",
    "cancel":"Cancelamento","finish":"Encerramento","prepare":"Preparação",
    "inbox.reply_attempt":"Tentativa de resposta","inbox.reply_prepare":"Preparação de resposta",
    "inbox.reply_accepted":"Resposta aceita","inbox.reply_failed":"Falha em resposta",
    "inbox.reply_uncertain":"Resposta incerta","inbox.take":"Assumir atendimento",
    "inbox.resolve":"Resolver atendimento","inbox.reopen":"Reabrir atendimento",
    "inbox.release":"Liberar atendimento",
    "inbox.workflow.take":"Assumir atendimento","inbox.workflow.assign":"Atribuir atendimento",
    "inbox.workflow.release":"Liberar atendimento","inbox.workflow.resolve":"Resolver atendimento",
    "inbox.workflow.reopen":"Reabrir atendimento",
    "inbox.quick.create":"Cadastrar resposta rápida","inbox.quick.update":"Editar resposta rápida",
    "inbox.quick.delete":"Excluir resposta rápida",
    "contact.create":"Cadastro de contato","contact.update":"Alteração de contato",
    "contact.phone_normalized":"Normalização do telefone principal",
    "contact.consent":"Alteração de consentimento",
    "contact.delivery.block":"Bloqueio de contato","contact.delivery.reactivate":"Reativação de contato",
    "contact.delivery.replace_phone":"Substituição de telefone",
    "campaign_collection.create":"Criação de campanha","campaign_collection.set_create":"Criação de conjunto",
    "campaign.recipients_remove_blocked":"Remoção de destinatários bloqueados",

}
# Nunca mostrar o JSON original; somente identificadores/counters autorizados.
DETAIL_IDS={
    "target_user_id":"Usuário","user_id":"Usuário","contact_id":"Contato",
    "campaign_id":"Campanha / conjunto","collection_id":"Campanha",
    "set_id":"Conjunto","recipient_id":"Destinatário","replacement_id":"Contato substituto",
    "message_id":"Mensagem","reply_id":"Resposta","quick_reply_id":"Resposta rápida","records":"Registros","quantity":"Quantidade",
}
DETAIL_FLAGS={"active":"Ativo","reply_enabled":"Autorização de resposta"}
ROLES={"admin":"Administrador","manager":"Gestor","operator":"Atendente","viewer":"Consulta"}


def read_filters(args, today=None):
    today=today or datetime.now(TZ).date()
    first=args.get("inicio",(today-timedelta(days=29)).isoformat())
    last=args.get("fim",today.isoformat())
    source=args.get("origem","")
    outcome=args.get("resultado","")
    actor=args.get("responsavel","").strip()
    action=args.get("operacao","").strip()
    if source and source not in SOURCES:
        raise ValueError("Origem inválida.")
    if outcome and outcome not in OUTCOMES:
        raise ValueError("Resultado inválido.")
    if len(actor)>120 or len(action)>120:
        raise ValueError("Pesquisa muito longa.")
    try:
        start=date.fromisoformat(first)
        end=date.fromisoformat(last)
        if end<start or (end-start).days>365:
            raise ValueError()
        start_dt=datetime.combine(start,time.min,TZ).isoformat()
        end_dt=datetime.combine(end+timedelta(days=1),time.min,TZ).isoformat()
        page=max(1,int(args.get("page","1")))
    except (ValueError,OverflowError,TypeError):
        raise ValueError("Informe um período válido de até 366 dias e uma página válida.") from None
    return dict(inicio=start.isoformat(),fim=end.isoformat(),origem=source,
                resultado=outcome,responsavel=actor,operacao=action,page=page,
                start_dt=start_dt,end_dt=end_dt)


def summary(raw):
    if not isinstance(raw,str) or len(raw)>65536:
        return []
    try:
        obj=json.loads(raw)
    except (ValueError,TypeError,RecursionError):
        return []
    if not isinstance(obj,dict):
        return []
    result=[]
    for key,label in DETAIL_IDS.items():
        value=obj.get(key)
        if type(value) is int and 0<=value<=10**15:
            result.append((label,value))
    for key,label in DETAIL_FLAGS.items():
        value=obj.get(key)
        if type(value) is bool:
            result.append((label,"Sim" if value else "Não"))
    for key,label in (("previous_role","Perfil anterior"),("role","Perfil")):
        value=obj.get(key)
        if isinstance(value,str) and value in ROLES:
            result.append((label,ROLES[value]))
    return result


def listing(conn, f):
    selected=[f["origem"]] if f["origem"] else list(SOURCES)
    existing={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing=[SOURCES[k][0] for k in selected if SOURCES[k][1] not in existing]
    if missing:
        # Não confundir fonte indisponível com ausência de eventos.
        raise ValueError("Fonte de auditoria indisponível: "+", ".join(missing))
    queries=[]
    params=[]
    for key in selected:
        _,table,columns=SOURCES[key]
        queries.append(f"SELECT '{key}' AS source, {columns} FROM {table} "
                       "WHERE julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?)")
        params.extend([f["start_dt"],f["end_dt"]])
    sql="WITH events AS ("+" UNION ALL ".join(queries)+") "
    where=["1=1"]
    if f["resultado"]:
        where.append("outcome=?")
        params.append(f["resultado"])
    if f["responsavel"]:
        where.append("instr(lower(coalesce(actor,'')),lower(?))>0")
        params.append(f["responsavel"])
    if f["operacao"]:
        # Pesquisa por código ou descrição traduzida.
        keys=[k for k,v in ACTIONS.items() if f["operacao"].casefold() in v.casefold()]
        clause="instr(lower(action),lower(?))>0"
        params.append(f["operacao"])
        if keys:
            clause+=" OR action IN ("+",".join("?" for _ in keys)+")"
            params.extend(keys)
        where.append("("+clause+")")
    condition=" WHERE "+" AND ".join(where)
    total=conn.execute(sql+"SELECT COUNT(*) FROM events"+condition,params).fetchone()[0]
    pages=max(1,(total+PAGE_SIZE-1)//PAGE_SIZE)
    page=min(f["page"],pages)
    rows=[]
    for row in conn.execute(sql+"SELECT * FROM events"+condition+
        " ORDER BY julianday(created_at) DESC,source,id DESC LIMIT ? OFFSET ?",
        [*params,PAGE_SIZE,(page-1)*PAGE_SIZE]):
        item=dict(row)
        item["source_label"]=SOURCES[item["source"]][0]
        item["action_label"]=ACTIONS.get(item["action"],item["action"])
        item["outcome_label"]=OUTCOMES.get(item["outcome"],item["outcome"] or "Não informado")
        item["summary"]=summary(item.pop("details"))
        rows.append(item)
    return rows,dict(total=total,pages=pages,page=page,
                     first=(page-1)*PAGE_SIZE+1 if total else 0,last=min(total,page*PAGE_SIZE))

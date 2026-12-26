"""Política de acesso explícita, compartilhada pelas telas e pelos testes."""
ROLE_LABELS = {"admin":"Administrador","manager":"Gestor","operator":"Atendente","viewer":"Consulta"}

# Catálogo explícito: permissão desconhecida não é autorizada nem para admin.
GROUPS = (
    ("Consulta e relatórios", (
        ("dashboard.view","Visão geral"),("analytics.view","Analytics"),("reports.view","Relatórios consolidados"),
        ("reports.personal.export","Exportação de dados pessoais (conforme escopo)"),
    )),
    ("Campanhas", (
        ("campaigns.view","Consultar campanhas e destinatários"),("campaigns.create","Criar campanhas e conjuntos"),
        ("campaigns.edit","Editar e validar rascunhos"),("campaigns.import","Importar destinatários"),
        ("campaigns.approve","Aprovar, retornar ao rascunho e reprocessar"),
        ("campaigns.schedule","Agendar e retirar da fila"),("campaigns.pause","Pausar"),
        ("campaigns.resume","Retomar"),("campaigns.cancel","Cancelar"),("campaigns.finish","Encerrar"),
        ("campaigns.delete","Excluir campanhas nunca executadas"),
    )),
    ("Contatos", (
        ("contacts.view","Consultar contatos"),("contacts.manage","Cadastrar, corrigir e bloquear contatos"),
        ("contacts.consent.grant","Registrar consentimento"),("contacts.consent.revoke","Revogar consentimento"),
        ("groups.view","Consultar grupos"),("groups.manage","Gerenciar grupos"),("groups.delete","Excluir grupos"),
        ("templates.view","Consultar templates"),
    )),
    ("Atendimento", (
        ("messages.view","Caixa de entrada"),("messages.workflow","Fluxo de atendimento"),
        ("messages.reply","Responder WhatsApp (condicional)"),("messages.history","Histórico de mensagens"),
        ("messages.quick.manage","Gerenciar respostas rápidas"),("messages.indicators","Indicadores do atendimento"),
        ("messages.reply.review","Revisar respostas incertas"),
    )),
    ("Financeiro e operação", (
        ("finance.view","Consultar financeiro"),("finance.approve_budget","Autorizar orçamentos"),
        ("finance.audit","Histórico financeiro"),("finance.reconcile","Conciliação financeira"),
        ("finance.manage_rates","Gerenciar tarifas"),("operation.view","Monitorar fila, capacidade e dispatcher"),
        ("occurrences.view","Consultar ocorrências"),("occurrences.review","Analisar ocorrências"),
    )),
    ("Administração e conta", (
        ("users.manage","Gerenciar usuários e perfis"),("audit.view","Consultar auditoria administrativa"),("alerts.view","Consultar alertas operacionais"),("updates.view","Consultar atualizações de pacotes"),("account.password","Alterar a própria senha"),
    )),
)
KNOWN = frozenset(key for _, rows in GROUPS for key, _ in rows)
ADMIN_ONLY = frozenset({"users.manage","audit.view","alerts.view","updates.view","campaigns.delete","finance.manage_rates","occurrences.review","messages.reply.review"})
ROLE_PERMISSIONS = {
    "admin": KNOWN,
    "manager": frozenset({
        "dashboard.view","analytics.view","reports.view","reports.personal.export",
        "campaigns.view","campaigns.create","campaigns.edit","campaigns.import","campaigns.approve",
        "campaigns.schedule","campaigns.pause","campaigns.resume","campaigns.cancel","campaigns.finish",
        "contacts.view","contacts.manage","contacts.consent.grant","contacts.consent.revoke",
        "groups.view","groups.manage","groups.delete","templates.view",
        "messages.view","messages.workflow","messages.reply","messages.history",
        "messages.quick.manage","messages.indicators","finance.view","finance.approve_budget",
        "finance.audit","finance.reconcile","operation.view","occurrences.view","account.password",
    }),
    "operator": frozenset({"messages.view","messages.workflow","messages.reply","account.password"}),
    "viewer": frozenset({"dashboard.view","reports.view","analytics.view","account.password"}),
}

EXPORT_REQUIREMENTS = {
    "campaigns": ("reports.view","analytics.view"),
    "sets": ("reports.view","analytics.view"),
    "contacts": ("reports.view","reports.personal.export","contacts.view"),
    "messages": ("reports.view","reports.personal.export","messages.history","messages.view"),
    "recipients": ("reports.view","reports.personal.export","contacts.view","campaigns.view","analytics.view"),
    "set_recipients": ("reports.personal.export","contacts.view","campaigns.view"),
    "quality": ("reports.personal.export","contacts.view","contacts.manage"),
    "quality_errors": ("reports.personal.export","contacts.view","contacts.manage"),
}

def role_allowed(role,permission):
    return permission in KNOWN and permission in ROLE_PERMISSIONS.get(role,())

def export_allowed(role,kind):
    requirements=EXPORT_REQUIREMENTS.get(kind)
    return bool(requirements) and all(role_allowed(role,p) for p in requirements)

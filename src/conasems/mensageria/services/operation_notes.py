"""Política de justificativas da interface administrativa."""
from ..exceptions import MensageriaError

CAMPAIGN_ACTIONS = {
    "approve": ("Aprovação", "hidden"),
    "reopen": ("Retorno ao rascunho", "hidden"),
    "schedule": ("Agendamento", "hidden"),
    "dequeue": ("Retirada da fila", "hidden"),
    "pause": ("Pausa", "optional"),
    "resume": ("Retomada", "hidden"),
    "cancel": ("Cancelamento", "required"),
    "finish": ("Encerramento", "hidden"),
}

def operation_note(value, default, *, required=False, limit=2000):
    value = (value or "").strip()
    if len(value) > limit:
        raise MensageriaError(f"Observação ou justificativa excede {limit} caracteres.")
    if value:
        return value
    if required:
        raise MensageriaError("Informe a justificativa.")
    return default

def reason_mode(action):
    return CAMPAIGN_ACTIONS[action][1]

def confirmation_required(action):
    return action in ("schedule", "resume", "cancel", "finish")

def campaign_note(action, value, *, collection=False):
    label, mode = CAMPAIGN_ACTIONS[action]
    subject = "da campanha" if collection else "do conjunto de envios"
    return operation_note(value, f"{label} {subject}.", required=mode == "required")

def billing_note(value, difference, revision):
    return operation_note(value, "Fechamento mensal sem divergência.",
                          required=bool(difference or revision), limit=1000)

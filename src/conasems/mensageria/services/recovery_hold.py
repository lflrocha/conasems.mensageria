"""Bloqueio de saída permanente em uma base preparada para recuperação."""
REASON = "Base recuperada: envios bloqueados até conciliação administrativa."


def active(conn):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovery_dispatch_hold'"
    ).fetchone() and conn.execute(
        "SELECT 1 FROM recovery_dispatch_hold LIMIT 1"
    ).fetchone())


def status(conn):
    """Somente contagens, sem expor mensagens nem destinatários."""
    held = active(conn)
    if not held:
        return {"bloqueado": False}
    row = conn.execute("SELECT source_backup,prepared_at FROM recovery_dispatch_hold WHERE id=1").fetchone()
    return {
        "bloqueado": True,
        "backup": row[0],
        "preparado_em": row[1],
        "conjuntos_ativos": conn.execute(
            "SELECT COUNT(*) FROM campaigns WHERE status IN ('scheduled','running')").fetchone()[0],
        "destinatarios_pendentes_de_revisao": conn.execute(
            "SELECT COUNT(*) FROM campaign_recipients WHERE status IN ('queued','processing','uncertain')").fetchone()[0],
        "respostas_pendentes_de_revisao": conn.execute(
            "SELECT COUNT(*) FROM inbox_replies WHERE status IN ('prepared','sending','uncertain')").fetchone()[0],
    }


def release(conn, operator, reason, *, outbound_disabled):
    """Exige transação exclusiva e revisão explícita; nenhuma campanha é retomada."""
    import json
    from datetime import datetime, timezone
    from ..exceptions import MensageriaError
    if not conn.in_transaction or not outbound_disabled:
        raise MensageriaError("Desabilite dispatcher e respostas antes da liberação.")
    if not isinstance(operator, str) or not 1 <= len(operator.strip()) <= 100:
        raise MensageriaError("Informe o responsável.")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        raise MensageriaError("Informe a justificativa da conciliação.")
    current = status(conn)
    if not current["bloqueado"]:
        raise MensageriaError("Não existe bloqueio de recuperação.")
    if any(current[k] for k in ("conjuntos_ativos","destinatarios_pendentes_de_revisao",
                                "respostas_pendentes_de_revisao")):
        raise MensageriaError("Ainda existem envios antigos ou respostas a revisar. Não libere.")
    conn.execute("DELETE FROM recovery_dispatch_hold")
    conn.execute("""INSERT INTO admin_audit(username,action,outcome,details,created_at)
        VALUES(?,'release_restore','success',?,?)""",
        (operator.strip(), json.dumps({"backup":current["backup"],"reason":reason.strip()},ensure_ascii=False),
         datetime.now(timezone.utc).isoformat()))
    return {"bloqueado": False, "campanhas_retomadas": 0}

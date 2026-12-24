"""Banco sintético para os antigos testes que copiavam a produção."""
import os
from pathlib import Path

def criar_base(test_db):
    path = Path(test_db).resolve()
    if path.exists():
        raise RuntimeError("A fixture exige arquivo inexistente.")
    os.environ["MENSAGERIA_DB_PATH"] = str(path)
    from conasems.mensageria.storage import init_db, get_db_path, get_connection
    from conasems.mensageria.database import initialize
    from conasems.mensageria.services.identity import now
    from fixture_financeiro import seed
    if get_db_path() != path:
        raise RuntimeError("Banco sintético não selecionado.")
    init_db()
    initialize()
    conn = get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        seed(conn, False)
        stamp = now()
        phone = "5561999999998"
        conn.execute("""INSERT INTO contacts(id,wa_id,phone,name,opt_in,created_at,updated_at)
            VALUES(2,?,?,?,0,?,?)""", (phone,phone,"Contato fictício 2",stamp,stamp))
        conn.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
            VALUES(1,'fixture.admin','Administrador fictício','inutilizado','admin',?,?)""",(stamp,stamp))
        conn.execute("""INSERT INTO messages(id,wamid,contact_id,direction,message_type,template_name,body,status,created_at,updated_at)
            VALUES(41,'wamid.FIXTURE-LISTAGEM',1,'outbound','template','nova_aula_disponivel','Mensagem fictícia','delivered',?,?)""",(stamp,stamp))
        conn.execute("""INSERT INTO messages(id,wamid,contact_id,direction,message_type,body,status,created_at,updated_at)
            VALUES(42,'wamid.FIXTURE-ENTRADA',2,'inbound','text','Resposta fictícia','received',?,?)""",(stamp,stamp))
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Fixture contém referência inválida.")
        conn.commit()
    finally:
        conn.close()

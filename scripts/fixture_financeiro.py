"""Fixtures locais dos testes financeiros. Nunca copia nem modifica a base real."""
import os
import json
from pathlib import Path
from contextlib import contextmanager
from tempfile import TemporaryDirectory


@contextmanager
def financial_test_db(*, with_message=False):
    # Seleciona o banco antes de qualquer inicialização de schema.
    variables = ("MENSAGERIA_DB_PATH", "MENSAGERIA_DISPATCHER_ENABLED")
    before = {key: os.environ.get(key) for key in variables}
    with TemporaryDirectory(prefix="mensageria-finance-test-") as directory:
        path = Path(directory, "test.db").resolve()
        os.environ["MENSAGERIA_DB_PATH"] = str(path)
        os.environ["MENSAGERIA_DISPATCHER_ENABLED"] = "false"
        try:
            from conasems.mensageria.storage import get_connection, get_db_path, init_db
            from conasems.mensageria.database import initialize
            if get_db_path().resolve() != path:
                raise RuntimeError("Banco temporario nao selecionado.")
            # Confere a conexão ANTES de executar qualquer DDL.
            conn = get_connection()
            try:
                actual = Path(conn.execute("PRAGMA database_list").fetchone()[2]).resolve()
                if actual != path:
                    raise RuntimeError("Conexao nao aponta para o banco temporario.")
            finally:
                conn.close()
            init_db()
            initialize()
            conn = get_connection()
            try:
                actual = Path(conn.execute("PRAGMA database_list").fetchone()[2]).resolve()
                if actual != path:
                    raise RuntimeError("Banco temporario nao selecionado.")
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute("BEGIN IMMEDIATE")
                seed(conn, with_message)
                if conn.execute("PRAGMA foreign_key_check").fetchone():
                    raise AssertionError("Fixture com referencias invalidas.")
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()
            print("Banco isolado criado com dados ficticios.")
            yield path
        finally:
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def seed(conn, with_message):
    from conasems.mensageria.services.identity import now
    stamp = now()
    phone = "5561999999999"
    template = "nova_aula_disponivel"
    conn.execute("""INSERT INTO contacts
        (id,wa_id,phone,name,opt_in,opt_in_at,created_at,updated_at)
        VALUES(1,?,?,?,1,?,?,?)""",
        (phone,phone,"Contato ficticio de teste",stamp,stamp,stamp))
    conn.execute("""INSERT INTO contact_consents(contact_id,action,source,evidence,created_at)
        VALUES(1,'opt_in','fixture','Consentimento ficticio; nenhum envio real',?)""",(stamp,))
    conn.execute("""INSERT INTO templates
        (id,meta_id,name,category,language,status,components,updated_at)
        VALUES(1,'fixture-template-1',?,'UTILITY','pt_BR','APPROVED',?,?)""",
        (template,json.dumps([{"type":"BODY","text":"Ola, {{1}}! Aula disponivel."}]),stamp))
    conn.execute("""INSERT INTO campaigns
        (id,name,description,template_name,language,status,created_by,created_at,updated_at)
        VALUES(1,'Campanha ficticia','Fixture financeira',?,'pt_BR',?,'teste',?,?)""",
        (template,"completed" if with_message else "draft",stamp,stamp))
    if with_message:
        conn.execute("""INSERT INTO messages
            (id,wamid,contact_id,direction,message_type,template_name,body,status,status_at,event_at,created_at,updated_at)
            VALUES(41,'wamid.FIXTURE-NAO-ENVIAR',1,'outbound','template',?,
            'Mensagem ficticia','delivered',?,?,?,?)""",(template,stamp,stamp,stamp,stamp))
    conn.execute("""INSERT INTO campaign_recipients
        (id,campaign_id,contact_id,parameters,status,message_id,attempts,created_at,updated_at)
        VALUES(1,1,1,?,?,?,?,?,?)""",
        (json.dumps(["Aluno teste"]), "delivered" if with_message else "pending",
         41 if with_message else None,1 if with_message else 0,stamp,stamp))

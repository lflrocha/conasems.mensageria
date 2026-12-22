"""Migração aditiva; não altera perfis, senhas, mensagens ou registros históricos."""
from conasems.mensageria.storage import get_connection
from conasems.mensageria.user_permissions_schema import DDL

conn=get_connection()
try:
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(DDL)
    conn.commit()
    print("Migração de equipe concluída. Perfis e registros preservados; autorizações individuais inicialmente desabilitadas.")
finally:
    conn.close()

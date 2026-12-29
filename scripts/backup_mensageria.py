#!/usr/bin/env python3
"""Backup criptografado e preparação isolada de recuperação, sem substituir produção.

No servidor, criar usa a configuração da aplicação. No Mac, listar/verificar/
preparar dependem apenas de Python, SQLite e age; não carregam .env nem a aplicação.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = Path("/var/lib/conasems-mensageria-backup")
RECIPIENTS = Path("/etc/conasems-mensageria/backup-recipients.txt")
RETENTION_DAYS = 14
MIN_KEEP = 3
NAME = re.compile(r"backup-\d{8}T\d{6}Z-[0-9a-f]{12}\Z")
FILES = ("banco.sqlite.age", "configuracao.tar.age")
SECRET_MEMBERS = ("configuracao.env", "admin_mfa.key", "vinculo.json")
MAX_SECRET = 1024 * 1024
REQUIRED = {
    "contacts", "messages", "webhook_events", "campaigns", "campaign_recipients",
    "campaign_collections", "campaign_collection_sets", "financial_ledger",
    "admin_users", "admin_audit", "admin_sessions", "admin_mfa_factors",
    "admin_mfa_challenges", "admin_mfa_recovery", "admin_mfa_resets",
    "messaging_quota_events", "messaging_quota_bootstrap", "inbox_replies",
}
HOLD_DDL = """CREATE TABLE IF NOT EXISTS recovery_dispatch_hold (
    id INTEGER PRIMARY KEY CHECK(id=1), source_backup TEXT NOT NULL,
    prepared_at TEXT NOT NULL
)"""


class BackupError(Exception):
    pass


def utcnow():
    return datetime.now(timezone.utc)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def private_dir(path):
    """Exige diretório existente, privado e sem link no componente final."""
    path = Path(path)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
        raise BackupError("Diretório deve pertencer ao usuário executor e ter modo 700.")
    return path


def regular(path):
    st = Path(path).lstat()
    if not stat.S_ISREG(st.st_mode):
        raise BackupError("Arquivo não regular ou link simbólico.")
    return st


def read_limited(path, limit, *, secret=False):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or (secret and st.st_mode & 0o007):
            raise BackupError("Arquivo de configuração inválido ou acessível a outros usuários.")
        data = f.read(limit + 1)
    if len(data) > limit:
        raise BackupError("Arquivo de configuração excede o limite.")
    return data


def write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def sync_path(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def ro_connection(path):
    regular(path)
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)


def inspect_db(path):
    c = ro_connection(path)
    try:
        if c.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise BackupError("Falha na integridade SQLite.")
        if c.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise BackupError("Banco contém vínculos de chave estrangeira inválidos.")
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if REQUIRED - tables:
            raise BackupError("Backup não contém todas as tabelas necessárias da versão 1.1.")
        return {
            "campanhas": c.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0],
            "contatos": c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],
            "mensagens": c.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
            "destinatarios": c.execute("SELECT COUNT(*) FROM campaign_recipients").fetchone()[0],
        }
    finally:
        c.close()


def snapshot(source, target):
    if target.exists() or target.is_symlink():
        raise BackupError("Destino do snapshot já existe.")
    write_private(target, b"")
    c = ro_connection(source)
    d = None
    try:
        d = sqlite3.connect(target, timeout=30)
        deadline = time.monotonic() + 1200
        def progress(status, remaining, total):
            if time.monotonic() > deadline:
                raise BackupError("Tempo limite do snapshot excedido.")
        c.backup(d, pages=256, progress=progress, sleep=0.1)
        d.execute("PRAGMA journal_mode=DELETE")
        d.commit()
    finally:
        c.close()
        if d is not None:
            d.close()
    sync_path(target)
    return inspect_db(target)


def age_file(source, target, *, recipients=None, identity=None):
    if (recipients is None) == (identity is None):
        raise BackupError("Informe destinatário público ou identidade privada.")
    if target.exists() or target.is_symlink():
        raise BackupError("Destino criptográfico já existe.")
    args = ["age", "--encrypt", "-R", str(recipients)] if recipients is not None else [
        "age", "--decrypt", "-i", str(identity)]
    # Nenhum stdout/stderr do age é copiado para o journal; nenhum segredo na linha de comando.
    try:
        with target.open("xb") as out:
            os.fchmod(out.fileno(), 0o600)
            result = subprocess.run([*args, str(Path(source).absolute())], stdout=out, stderr=subprocess.PIPE,
                                    stdin=subprocess.DEVNULL, timeout=900, check=False,
                                    env={"PATH":os.environ.get("PATH",os.defpath),"LANG":"C"})
            if result.returncode:
                raise BackupError("age recusou a operação. Confira chave, arquivo e versão do age.")
            out.flush()
            os.fsync(out.fileno())
        if target.stat().st_size == 0:
            raise BackupError("age gerou arquivo vazio.")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackupError("Falha ao executar age.") from exc


def create_secret_tar(path, env, mfa, meta):
    with path.open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for name, data in zip(SECRET_MEMBERS, (env, mfa, json_bytes(meta))):
                item = tarfile.TarInfo(name)
                item.size, item.mode = len(data), 0o600
                archive.addfile(item, io.BytesIO(data))


def read_secret_tar(path):
    result = {}
    # Não usar extractall: apenas três arquivos regulares com nomes e limites fixos.
    with tarfile.open(path, "r:") as archive:
        for item in archive:
            if item.name not in SECRET_MEMBERS or item.name in result or not item.isfile():
                raise BackupError("Estrutura inesperada no arquivo de configuração.")
            if not 0 <= item.size <= MAX_SECRET:
                raise BackupError("Arquivo de configuração acima do limite.")
            f = archive.extractfile(item)
            if f is None:
                raise BackupError("Configuração incompleta.")
            with f:
                result[item.name] = f.read(MAX_SECRET + 1)
    if set(result) != set(SECRET_MEMBERS) or len(result["admin_mfa.key"]) != 32:
        raise BackupError("Configuração ou chave MFA incompleta.")
    try:
        meta = json.loads(result["vinculo.json"])
    except (ValueError, UnicodeError) as exc:
        raise BackupError("Vínculo do backup inválido.") from exc
    if not isinstance(meta, dict):
        raise BackupError("Vínculo inválido.")
    return result["configuracao.env"], result["admin_mfa.key"], meta


def file_entry(path):
    st = regular(path)
    if st.st_size <= 0:
        raise BackupError("Arquivo vazio.")
    return {"bytes": st.st_size, "sha256": digest(path)}


def parse_timestamp(value):
    try:
        at = datetime.fromisoformat(value)
        if at.tzinfo is None:
            raise ValueError
        return at.astimezone(timezone.utc)
    except (TypeError, ValueError) as exc:
        raise BackupError("Data do manifesto inválida.") from exc


def validated_manifest(directory):
    directory = private_dir(directory)
    if not NAME.fullmatch(directory.name):
        raise BackupError("Nome de backup inválido.")
    if {p.name for p in directory.iterdir()} != {*FILES, "manifesto.json"}:
        raise BackupError("Conjunto de backup incompleto ou inesperado.")
    try:
        meta = json.loads(read_limited(directory / "manifesto.json", MAX_SECRET))
    except (ValueError, UnicodeError) as exc:
        raise BackupError("Manifesto inválido.") from exc
    if not isinstance(meta, dict) or meta.get("formato") != 1 or meta.get("id") != directory.name:
        raise BackupError("Manifesto não corresponde ao conjunto.")
    stamp = parse_timestamp(meta.get("criado_em"))
    if stamp.strftime("%Y%m%dT%H%M%SZ") != directory.name[7:23]:
        raise BackupError("Data do manifesto não corresponde ao nome do conjunto.")
    if stamp > utcnow() + timedelta(minutes=5):
        raise BackupError("Backup com data futura.")
    entries = meta.get("arquivos")
    if not isinstance(entries, dict) or set(entries) != set(FILES):
        raise BackupError("Manifesto incompleto.")
    for name in FILES:
        if file_entry(directory / name) != entries[name]:
            raise BackupError("Checksum ou tamanho do arquivo criptografado divergente.")
    return meta


@contextmanager
def locked(root):
    fd = os.open(root / ".backup.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BackupError("Outro backup está sendo executado.") from exc
        yield
    finally:
        os.close(fd)


def scan(root):
    valid, invalid = [], []
    for path in sorted(root.iterdir()):
        if not NAME.fullmatch(path.name):
            continue
        try:
            valid.append((path, validated_manifest(path)))
        except (BackupError, OSError, ValueError):
            invalid.append(path.name)
    valid.sort(key=lambda pair: (pair[1]["criado_em"], pair[0].name), reverse=True)
    return valid, invalid


def prune(root, *, days=RETENTION_DAYS, keep=MIN_KEEP, now=None, upload_state=None):
    """Expira somente cópias íntegras com comprovante externo válido e recente.
    A raiz local já deve estar bloqueada pelo gerador.
    """
    root = private_dir(root)
    valid, invalid = scan(root)
    now = now or utcnow()
    cutoff = now - timedelta(days=days)
    candidates = [path for path, meta in valid[max(keep, MIN_KEEP):]
                  if parse_timestamp(meta["criado_em"]) < cutoff]
    removed, retained = [], []
    if not candidates:
        return removed, invalid, retained, False
    # Importação tardia: verificar/preparar no Mac continuam independentes.
    try:
        import backup_externo as external
    except ImportError:
        return removed, invalid, [p.name for p in candidates], True
    if upload_state is None:
        if root != ROOT:
            return removed, invalid, [p.name for p in candidates], True
        upload_state = external.STATE
    with external.retention_read_lock(Path(upload_state)) as acquired:
        if not acquired:
            return removed, invalid, [p.name for p in candidates], True
        for path in candidates:
            if not external.retention_confirmed(path, Path(upload_state), now):
                retained.append(path.name)
                continue
            shutil.rmtree(path)
            removed.append(path.name)
        sync_path(root)
    return removed, invalid, retained, False


def create(root, source, env_path, mfa_path, recipients, *, encrypt=age_file, check_key=None):
    root = private_dir(root)
    regular(recipients)
    # A raiz de backup não recebe arquivos de configuração e não faz parte do repositorio.
    with locked(root), tempfile.TemporaryDirectory(prefix="mensageria-backup-") as temp:
        work = Path(temp)
        created = utcnow().replace(microsecond=0)
        name = "backup-" + created.strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(6)
        env = read_limited(env_path, MAX_SECRET, secret=True)
        key = read_limited(mfa_path, 32, secret=True)
        if not env or len(key) != 32 or regular(mfa_path).st_mode & 0o077:
            raise BackupError("Configuração ou chave MFA inválida.")
        db = work / "banco.sqlite"
        snapshot(source, db)
        if check_key is not None:
            check_key(db, key)
        if env != read_limited(env_path, MAX_SECRET, secret=True) or key != read_limited(mfa_path, 32, secret=True):
            raise BackupError("Configuração mudou durante o backup; execute novamente.")
        binding = {"formato": 1, "id": name, "criado_em": created.isoformat(),
                   "db_sha256": digest(db), "env_sha256": hashlib.sha256(env).hexdigest(),
                   "mfa_sha256": hashlib.sha256(key).hexdigest()}
        archive = work / "configuracao.tar"
        create_secret_tar(archive, env, key, binding)
        # Apenas ciphertext entra na raiz persistente. Publica por rename atômico.
        with tempfile.TemporaryDirectory(dir=root, prefix=".parcial-") as partial:
            stage = Path(partial) / name
            stage.mkdir(mode=0o700)
            encrypt(db, stage / FILES[0], recipients=recipients)
            encrypt(archive, stage / FILES[1], recipients=recipients)
            meta = {"formato": 1, "id": name, "criado_em": created.isoformat(),
                    "arquivos": {n: file_entry(stage / n) for n in FILES}}
            write_private(stage / "manifesto.json", json_bytes(meta))
            validated_manifest(stage)
            sync_path(stage)
            output = root / name
            if output.exists() or output.is_symlink():
                raise BackupError("Colisão de nome de backup.")
            stage.rename(output)
            sync_path(root)
        removed, invalid, retained, deferred = prune(root)
        return {"backup": name, "integridade_sqlite": "ok", "criptografia": "age",
                "bytes": sum(x["bytes"] for x in meta["arquivos"].values()),
                "removidos_por_retencao": len(removed), "conjuntos_invalidos_preservados": invalid,
                "preservados_por_protecao_externa": retained, "rodizio_adiado": deferred}


def decrypt_verified(directory, identity, work, *, decrypt=age_file):
    meta = validated_manifest(directory)
    st = regular(identity)
    if st.st_uid != os.geteuid() or st.st_mode & 0o077:
        raise BackupError("Chave privada deve pertencer ao usuário e ter modo 600.")
    db, archive = work / "banco.sqlite", work / "configuracao.tar"
    decrypt(directory / FILES[0], db, identity=identity)
    decrypt(directory / FILES[1], archive, identity=identity)
    env, key, binding = read_secret_tar(archive)
    expected = {"formato": 1, "id": meta["id"], "criado_em": meta["criado_em"],
                "db_sha256": digest(db), "env_sha256": hashlib.sha256(env).hexdigest(),
                "mfa_sha256": hashlib.sha256(key).hexdigest()}
    if binding != expected:
        raise BackupError("Banco e configuração não pertencem ao mesmo snapshot.")
    return db, env, key, meta, inspect_db(db)


def prepare_db(path, backup_id):
    stamp = utcnow()
    c = sqlite3.connect(path)
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE")
        counts = {}
        for table in ("admin_sessions", "admin_mfa_challenges", "admin_mfa_recovery"):
            counts[table] = c.execute("DELETE FROM " + table).rowcount
        # Backups anteriores a esta etapa não continham esta fila.
        for table in ("admin_password_resets","admin_password_reset_limits","admin_mfa_reset_notices"):
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                counts[table]=c.execute("DELETE FROM "+table).rowcount
        # Reset pendente continua bloqueando a conta, mas o código antigo expira.
        counts["resets_expirados"] = c.execute("UPDATE admin_mfa_resets SET expires_at=0").rowcount
        counts["revisoes_de_sessao"] = c.execute(
            "UPDATE admin_users SET session_version=session_version+1").rowcount
        c.execute("UPDATE admin_mfa_factors SET last_step=MAX(last_step,?)", (int(stamp.timestamp())//30,))
        counts["conjuntos_pausados"] = c.execute(
            "UPDATE campaigns SET status='paused',updated_at=? WHERE status IN ('scheduled','running')",
            (stamp.isoformat(),)).rowcount
        c.execute(HOLD_DDL)
        c.execute("INSERT OR REPLACE INTO recovery_dispatch_hold VALUES (1,?,?)", (backup_id, stamp.isoformat()))
        c.execute("""INSERT INTO admin_audit(username,action,outcome,details,created_at)
            VALUES('recuperacao-local','prepare_restore','success',?,?)""",
            (json.dumps({"backup": backup_id, **counts}, ensure_ascii=False), stamp.isoformat()))
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()
    inspect_db(path)
    sync_path(path)
    return counts


def verify(directory, identity, *, destination=None, decrypt=age_file):
    directory, identity = Path(directory), Path(identity)
    if destination is not None:
        destination = Path(destination)
        if destination.exists() or destination.is_symlink():
            raise BackupError("Destino deve ser um diretório novo, nunca a base de produção.")
        parent = private_dir(destination.parent)
        temp_parent = parent
    else:
        temp_parent = None
    with tempfile.TemporaryDirectory(dir=temp_parent, prefix="mensageria-verificacao-") as tmp:
        work = Path(tmp)
        db, env, key, meta, counts = decrypt_verified(directory, identity, work, decrypt=decrypt)
        report = {"backup": meta["id"], "criado_em": meta["criado_em"],
                  "integridade_sqlite": "ok", "arquivos_autenticados_e_vinculados": True, "contagens": counts}
        if destination is not None:
            stage = work / "recuperacao"
            stage.mkdir(mode=0o700)
            db.rename(stage / "banco.sqlite")
            changes = prepare_db(stage / "banco.sqlite", meta["id"])
            write_private(stage / "configuracao-original.env", env)
            write_private(stage / "admin_mfa.key", key)
            report.update({"modo": "preparacao_isolada", "envios_bloqueados": True, "alteracoes_na_copia": changes})
            write_private(stage / "recuperacao.json", json_bytes(report))
            sync_path(stage)
            if destination.exists() or destination.is_symlink():
                raise BackupError("Destino já existe.")
            stage.rename(destination)
            sync_path(destination.parent)
        return report


def check_mfa_key(db, key):
    # Apenas criar, no servidor; verificação criptográfica da chave com os fatores
    # reais do snapshot, sem imprimir os segredos.
    from conasems.mensageria.services.mfa import unseal
    conn = ro_connection(db)
    try:
        for user_id, box in conn.execute("SELECT user_id,secret_box FROM admin_mfa_factors"):
            try:
                unseal(key, user_id, box)
            except Exception as exc:
                raise BackupError("Chave MFA não corresponde ao banco.") from exc
    finally:
        conn.close()


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    new = sub.add_parser("criar")
    new.add_argument("--diretorio", type=Path, default=ROOT)
    new.add_argument("--destinatarios", type=Path, default=RECIPIENTS)
    listing = sub.add_parser("listar")
    listing.add_argument("--diretorio", type=Path, default=ROOT)
    listing.add_argument("--ultimo", action="store_true")
    for cmd in ("verificar", "preparar"):
        a = sub.add_parser(cmd)
        a.add_argument("backup", type=Path)
        a.add_argument("--identidade", type=Path, required=True)
        if cmd == "preparar":
            a.add_argument("--destino", type=Path, required=True)
    a = p.parse_args()
    try:
        if a.cmd == "criar":
            from conasems.mensageria.storage import get_db_path
            from conasems.mensageria.services.mfa import key_path
            result = create(a.diretorio, get_db_path(), Path(".env"), key_path(), a.destinatarios,
                            check_key=check_mfa_key)
        elif a.cmd == "listar":
            valid, invalid = scan(private_dir(a.diretorio))
            if a.ultimo:
                if not valid:
                    raise BackupError("Nenhum conjunto íntegro localizado.")
                print(valid[0][0].name)
                return 0
            result = {"validos": [m for _, m in valid], "invalidos_preservados": invalid}
        else:
            result = verify(a.backup, a.identidade, destination=getattr(a, "destino", None))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (BackupError, OSError, sqlite3.Error, ValueError, tarfile.TarError) as exc:
        # Não exibir exceções brutas que possam conter nomes, SQL ou valores de configuração.
        print("Falha: " + (str(exc) if isinstance(exc, BackupError) else type(exc).__name__), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

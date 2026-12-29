#!/usr/bin/env python3
"""Transfere somente snapshots cifrados para o bucket institucional.
O serviço de transferência não abre o SQLite nem carrega a configuração da aplicação.
"""
import argparse
import base64
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tarfile
import tempfile

import backup_mensageria as backup

PROJECT = "conasemsmensageria"
BUCKET = "conasemsmensageria-backups"
ACCOUNT = "mensageria-backup@conasemsmensageria.iam.gserviceaccount.com"
STATE = Path("/var/lib/conasems-mensageria-backup-upload")
LIMIT = 8
# Margem de sete dias antes da expiração configurada de 90 dias no GCS.
MAX_RECEIPT_AGE_DAYS = 83
HEX = re.compile(r"[0-9a-f]{64}\Z")


class TransferError(Exception):
    pass


class Collision(TransferError):
    pass


class HashReader:
    def __init__(self, stream):
        self.stream = stream
        self.hash = hashlib.sha256()

    def read(self, size=-1):
        data = self.stream.read(size)
        self.hash.update(data)
        return data


def stamp():
    return backup.utcnow().isoformat()


def atomic_receipt(state, data):
    path = state / (data["backup"] + ".json")
    if not backup.NAME.fullmatch(data["backup"]):
        raise TransferError("Identificador do backup inválido.")
    if path.is_symlink():
        raise TransferError("Registro local não regular.")
    fd, temp = tempfile.mkstemp(prefix=".registro-", dir=state)
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(backup.json_bytes(data))
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
        backup.sync_path(state)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def receipt(state, name):
    p = state / (name + ".json")
    if not p.exists() and not p.is_symlink():
        return None
    try:
        r = json.loads(backup.read_limited(p, backup.MAX_SECRET, secret=True))
        if (not isinstance(r, dict) or r.get("backup") != name or r.get("bucket") != BUCKET
                or r.get("estado") not in ("enviado", "erro")
                or type(r.get("tentativas")) is not int or r["tentativas"] < 1):
            raise ValueError
        if r["estado"] == "enviado":
            if (not HEX.fullmatch(r.get("manifesto_sha256", "")) or not HEX.fullmatch(r.get("sha256", ""))
                    or not str(r.get("geracao", "")).isdigit()
                    or type(r.get("bytes")) is not int or r["bytes"] <= 0
                    or not re.fullmatch(re.escape("backups/" + name) + r"(?:-reenvio-[0-9a-f]{16})?\.tar", r.get("objeto", ""))
                    or len(base64.b64decode(r.get("crc32c", ""), validate=True)) != 4):
                raise ValueError
        return r
    except (ValueError, OSError, TypeError, backup.BackupError) as exc:
        raise TransferError("Registro local inválido; não será substituído automaticamente.") from exc


def manifest_raw(directory):
    backup.private_dir(directory)
    return backup.read_limited(directory / "manifesto.json", backup.MAX_SECRET)


def tar_member(name, length, at, mode=0o600, directory=False):
    info = tarfile.TarInfo(name)
    info.size = length
    info.mtime = at
    info.mode = mode
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    if directory:
        info.type = tarfile.DIRTYPE
    return info


def build_archive(directory, target):
    """Somente os três arquivos previstos; não segue links nem lê o banco bruto."""
    meta = backup.validated_manifest(directory)
    raw = manifest_raw(directory)
    if json.loads(raw) != meta:
        raise TransferError("Manifesto mudou durante a preparação.")
    at = int(backup.parse_timestamp(meta["criado_em"]).timestamp())
    with target.open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            archive.addfile(tar_member(directory.name, 0, at, mode=0o700, directory=True))
            for name in backup.FILES:
                fd = os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as source:
                    st = os.fstat(source.fileno())
                    entry = meta["arquivos"][name]
                    if not stat.S_ISREG(st.st_mode) or st.st_size != entry["bytes"]:
                        raise TransferError("Arquivo do backup mudou durante a preparação.")
                    reader = HashReader(source)
                    archive.addfile(tar_member(directory.name + "/" + name, st.st_size, at), reader)
                    if reader.hash.hexdigest() != entry["sha256"] or source.read(1):
                        raise TransferError("Checksum do arquivo mudou durante a preparação.")
            archive.addfile(tar_member(directory.name + "/manifesto.json", len(raw), at), io.BytesIO(raw))
        out.flush()
        os.fsync(out.fileno())
    if manifest_raw(directory) != raw:
        raise TransferError("Manifesto mudou durante a preparação.")
    return hashlib.sha256(raw).hexdigest()


def archive_checks(path):
    import google_crc32c
    checksum = google_crc32c.Checksum()
    sha = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        for part in iter(lambda: f.read(1024 * 1024), b""):
            checksum.update(part)
            sha.update(part)
            size += len(part)
    return {"sha256": sha.hexdigest(),
            "crc32c": base64.b64encode(checksum.digest()).decode("ascii"),
            "bytes": size}


SYSTEMD_CREDENTIAL = Path("/run/credentials/conasems-mensageria-backup-upload.service/gcs.json")


def credential_mode_allowed(path, st, parent=None):
    # LoadCredential pode usar ACL nominal para o usuário da unidade: o modo
    # 0440 apresenta a máscara da ACL, mesmo com group::--- e other::---.
    # Reconhecer SOMENTE o caminho administrado pelo systemd, de root, sem
    # escrita e sem acesso a outros. Não aceitar 0440 de arquivos arbitrários.
    if not stat.S_ISREG(st.st_mode):
        return False
    if not st.st_mode & 0o077:
        return True
    path = Path(path)
    if (path != SYSTEMD_CREDENTIAL
            or os.environ.get("CREDENTIALS_DIRECTORY") != str(SYSTEMD_CREDENTIAL.parent)
            or (st.st_uid, st.st_gid) != (0, 0)
            or stat.S_IMODE(st.st_mode) != 0o440):
        return False
    directory = parent if parent is not None else path.parent.lstat()
    return (stat.S_ISDIR(directory.st_mode)
            and (directory.st_uid, directory.st_gid) == (0, 0)
            and stat.S_IMODE(directory.st_mode) in (0o500, 0o550))


def credential_info(path):
    st = backup.regular(path)
    if not credential_mode_allowed(path, st):
        raise TransferError("Credencial do serviço não é privada.")
    data = json.loads(backup.read_limited(path, backup.MAX_SECRET, secret=True))
    if (not isinstance(data, dict)
            or data.get("type") != "service_account"
            or data.get("project_id") != PROJECT
            or data.get("client_email") != ACCOUNT
            or data.get("token_uri") != "https://oauth2.googleapis.com/token"
            or data.get("universe_domain", "googleapis.com") != "googleapis.com"
            or not data.get("private_key")):
        raise TransferError("Credencial não pertence à conta de backup esperada.")
    return data


class GCSWriter:
    def __init__(self, bucket, collision_error):
        self.bucket = bucket
        self.collision_error = collision_error

    @classmethod
    def from_credential(cls, path):
        data = credential_info(path)
        from google.api_core.exceptions import PreconditionFailed
        from google.cloud import storage
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_info(
            data, scopes=["https://www.googleapis.com/auth/devstorage.read_write"])
        client = storage.Client(project=PROJECT, credentials=creds)
        return cls(client.bucket(BUCKET), PreconditionFailed)

    def put(self, path, name, checks, backup_id):
        blob = self.bucket.blob(name, chunk_size=8 * 1024 * 1024)
        metadata = {"sha256": checks["sha256"], "backup_id": backup_id}
        blob.metadata = metadata
        try:
            blob.upload_from_filename(
                str(path), content_type="application/x-tar",
                if_generation_match=0, checksum="crc32c",
                crc32c_checksum_value=checks["crc32c"], timeout=(10, 120))
        except self.collision_error as exc:
            raise Collision("Objeto já existe; não será substituído.") from exc
        generation = str(blob.generation or "")
        if (blob.size != checks["bytes"] or blob.crc32c != checks["crc32c"]
                or blob.metadata != metadata or not generation.isdigit()):
            raise TransferError("Resposta do Cloud Storage não confirmou a integridade esperada.")
        # A resposta do upload contém a geração e o checksum.
        # A SDK pode tentar apagar um upload corrompido; o IAM de criação não permite.
        return {"objeto": name, "geracao": generation, **checks}


def upload_one(directory, writer, *, checksum=archive_checks):
    with tempfile.TemporaryDirectory(prefix="mensageria-gcs-") as temp:
        target = Path(temp) / "backup.tar"
        manifest_hash = build_archive(directory, target)
        checks = checksum(target)
        prefix = "backups/" + directory.name
        try:
            info = writer.put(target, prefix + ".tar", checks, directory.name)
        except Collision:
            # Só a existência de um objeto não comprova um envio bem-sucedido.
            # Se o upload anterior foi concluído sem recibo (p.ex. queda de rede),
            # criamos outra cópia imutável; nunca sobrescrevemos a existente.
            info = writer.put(target, prefix + "-reenvio-" + secrets.token_hex(8) + ".tar",
                              checks, directory.name)
        if (info.get("bytes") != checks["bytes"] or info.get("sha256") != checks["sha256"]
                or info.get("crc32c") != checks["crc32c"]
                or not str(info.get("geracao", "")).isdigit()
                or not re.fullmatch(re.escape(prefix) + r"(?:-reenvio-[0-9a-f]{16})?\.tar", info.get("objeto", ""))):
            raise TransferError("Confirmação de envio incompleta.")
        return {**info, "manifesto_sha256": manifest_hash}


def directories(root):
    return sorted((p for p in backup.private_dir(root).iterdir()
                   if backup.NAME.fullmatch(p.name)), reverse=True)


def confirmed(directory, record):
    if record is None or record["estado"] != "enviado":
        return False
    if hashlib.sha256(manifest_raw(directory)).hexdigest() != record["manifesto_sha256"]:
        raise TransferError("O manifesto de um backup já enviado foi alterado; preserve o registro.")
    return True


@contextmanager
def retention_read_lock(state):
    """O rodízio nunca cria nem modifica registros ou bloqueios do uploader."""
    fd = None
    acquired = False
    try:
        try:
            backup.private_dir(state)
            fd = os.open(state / ".backup.lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            st = os.fstat(fd)
            if (stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid()
                    and not st.st_mode & 0o077):
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                acquired = True
        except (OSError, backup.BackupError):
            pass
        yield acquired
    finally:
        if fd is not None:
            os.close(fd)


def backup_created(name):
    return datetime.strptime(name[7:23], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def retention_confirmed(directory, state, now):
    """Comprovante vinculado ao manifesto, sem alegar existência remota atual."""
    try:
        backup.private_dir(state)
        st = backup.regular(state / (directory.name + ".json"))
        if st.st_uid != os.geteuid() or st.st_mode & 0o077:
            return False
        record = receipt(state, directory.name)
        if not confirmed(directory, record):
            return False
        at = backup.parse_timestamp(record.get("confirmado_em"))
        return (backup_created(directory.name) <= at <= now
                and now - at < timedelta(days=MAX_RECEIPT_AGE_DAYS))
    except (TransferError, backup.BackupError, OSError, ValueError, TypeError):
        return False


def run_upload(root, state, writer, *, checksum=archive_checks, limit=LIMIT):
    backup.private_dir(state)
    report = {"bucket": BUCKET, "enviados": [], "ja_enviados": 0,
              "falhas": [], "nao_tentados": 0, "sem_backups": False}
    with backup.locked(state):
        paths = directories(root)
        report["sem_backups"] = not paths
        attempts = 0
        for directory in paths:
            try:
                old = receipt(state, directory.name)
                if confirmed(directory, old):
                    report["ja_enviados"] += 1
                    continue
            except (TransferError, backup.BackupError, OSError, ValueError) as exc:
                report["falhas"].append({"backup": directory.name, "tipo": type(exc).__name__})
                continue
            if attempts >= limit:
                report["nao_tentados"] += 1
                continue
            attempts += 1
            record = {"backup": directory.name, "bucket": BUCKET, "tentativas":
                      (old["tentativas"] if old else 0) + 1, "ultima_tentativa": stamp()}
            try:
                info = upload_one(directory, writer, checksum=checksum)
                record.update(info, estado="enviado", confirmado_em=stamp())
            except Exception as exc:
                # Não copiar texto de exceção de API, URLs, cabeçalhos, tokens ou chaves.
                record.update(estado="erro", erro=type(exc).__name__)
                report["falhas"].append({"backup": directory.name, "tipo": record["erro"]})
            atomic_receipt(state, record)
            if record["estado"] == "enviado":
                report["enviados"].append(record)
    return report


def status(root, state, *, now=None):
    now = now or backup.utcnow()
    backup.private_dir(state)
    report = {"bucket": BUCKET, "enviados_locais": 0, "pendentes": 0, "erros": [],
              "ultimo_envio_confirmado": None, "registros_historicos": 0,
              "retencao_sem_confirmacao": 0}
    local_names = set()
    paths = directories(root)
    report["ultimo_backup_local"] = paths[0].name if paths else None
    for directory in paths:
        local_names.add(directory.name)
        try:
            if (backup_created(directory.name) < now - timedelta(days=backup.RETENTION_DAYS)
                    and not retention_confirmed(directory, state, now)):
                report["retencao_sem_confirmacao"] += 1
        except ValueError:
            report["retencao_sem_confirmacao"] += 1
        try:
            record = receipt(state, directory.name)
            if confirmed(directory, record):
                report["enviados_locais"] += 1
            else:
                report["pendentes"] += 1
                if record and record["estado"] == "erro":
                    report["erros"].append({"backup": directory.name, "tipo": record.get("erro")})
        except (TransferError, backup.BackupError, OSError, ValueError) as exc:
            report["pendentes"] += 1
            report["erros"].append({"backup": directory.name, "tipo": type(exc).__name__})
    for path in sorted(state.glob("backup-*.json"), reverse=True):
        if not backup.NAME.fullmatch(path.stem):
            continue
        try:
            record = receipt(state, path.stem)
            if record and record["estado"] == "enviado":
                report["registros_historicos"] += 1
                if (report["ultimo_envio_confirmado"] is None or
                        record["backup"] > report["ultimo_envio_confirmado"]["backup"]):
                    report["ultimo_envio_confirmado"] = record
            elif record and path.stem not in local_names:
                # O local expirou sem recibo de transferência; exige revisão.
                report["erros"].append({"backup": path.stem, "tipo": "local_expirado_sem_confirmacao"})
        except (TransferError, backup.BackupError, OSError, ValueError):
            if path.stem not in local_names:
                report["erros"].append({"backup": path.stem, "tipo": "registro_invalido"})
    latest = report["ultimo_envio_confirmado"]
    if latest:
        at = datetime.strptime(latest["backup"][7:23], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        report["idade_ultimo_backup_confirmado_horas"] = round(max(0, (now - at).total_seconds() / 3600), 2)
    else:
        report["idade_ultimo_backup_confirmado_horas"] = None
    age = report["idade_ultimo_backup_confirmado_horas"]
    report["alerta"] = bool(age is None or age > 8 or report["erros"] or report["retencao_sem_confirmacao"] or not paths)
    report["verificacao_remota"] = False  # histórico de confirmação de upload, não inventário do bucket
    return report


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cmd", choices=("enviar", "status"))
    args = parser.parse_args()
    try:
        if args.cmd == "status":
            report = status(backup.ROOT, STATE)
            code = 0
        else:
            base = os.environ.get("CREDENTIALS_DIRECTORY")
            if not base:
                raise TransferError("Execute o envio pelo serviço systemd de backup externo.")
            writer = GCSWriter.from_credential(Path(base) / "gcs.json")
            report = run_upload(backup.ROOT, STATE, writer)
            code = int(bool(report["falhas"] or report["sem_backups"]))
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return code
    except Exception as exc:
        print("Falha: " + (str(exc) if isinstance(exc, TransferError) else type(exc).__name__),
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

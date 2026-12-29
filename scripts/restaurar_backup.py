#!/usr/bin/env python3
"""Recuperação supervisionada. Empacotar no Mac; planejar e promover no servidor.

A identidade age permanece fora do servidor. A promoção exige confirmação;
nenhum serviço é reativado até o comando separado retomar. Não libera envios.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import uuid

import backup_mensageria as backup

ROOT = Path("/opt/conasems.mensageria")
BASE = Path("/var/lib/conasems-mensageria-restauracao")
DB = ROOT / "data/mensageria.db"
KEY = ROOT / "data/.admin_mfa.key"
ENV = ROOT / ".env"
MARKER = BASE / "em-andamento"
CONF_DIR = Path("/etc/systemd/system")
PREFIX = "conasems-mensageria"
TIMERS = tuple(PREFIX + "-" + x + ".timer" for x in
               ("limits", "templates", "analytics", "backup", "backup-upload", "monitor", "password-reset", "updates", "apt-update"))
WEB, WORKER, DISPATCH = (PREFIX + s + ".service" for s in ("", "-worker", "-dispatcher"))
SERVICES = (WEB, WORKER, DISPATCH) + tuple(t.replace(".timer", ".service") for t in TIMERS)
PATHS = (PREFIX+"-updates.path",)
UNITS = TIMERS + PATHS + SERVICES
FLAGS = ("MENSAGERIA_DISPATCHER_ENABLED", "MENSAGERIA_INBOX_REPLY_ENABLED",
         "MENSAGERIA_INBOX_REPLY_STAFF_ENABLED", "MENSAGERIA_SMTP_ENABLED",
         "MENSAGERIA_ALERTS_ENABLED", "MENSAGERIA_PASSWORD_RESET_ENABLED")
PACKAGE_NAMES = ("manifesto.json", "banco.sqlite", "admin_mfa.key")
LIMIT_DB = 4 * 1024**3
LIMIT_PACKAGE = LIMIT_DB + 1024**2
HEX = re.compile(r"[0-9a-f]{64}\Z")
JOB_ID = re.compile(r"restauracao-[0-9a-f]{32}\Z")
GATE_NAME = "90-conasems-restauracao.conf"


class RestoreError(Exception):
    pass


def fail(text):
    raise RestoreError(text)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def secure_file(path, *, owners=None, limit=None):
    st = Path(path).lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_mode & 0o077
            or (owners is not None and st.st_uid not in owners)
            or (limit is not None and st.st_size > limit)):
        fail("Arquivo privado inválido, tamanho excessivo ou link inesperado.")
    return st


def atomic_bytes(path, data, *, mode=0o600, uid=None, gid=None):
    path = Path(path)
    fd, temp = tempfile.mkstemp(prefix=".restauracao-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            if uid is not None:
                os.fchown(out.fileno(), uid, gid)
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
        os.replace(temp, path)
        backup.sync_path(path.parent)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def atomic_copy(source, target, *, mode=0o600, uid=None, gid=None):
    target = Path(target)
    fd, temp = tempfile.mkstemp(prefix=".restauracao-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as out, Path(source).open("rb") as inp:
            shutil.copyfileobj(inp, out, 1024*1024)
            out.flush()
            if uid is not None:
                os.fchown(out.fileno(), uid, gid)
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
        os.replace(temp, target)
        backup.sync_path(target.parent)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def assert_standalone(db):
    if any(Path(str(db) + s).exists() or Path(str(db) + s).is_symlink()
           for s in ("-wal", "-shm", "-journal")):
        fail("A cópia de recuperação possui arquivos auxiliares SQLite.")


def inspect_candidate(db, key, backup_id, *, check_key=None, initial=True):
    secure_file(db, limit=LIMIT_DB)
    if secure_file(key, limit=32).st_size != 32:
        fail("Chave MFA inválida.")
    if initial:
        assert_standalone(db)
    counts = backup.inspect_db(db)
    conn = backup.ro_connection(db)
    try:
        hold = conn.execute("SELECT id,source_backup FROM recovery_dispatch_hold").fetchall()
        if hold != [(1, backup_id)]:
            fail("Banco não preparado ou bloqueio de recuperação divergente.")
        if conn.execute("SELECT COUNT(*) FROM admin_users WHERE role='admin' AND active=1").fetchone()[0] < 1:
            fail("A cópia não possui administrador ativo.")
        if initial:
            for table in ("admin_sessions", "admin_mfa_challenges", "admin_mfa_recovery"):
                if conn.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone():
                    fail("A cópia ainda contém sessões, desafios ou códigos antigos.")
            for table in ("admin_password_resets","admin_password_reset_limits","admin_mfa_reset_notices"):
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                    if conn.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone():
                        fail("A cópia contém solicitações antigas de recuperação de senha.")
            if conn.execute("SELECT 1 FROM admin_mfa_resets WHERE expires_at>0 LIMIT 1").fetchone():
                fail("A cópia contém redefinições MFA não expiradas.")
        if conn.execute("SELECT 1 FROM campaigns WHERE status IN ('scheduled','running') LIMIT 1").fetchone():
            fail("A cópia ainda contém envios ativos.")
    finally:
        conn.close()
    if check_key is not None:
        check_key(db, key.read_bytes())
    return counts


def package(prepared, target):
    prepared = backup.private_dir(prepared)
    target = Path(target)
    backup.private_dir(target.parent)
    if target.exists() or target.is_symlink():
        fail("O destino já existe.")
    report_path = prepared / "recuperacao.json"
    secure_file(report_path, owners={os.geteuid()}, limit=128*1024)
    report = json.loads(report_path.read_text())
    if not isinstance(report,dict):
        fail("Relatório de preparação inválido.")
    source = report.get("backup")
    if (not isinstance(source, str) or not backup.NAME.fullmatch(source)
            or report.get("modo") != "preparacao_isolada"
            or report.get("envios_bloqueados") is not True
            or report.get("arquivos_autenticados_e_vinculados") is not True):
        fail("Use uma cópia preparada por backup_mensageria.py preparar.")
    stamp = backup.parse_timestamp(report.get("criado_em"))
    if stamp.strftime("%Y%m%dT%H%M%SZ") != source[7:23]:
        fail("Data do backup divergente.")
    db, key = prepared / "banco.sqlite", prepared / "admin_mfa.key"
    secure_file(db, owners={os.geteuid()}, limit=LIMIT_DB)
    secure_file(key, owners={os.geteuid()}, limit=32)
    counts = inspect_candidate(db, key, source)
    meta = {"formato":1, "backup":source, "criado_em":report["criado_em"],
            "arquivos":{p.name:backup.file_entry(p) for p in (db,key)}}
    # Criar no mesmo diretório, publicar sem sobrescrever e sem incluir .env.
    temp = target.parent / (".pacote-" + uuid.uuid4().hex)
    try:
        with temp.open("xb") as out:
            os.fchmod(out.fileno(), 0o600)
            with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as archive:
                content = backup.json_bytes(meta)
                item = tarfile.TarInfo("manifesto.json")
                item.mode, item.size = 0o600, len(content)
                archive.addfile(item, io.BytesIO(content))
                for path in (db,key):
                    with path.open("rb") as f:
                        item = tarfile.TarInfo(path.name)
                        item.mode, item.size = 0o600, path.stat().st_size
                        archive.addfile(item, f)
            out.flush()
            os.fsync(out.fileno())
        # Validar o pacote realmente produzido, inclusive se a origem mudou.
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".conferir-") as work:
            read_package(temp, backup.digest(temp), Path(work))
        os.link(temp,target)
        backup.sync_path(target.parent)
    finally:
        temp.unlink(missing_ok=True)
    return {"backup":source,"pacote":target.name,"sha256":backup.digest(target),
            "contagens":counts,"inclui_configuracao_env":False,
            "aviso":"Pacote contém banco e chave MFA em texto claro. Transferir por SSH e proteger o armazenamento."}


def read_package(path, expected, work, *, check_key=None):
    if not isinstance(expected,str) or not HEX.fullmatch(expected):
        fail("Informe SHA-256 do pacote, obtido no Mac.")
    path, work = Path(path), backup.private_dir(work)
    # Copiar com descritor sem seguir links, e validar o hash da cópia privada.
    dest = work / "pacote.tar"
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as inp:
        st = os.fstat(inp.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_mode & 0o077 or not 0 < st.st_size <= LIMIT_PACKAGE:
            fail("Pacote deve ser arquivo regular privado, sem links.")
        h = hashlib.sha256()
        written = 0
        with dest.open("xb") as out:
            os.fchmod(out.fileno(),0o600)
            for chunk in iter(lambda: inp.read(1024*1024),b""):
                written += len(chunk)
                if written > LIMIT_PACKAGE:
                    fail("Pacote acima do limite.")
                h.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if written != st.st_size or h.hexdigest() != expected:
            fail("SHA-256 do pacote não corresponde ao valor conferido no Mac.")
    extracted = set()
    with tarfile.open(dest, "r:") as archive:
        for item in archive:
            cap = {"manifesto.json":128*1024,"banco.sqlite":LIMIT_DB,"admin_mfa.key":32}.get(item.name)
            if cap is None or item.name in extracted or not item.isfile() or not 0 < item.size <= cap:
                fail("Pacote com membro inesperado, duplicado ou inválido.")
            stream = archive.extractfile(item)
            if stream is None:
                fail("Arquivo do pacote indisponível.")
            with stream, (work/item.name).open("xb") as out:
                os.fchmod(out.fileno(),0o600)
                shutil.copyfileobj(stream,out,1024*1024)
                out.flush()
                os.fsync(out.fileno())
            extracted.add(item.name)
    if extracted != set(PACKAGE_NAMES):
        fail("Pacote incompleto.")
    meta = json.loads((work/"manifesto.json").read_text())
    if not isinstance(meta,dict):
        fail("Manifesto inválido.")
    source = meta.get("backup")
    if (meta.get("formato") != 1 or not isinstance(source,str)
            or not backup.NAME.fullmatch(source)):
        fail("Manifesto inválido.")
    stamp = backup.parse_timestamp(meta.get("criado_em"))
    if stamp.strftime("%Y%m%dT%H%M%SZ") != source[7:23] or stamp > backup.utcnow():
        fail("Data de backup inválida.")
    actual = {name:backup.file_entry(work/name) for name in ("banco.sqlite","admin_mfa.key")}
    if actual != meta.get("arquivos"):
        fail("Hashes internos divergentes.")
    counts = inspect_candidate(work/"banco.sqlite",work/"admin_mfa.key",source,check_key=check_key)
    dest.unlink()
    return meta, counts


def schema(db):
    conn = backup.ro_connection(db)
    try:
        return conn.execute("""SELECT type,name,tbl_name,sql FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_%' AND tbl_name<>'recovery_dispatch_hold'
            ORDER BY type,name""").fetchall(), conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def disabled_env(data):
    # dotenv apenas no servidor, via venv da aplicação. Nunca imprimir valores.
    from dotenv import dotenv_values
    original = data.decode("utf-8")
    parsed = dotenv_values(stream=io.StringIO(original),interpolate=False)
    result = original
    for flag in FLAGS:
        pattern = re.compile(r"(?m)^[ \t]*(?:export[ \t]+)?" + flag + r"[ \t]*=[^\r\n]*")
        result, n = pattern.subn(flag + "=false",result)
        if n == 0:
            result = result.rstrip("\r\n") + "\n" + flag + "=false\n"
    after = dotenv_values(stream=io.StringIO(result),interpolate=False)
    if (any(after.get(k) != "false" for k in FLAGS)
            or {k:v for k,v in parsed.items() if k not in FLAGS}
            != {k:v for k,v in after.items() if k not in FLAGS}):
        fail("Não foi possível desabilitar envios preservando a configuração.")
    return result.encode("utf-8")


def environment_layout(data, db=DB, key=KEY, root=ROOT):
    from dotenv import dotenv_values
    values = dotenv_values(stream=io.StringIO(data.decode()),interpolate=False)
    configured = values.get("MENSAGERIA_DB_PATH") or "./data/mensageria.db"
    key_config = values.get("MENSAGERIA_ADMIN_MFA_KEY_FILE") or str(db.parent/".admin_mfa.key")
    if (root/Path(configured)).resolve() != db or (root/Path(key_config)).resolve() != key:
        fail("Caminhos personalizados não suportados; revisar manualmente a recuperação.")
    return values


def preflight():
    if os.geteuid() != 0:
        fail("A operação no servidor exige sudo e o Python do venv da plataforma.")
    user = pwd.getpwnam("mensageria")
    if Path.cwd() != ROOT or ROOT.resolve() != ROOT or DB.parent.resolve() != DB.parent:
        fail("Execute na raiz da instalação padrão.")
    st = DB.parent.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != user.pw_uid or st.st_mode & 0o077:
        fail("Diretório de dados não é privado do usuário do serviço.")
    # O banco já está sob diretório 700; aceitar modos legados de leitura,
    # mas nunca gravação por grupo/terceiros. A cópia promovida será 600.
    db_st = DB.lstat()
    if (not stat.S_ISREG(db_st.st_mode) or db_st.st_nlink != 1
            or db_st.st_uid != user.pw_uid or db_st.st_mode & 0o022
            or not 0 < db_st.st_size <= LIMIT_DB):
        fail("Banco atual não é arquivo regular privativo do serviço ou excede 4 GiB.")
    if secure_file(KEY,owners={user.pw_uid},limit=32).st_size != 32:
        fail("Chave MFA atual inválida.")
    st = ENV.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_mode & 0o007:
        fail(".env atual inválido ou acessível a terceiros.")
    data = backup.read_limited(ENV,backup.MAX_SECRET,secret=True)
    environment_layout(data)
    disabled_env(data)
    backup.regular(backup.RECIPIENTS)
    return user.pw_uid,user.pw_gid


def ctl(*args,timeout=180):
    proc = subprocess.run(["/usr/bin/systemctl",*args],stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,text=True,timeout=timeout,check=False)
    if proc.returncode:
        fail("systemd recusou a operação: " + args[0])
    return proc.stdout


def unit_states():
    result = {}
    for unit in UNITS:
        values = dict(line.split("=",1) for line in ctl("show",unit,"-p","LoadState","-p","ActiveState").splitlines() if "=" in line)
        if values.get("LoadState") != "loaded" or "ActiveState" not in values:
            fail("Unidade não instalada ou indisponível: " + unit)
        result[unit] = values["ActiveState"]
    # Ausência de unidades extras que possam acessar a base.
    for line in ctl("list-unit-files",PREFIX+"*","--no-legend","--no-pager").splitlines():
        parts = line.split()
        if parts and parts[0].endswith((".service",".timer",".path")) and parts[0] not in UNITS:
            fail("Unidade adicional não prevista: " + parts[0])
    return result


def gate_text():
    return ("# Controle de manutenção da recuperação da Mensageria.\n"
            "[Unit]\nConditionPathExists=!" + str(MARKER) + "\n").encode()


def install_gates():
    for unit in UNITS:
        folder = CONF_DIR / (unit+".d")
        if folder.is_symlink():
            fail("Diretório de drop-in inesperado.")
        folder.mkdir(mode=0o755,exist_ok=True)
        path = folder/GATE_NAME
        if path.exists() or path.is_symlink():
            if path.is_symlink() or path.read_bytes()!=gate_text():
                fail("Drop-in de restauração divergente.")
        else:
            atomic_bytes(path,gate_text(),mode=0o644)
    ctl("daemon-reload")
    for unit in UNITS:
        output=ctl("show",unit,"-p","DropInPaths","--value")
        if str(CONF_DIR/(unit+".d")/GATE_NAME) not in output.split():
            fail("Drop-in de manutenção não reconhecido: "+unit)


def stop_all():
    ctl("stop",*TIMERS,*PATHS,timeout=300)
    ctl("stop",*SERVICES,timeout=4200)
    if any(v not in ("inactive","failed") for v in unit_states().values()):
        fail("Ainda há serviço ou timer em execução.")


def live_files(db):
    return [db] + [Path(str(db)+s) for s in ("-wal","-shm","-journal")]


def no_open_db(db):
    paths = {str(p) for p in live_files(db)}
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal() or int(proc.name)==os.getpid():
            continue
        try:
            for fd in (proc/"fd").iterdir():
                try:
                    link = os.readlink(fd).removesuffix(" (deleted)")
                    if link in paths:
                        fail("Processo ainda mantém o banco aberto. PID: " + proc.name)
                except FileNotFoundError:
                    continue
        except (FileNotFoundError,ProcessLookupError,NotADirectoryError):
            continue


@contextmanager
def exclusive_dispatch(uid,gid, db=DB):
    lock = db.parent/"dispatcher.lock"
    fd = os.open(lock,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:
            fail("Lock do dispatcher inválido.")
        os.fchown(fd,uid,gid)
        os.fchmod(fd,0o600)
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def clear_sidecars(db):
    for f in live_files(db)[1:]:
        if f.exists() or f.is_symlink():
            backup.regular(f)
            f.unlink()
    backup.sync_path(db.parent)


def normalize_sidecars(db,uid,gid):
    # Uma conexão SQLite somente leitura pode criar WAL/SHM quando ainda
    # existem transações no WAL. Nunca remover sem snapshot; devolver acesso
    # ao serviço somente após parar todos os processos.
    for f in live_files(db)[1:]:
        if f.exists() or f.is_symlink():
            st=backup.regular(f)
            if st.st_nlink!=1:
                fail("Arquivo auxiliar SQLite com vínculo inesperado.")
            os.chown(f,uid,gid,follow_symlinks=False)
            os.chmod(f,0o600)
    backup.sync_path(db.parent)


def file_attrs(path):
    st = path.stat()
    return {"mode":stat.S_IMODE(st.st_mode),"uid":st.st_uid,"gid":st.st_gid}


def save_state(job,state,phase):
    state["fase"]=phase
    state["atualizado_em"]=now()
    atomic_bytes(job/"estado.json",backup.json_bytes(state))


def active_job():
    backup.private_dir(BASE)
    if not MARKER.is_file() or MARKER.is_symlink():
        fail("Nenhuma recuperação em manutenção.")
    name = MARKER.read_text().strip()
    if not JOB_ID.fullmatch(name):
        fail("Marcador de recuperação inválido.")
    job = backup.private_dir(BASE/name)
    state = json.loads((job/"estado.json").read_text())
    if state.get("id") != name:
        fail("Estado de recuperação divergente.")
    return job,state


@contextmanager
def operation_lock():
    BASE.mkdir(mode=0o700,exist_ok=True)
    backup.private_dir(BASE)
    with backup.locked(BASE):
        yield


def preserve(job,state,uid,gid, *, db=DB, key=KEY, env=ENV, encrypt=backup.age_file, check_key=backup.check_mfa_key):
    old = job/"original"
    old.mkdir(mode=0o700)
    # Snapshot SQLite inclui transações confirmadas no WAL.
    counts = backup.snapshot(db,old/"banco.sqlite")
    atomic_copy(key,old/"admin_mfa.key")
    atomic_copy(env,old/"configuracao.env")
    check_key(old/"banco.sqlite",(old/"admin_mfa.key").read_bytes())
    # Backup cifrado de segurança independente do conjunto a restaurar.
    encrypted = job/"backup-seguranca"
    encrypted.mkdir(mode=0o700)
    result = backup.create(encrypted,old/"banco.sqlite",old/"configuracao.env",
                           old/"admin_mfa.key",backup.RECIPIENTS,encrypt=encrypt,check_key=check_key)
    state["backup_seguranca"]=result["backup"]
    state["contagens_anteriores"]=counts
    state["env_attrs"]=file_attrs(env)
    state["uid"],state["gid"]=uid,gid
    backup.sync_path(old)
    save_state(job,state,"original_preservado")


def swap(job,state,stage,meta, *, db=DB,key=KEY,env=ENV,check_key=backup.check_mfa_key):
    old = job/"original"
    if schema(old/"banco.sqlite") != schema(stage/"banco.sqlite"):
        fail("Esquema divergente. Restaure com a versão compatível da plataforma em homologação.")
    # Reinvalidar credenciais temporárias no instante da promoção.
    backup.prepare_db(stage/"banco.sqlite",meta["backup"])
    counts = inspect_candidate(stage/"banco.sqlite",stage/"admin_mfa.key",meta["backup"],check_key=check_key)
    safe_env = disabled_env((old/"configuracao.env").read_bytes())
    save_state(job,state,"troca_iniciada")
    atomic_bytes(env,safe_env,**state["env_attrs"])
    clear_sidecars(db)
    atomic_copy(stage/"banco.sqlite",db,uid=state["uid"],gid=state["gid"])
    atomic_copy(stage/"admin_mfa.key",key,uid=state["uid"],gid=state["gid"])
    inspect_candidate(db,key,meta["backup"],check_key=check_key)
    state["contagens_restauradas"]=counts
    save_state(job,state,"promovida")


def rollback(job,state, *, db=DB,key=KEY,env=ENV,check_key=backup.check_mfa_key):
    old = job/"original"
    backup.inspect_db(old/"banco.sqlite")
    check_key(old/"banco.sqlite",(old/"admin_mfa.key").read_bytes())
    safe_env = disabled_env((old/"configuracao.env").read_bytes())
    save_state(job,state,"reversao_iniciada")
    atomic_bytes(env,safe_env,**state["env_attrs"])
    clear_sidecars(db)
    atomic_copy(old/"banco.sqlite",db,uid=state["uid"],gid=state["gid"])
    atomic_copy(old/"admin_mfa.key",key,uid=state["uid"],gid=state["gid"])
    backup.inspect_db(db)
    check_key(db,key.read_bytes())
    save_state(job,state,"revertida")


def promote(path,sha):
    uid,gid = preflight()
    with operation_lock():
        if MARKER.exists() or MARKER.is_symlink():
            fail("Há uma recuperação em manutenção. Consulte status primeiro.")
        job = BASE/("restauracao-"+uuid.uuid4().hex)
        job.mkdir(mode=0o700)
        stage = job/"candidato"
        stage.mkdir(mode=0o700)
        try:
            meta,counts = read_package(path,sha,stage,check_key=backup.check_mfa_key)
            states = unit_states()
            # Espaço para o original, seu backup cifrado, temporários e novo banco.
            if shutil.disk_usage(BASE).free < 5*DB.stat().st_size+2*(stage/"banco.sqlite").stat().st_size+64*1024**2:
                fail("Espaço insuficiente para recuperação e reversão.")
            state = {"id":job.name,"backup":meta["backup"],"sha256_pacote":sha,"inicio":now(),
                     "unidades_anteriores":states,"contagens_candidato":counts}
            save_state(job,state,"preparando")
            # Marcador durável antes de instalar contenção e antes de tocar no banco.
            atomic_bytes(MARKER,(job.name+"\n").encode())
        except BaseException:
            if not MARKER.exists():
                shutil.rmtree(job)
            raise
        install_gates()
        stop_all()
        with exclusive_dispatch(uid,gid):
            no_open_db(DB)
            preserve(job,state,uid,gid)
            no_open_db(DB)
            try:
                swap(job,state,stage,meta)
            except BaseException:
                if state["fase"]=="troca_iniciada":
                    rollback(job,state)
                raise
        # Em sucesso ou erro, nunca reativar automaticamente.
        return state


def restore_status():
    if MARKER.is_symlink():
        fail("Marcador de recuperação inválido.")
    if not MARKER.exists():
        result = {"manutencao":False}
        if BASE.exists():
            backup.private_dir(BASE)
            jobs = [p for p in BASE.iterdir() if JOB_ID.fullmatch(p.name) and (p/"estado.json").is_file()]
            if jobs:
                last = max(jobs,key=lambda p: (p/"estado.json").stat().st_mtime_ns)
                state = json.loads((last/"estado.json").read_text())
                result["ultima_restauracao"] = state
                if state.get("fase") == "retomando":
                    result["aviso"] = "Retomada interrompida: verificar unidades e reconciliar antes de nova operação."
        return result
    job,state = active_job()
    return {"manutencao":True,**state}


def reverse():
    uid,gid = preflight()
    with operation_lock():
        job,state = active_job()
        if state["fase"] in ("retomando","retomada","retomada_parcial"):
            fail("Após tentativa de retomada não use reversão antiga; faça nova recuperação reconciliada.")
        install_gates()
        stop_all()
        with exclusive_dispatch(uid,gid):
            no_open_db(DB)
            if state["fase"]=="preparando":
                # Nenhuma troca iniciada; manter base atual e apenas desabilitar saídas.
                atomic_bytes(ENV,disabled_env(ENV.read_bytes()),**file_attrs(ENV))
                save_state(job,state,"abortada_sem_troca")
            elif state["fase"] not in ("abortada_sem_troca","revertida"):
                rollback(job,state)
        return state


def resume():
    uid,gid = preflight()
    with operation_lock():
        job,state = active_job()
        phase=state["fase"]
        if phase not in ("promovida","revertida","abortada_sem_troca","retomando","retomada_parcial"):
            fail("Conclua a promoção ou a reversão antes de retomar.")
        install_gates()
        stop_all()
        no_open_db(DB)
        if disabled_env(ENV.read_bytes()) != ENV.read_bytes():
            # Valores parseáveis equivalentes também são aceitos.
            values=environment_layout(ENV.read_bytes())
            if any(values.get(k)!="false" for k in FLAGS):
                fail("As saídas precisam continuar desabilitadas.")
        backup.inspect_db(DB)
        backup.check_mfa_key(DB,KEY.read_bytes())
        if phase=="promovida" or state.get("resultado_antes_retomada")=="promovida":
            inspect_candidate(DB,KEY,state["backup"],check_key=backup.check_mfa_key,initial=phase=="promovida")
        normalize_sidecars(DB,uid,gid)
        if phase not in ("retomando","retomada_parcial"):
            state["resultado_antes_retomada"]=phase
        # A partir daqui eventos novos podem ser recebidos. Não permitir reversão
        # automática ao snapshot antigo, mesmo se o início de um serviço falhar.
        save_state(job,state,"retomando")
        MARKER.unlink()
        backup.sync_path(BASE)
        targets=[u for u in (WEB,WORKER,*TIMERS,*PATHS)
                 if state["unidades_anteriores"].get(u)=="active"]
        try:
            if targets:
                ctl("start",*targets,timeout=300)
        except BaseException:
            atomic_bytes(MARKER,(job.name+"\n").encode())
            save_state(job,state,"retomada_parcial")
            stop_all()
            raise
        save_state(job,state,"retomada")
        # Retirar apenas as cópias em claro produzidas pela ferramenta; a
        # cópia cifrada e o registro permanecem. Não mexer no pacote enviado.
        for directory in (job/"original",job/"candidato"):
            if directory.is_dir():
                shutil.rmtree(directory)
        backup.sync_path(job)
        return {**state,"servicos_reativados":targets,"dispatcher_reativado":False,
                "saidas_desabilitadas":True}


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    a=sub.add_parser("empacotar")
    a.add_argument("preparado",type=Path)
    a.add_argument("--destino",type=Path,required=True)
    for command in ("planejar","promover"):
        a=sub.add_parser(command)
        a.add_argument("pacote",type=Path)
        a.add_argument("--sha256",required=True)
        if command=="promover":
            a.add_argument("--confirmar",action="store_true",required=True)
    sub.add_parser("status")
    for command in ("retomar","reverter"):
        a=sub.add_parser(command)
        a.add_argument("--confirmar",action="store_true",required=True)
    args=p.parse_args()
    try:
        if args.cmd=="empacotar":
            r=package(args.preparado,args.destino)
        elif args.cmd=="planejar":
            preflight()
            if MARKER.exists() or MARKER.is_symlink():
                fail("Recuperação pendente; consulte status.")
            with tempfile.TemporaryDirectory(prefix="mensageria-planejar-") as work:
                meta,counts=read_package(args.pacote,args.sha256,Path(work),check_key=backup.check_mfa_key)
            r={"modo":"simulacao","backup":meta["backup"],"contagens":counts,
               "unidades":unit_states(),"configuracao_atual_preservada":True,
               "saidas_serao_desabilitadas":list(FLAGS),
               "comparacao_esquema":"após parada e antes da troca",
               "nenhum_servico_foi_alterado":True}
        elif args.cmd=="promover":
            r=promote(args.pacote,args.sha256)
        elif args.cmd=="status":
            if os.geteuid()!=0:
                fail("Execute status com sudo.")
            r=restore_status()
        elif args.cmd=="reverter":
            r=reverse()
        else:
            r=resume()
        print(json.dumps(r,ensure_ascii=False,indent=2))
        return 0
    except (RestoreError,backup.BackupError,OSError,ValueError,TypeError,sqlite3.Error,
            tarfile.TarError,subprocess.SubprocessError,KeyError) as exc:
        # Só mensagens controladas, nunca conteúdo do .env, erros SQL ou SMTP.
        print("Falha: "+(str(exc) if isinstance(exc,(RestoreError,backup.BackupError)) else type(exc).__name__),file=sys.stderr)
        if args.cmd!="empacotar":
            print("Consulte status. Se a manutenção estiver ativa, não inicie serviços manualmente.",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())

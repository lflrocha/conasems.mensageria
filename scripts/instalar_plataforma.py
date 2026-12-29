#!/usr/bin/env python3
"""Provisionamento conservador para Debian 13, somente instalação nova.

planejar não altera o sistema. instalar exige sudo e --confirmar, checkout
limpo na raiz padrão e máquina sem instância anterior. Apenas o serviço web
local é iniciado. HTTPS público exige comando separado. Não envia mensagens.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path("/opt/conasems.mensageria")
VENV = ROOT/"venv"
GCS_VENV = Path("/opt/conasems-backup-gcs-venv")
AUDIT_VENV = Path("/opt/conasems-mensageria-audit-venv")
APT_MANUAL_STAMP = Path("/var/lib/apt/periodic/conasems-mensageria-update-success-stamp")
CONF = Path("/etc/conasems-mensageria")
STATE = CONF/"instalacao.json"
SYSTEMD = Path("/etc/systemd/system")
SITES = Path("/etc/nginx/sites-available")
ENABLED = Path("/etc/nginx/sites-enabled")
NGINX_FILE = SITES/"conasems-mensageria.conf"
NGINX_LINK = ENABLED/NGINX_FILE.name
ACME = Path("/var/www/conasems-mensageria-acme")
HOOK = Path("/etc/letsencrypt/renewal-hooks/deploy/conasems-mensageria-reload")
PREFIX = "conasems-mensageria"
WEB = PREFIX+".service"
TIMERS = tuple(PREFIX+"-"+x+".timer" for x in
               ("limits","templates","analytics","backup","backup-upload","monitor","password-reset","updates","apt-update"))
SERVICES = (WEB,PREFIX+"-worker.service",PREFIX+"-dispatcher.service")+tuple(
    t.replace(".timer",".service") for t in TIMERS)
PATHS = (PREFIX+"-updates.path",)
UNITS = SERVICES+TIMERS+PATHS

# Serviço privilegiado: aceita exclusivamente os modelos fixos revisados.
UPDATES_PATH_MODEL = '[Unit]\nDescription=Conasems Mensageria - solicitações manuais de consulta de pacotes\n\n[Path]\nPathExists=/var/lib/conasems-mensageria-updates/request.pending\nUnit=conasems-mensageria-updates.service\nTriggerLimitIntervalSec=300\nTriggerLimitBurst=3\n\n[Install]\nWantedBy=multi-user.target\n'
APT_UNITS = {
    PREFIX+"-apt-update.service": '[Unit]\nDescription=Conasems Mensageria - Atualizacao das listas APT\nWants=network-online.target\nAfter=network-online.target\n\n[Service]\nType=oneshot\nUser=root\nExecStartPre=/usr/bin/mkdir -p /var/lib/apt/periodic\nExecStart=/usr/bin/apt-get --error-on=any update\nExecStart=/usr/bin/install -o root -g root -m 644 /dev/null /var/lib/apt/periodic/conasems-mensageria-update-success-stamp\nTimeoutStartSec=900\n',
    PREFIX+"-apt-update.timer": '[Unit]\nDescription=Conasems Mensageria - Atualizar listas APT diariamente\n\n[Timer]\nOnCalendar=*-*-* 00:00:00 America/Sao_Paulo\nPersistent=true\nAccuracySec=1s\n\n[Install]\nWantedBy=timers.target\n',
}
STATE_DIRS = tuple(Path("/var/lib")/x for x in
                   (PREFIX+"-backup",PREFIX+"-backup-upload",PREFIX+"-monitor",PREFIX+"-updates"))
PACKAGES = ("python3","python3-venv","python3-pip","python3-dev","build-essential",
            "git","nginx","sqlite3","curl","ca-certificates","age","certbot","openssl",
            "libffi-dev","libssl-dev","acl","iproute2")
FLAGS = ("MENSAGERIA_DISPATCHER_ENABLED","MENSAGERIA_INBOX_REPLY_ENABLED",
         "MENSAGERIA_INBOX_REPLY_STAFF_ENABLED","MENSAGERIA_SMTP_ENABLED",
         "MENSAGERIA_ALERTS_ENABLED","MENSAGERIA_PASSWORD_RESET_ENABLED")
META_EMPTY = ("META_ACCESS_TOKEN","META_PHONE_NUMBER_ID","META_BUSINESS_ID",
              "META_APP_ID","META_WABA_ID")
BLOCKED_PATHS = (ROOT/".env",ROOT/"data",ROOT/"imports",VENV,GCS_VENV,AUDIT_VENV,CONF,
                 NGINX_FILE,NGINX_LINK,ACME,HOOK,*STATE_DIRS,
                 Path("/var/lib/conasems-mensageria-restauracao"))
NAME = re.compile(r"[a-z_][a-z0-9_-]{0,31}\Z")
DOMAIN = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
EMAIL = re.compile(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+\Z")


class InstallError(Exception):
    pass


def fail(msg):
    raise InstallError(msg)


def exists(p):
    return p.exists() or p.is_symlink()


def domain_value(value):
    if not DOMAIN.fullmatch(value or ""):
        fail("Domínio inválido. Informe um nome DNS completo em minúsculas.")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return value
    fail("Informe um domínio, não um IP.")


def os_release(path=Path("/etc/os-release")):
    values = {}
    for line in path.read_text().splitlines():
        if "=" in line:
            k,v=line.split("=",1)
            values[k]=v.strip('"')
    return values


def cmd(args, *, user=None, capture=False, timeout=600, cwd=None, extra_env=None, mask=0o027):
    # Não herdar credenciais do shell, PYTHONPATH, opções PIP ou variáveis Meta.
    env = {"PATH":"/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
           "LANG":"C.UTF-8", "LC_ALL":"C.UTF-8", "HOME":"/root",
           "PIP_DISABLE_PIP_VERSION_CHECK":"1"}
    argv=list(map(str,args))
    if user is not None:
        item=pwd.getpwnam(user)
        env.update(HOME=item.pw_dir,USER=user,LOGNAME=user)
        if os.geteuid()==0:
            argv=["/usr/sbin/runuser","-u",user,"--",*argv]
        elif os.geteuid()!=item.pw_uid:
            fail("Execute com o usuário de manutenção informado ou sudo.")
    if extra_env:
        env.update(extra_env)
    try:
        r=subprocess.run(argv,env=env,cwd=cwd,timeout=timeout,check=True,umask=mask,
                         stdout=subprocess.PIPE if capture else None,
                         stderr=subprocess.PIPE if capture else None,
                         text=capture)
    except (OSError,subprocess.SubprocessError) as exc:
        # Não imprimir ambiente, argumentos sensíveis ou o stderr capturado.
        fail("Falha ao executar "+Path(str(args[0])).name+" ("+type(exc).__name__+").")
    return r.stdout.strip() if capture else None


def atomic(path, content, mode=0o644, uid=0, gid=0, *, new=False):
    path=Path(path)
    if new and exists(path):
        fail("Destino existente: "+str(path))
    if not path.parent.is_dir() or path.parent.is_symlink():
        fail("Diretório de destino inválido: "+str(path.parent))
    fd,temp=tempfile.mkstemp(prefix=".mensageria-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as out:
            out.write(content)
            out.flush()
            if os.geteuid()==0:
                os.fchown(out.fileno(),uid,gid)
            os.fchmod(out.fileno(),mode)
            os.fsync(out.fileno())
        if new:
            os.link(temp,path)
            os.unlink(temp)
        else:
            os.replace(temp,path)
        dirfd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try: os.fsync(dirfd)
        finally: os.close(dirfd)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def secure_read(path, limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size>limit:
            fail("Arquivo de entrada inválido.")
        result=f.read(limit+1)
        if len(result)>limit:
            fail("Arquivo de entrada acima do limite.")
        return result


def validate_checkout(operator):
    if Path.cwd()!=ROOT or ROOT.resolve()!=ROOT or not (ROOT/".git").is_dir() or (ROOT/".git").is_symlink():
        fail("A raiz deve ser um checkout Git novo em "+str(ROOT))
    st=ROOT.stat()
    account=pwd.getpwnam(operator)
    if st.st_uid!=account.pw_uid or account.pw_uid==0 or operator=="mensageria":
        fail("O checkout deve pertencer ao usuário não root de manutenção.")
    if st.st_mode&0o022:
        fail("Checkout não pode permitir gravação por grupo/terceiros.")
    if cmd(["git","status","--porcelain","--untracked-files=normal"],user=operator,capture=True,cwd=ROOT):
        fail("Checkout deve estar limpo e as alterações da versão devem estar commitadas.")
    commit=cmd(["git","rev-parse","HEAD"],user=operator,capture=True,cwd=ROOT)
    if not re.fullmatch("[0-9a-f]{40,64}",commit):
        fail("Commit inválido.")
    for name in ("setup.py","deploy/.env.example","deploy/requirements-relatorios.txt",
                 "deploy/requirements-backup-gcs.txt","scripts/inicializar_base_nova.py",
                 "scripts/restaurar_backup.py","scripts/testar_tudo.py"):
        secure_read(ROOT/name,2*1024*1024)
    for name in UNITS:
        unit_source(name)
    return commit


def nginx_conflicts():
    conflicts=[]
    if ENABLED.exists():
        for p in ENABLED.iterdir():
            if p.name=="default" and p.is_symlink() and p.resolve()==SITES/"default":
                continue
            conflicts.append(str(p))
    folder=Path("/etc/nginx/conf.d")
    if folder.exists():
        conflicts += [str(p) for p in folder.glob("*.conf")]
    return conflicts


def conflicts():
    result=[str(p) for p in BLOCKED_PATHS if exists(p)]
    result += [str(p) for p in SYSTEMD.glob(PREFIX+"*")]
    result += nginx_conflicts()
    try:
        pwd.getpwnam("mensageria")
        result.append("usuário de serviço mensageria já existe")
    except KeyError: pass
    if shutil.which("systemctl") and Path("/run/systemd/system").exists():
        listing=cmd(["systemctl","list-unit-files",PREFIX+"*","--no-legend","--no-pager"],capture=True)
        for line in listing.splitlines():
            if line.split() and line.split()[0].startswith(PREFIX):
                result.append("unidade existente: "+line.split()[0])
    # A porta do Gunicorn deve estar disponível. Teste não abre listener.
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
            sock.settimeout(.5)
            if sock.connect_ex(("127.0.0.1",8091))==0:
                result.append("porta local 8091 em uso")
    except OSError:
        result.append("não foi possível verificar porta 8091")
    return sorted(set(result))


def plan(domain,operator):
    osinfo=os_release()
    blocked=conflicts()
    if osinfo.get("ID")!="debian" or osinfo.get("VERSION_ID")!="13":
        blocked.append("instalador destinado ao Debian 13")
    if not Path("/run/systemd/system").exists():
        blocked.append("systemd não está em execução")
    commit=None
    try:
        commit=validate_checkout(operator)
    except (InstallError,KeyError,OSError) as exc:
        blocked.append(str(exc))
    return {"modo":"simulacao","dominio":domain,"operador":operator,
            "commit":commit,"sistema":osinfo.get("PRETTY_NAME","desconhecido"),
            "pode_instalar":not blocked,"bloqueios":blocked,
            "pacotes":list(PACKAGES),"unidades":list(UNITS),
            "servicos_a_iniciar":[WEB],"https_publico":False,"meta_configurada":False,
            "saidas_habilitadas":False,"nenhuma_alteracao":True}


def new_env(example, domain):
    # Modelo é documentação; só emitir variáveis conhecidas e valores
    # seguros. Valores não reconhecidos ou repetidos nunca viram segredo real.
    seen={}
    for line in example.splitlines():
        if not line or line.lstrip().startswith("#"):
            continue
        m=re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)",line)
        if m is None or m[1] in seen:
            fail("Modelo .env contém sintaxe inesperada ou variável repetida.")
        seen[m[1]]=m[2]
    if "META_API_VERSION" not in seen or not re.fullmatch(r"v\d+\.\d+",seen["META_API_VERSION"]):
        fail("Versão da API ausente ou inválida no modelo.")
    config={
        "META_API_VERSION":seen["META_API_VERSION"],
        **{k:"" for k in META_EMPTY},
        # Segredos aleatórios locais para subir apenas o health. Não são
        # credenciais da Meta e devem ser substituídos antes do webhook real.
        "META_APP_SECRET":secrets.token_hex(32),
        "META_WEBHOOK_VERIFY_TOKEN":secrets.token_hex(32),
        "MENSAGERIA_DB_PATH":str(ROOT/"data/mensageria.db"),
        "MENSAGERIA_WORKER_INTERVAL":"2",
        "MENSAGERIA_WORKER_BATCH_SIZE":"100",
        "MENSAGERIA_DISPATCHER_INTERVAL":"2",
        "MENSAGERIA_DISPATCHER_RATE":"1",
        "MENSAGERIA_DISPATCHER_RECOVERY_TIMEOUT":"300",
        "MENSAGERIA_ADMIN_ENABLED":"true",
        "MENSAGERIA_ADMIN_SECRET_KEY":secrets.token_hex(48),
        "MENSAGERIA_ADMIN_SESSION_MINUTES":"60",
        "MENSAGERIA_ADMIN_ABSOLUTE_SESSION_MINUTES":"480",
        "MENSAGERIA_LIMITS_SYNC_INTERVAL":"300",
        "MENSAGERIA_LIMITS_MAX_AGE":"900",
        "MENSAGERIA_LIMITS_SAFETY_MARGIN":"100",
        "MENSAGERIA_INBOX_REPLY_TEST_CONTACT_ID":"",
        **{k:"false" for k in FLAGS},
        "MENSAGERIA_SMTP_HOST":"smtp.hostinger.com",
        "MENSAGERIA_SMTP_PORT":"465",
        "MENSAGERIA_SMTP_TLS":"ssl",
        "MENSAGERIA_SMTP_USERNAME":"",
        "MENSAGERIA_SMTP_FROM":"",
        "MENSAGERIA_SMTP_FROM_NAME":"\"Conasems Mensageria\"",
        "MENSAGERIA_SMTP_PASSWORD_FILE":str(ROOT/"data/.smtp_password"),
        "MENSAGERIA_SMTP_TIMEOUT":"10",
        "MENSAGERIA_ALERTS_TO":"",
        "MENSAGERIA_ALERTS_HEALTH_URL":"https://"+domain+"/health",
        "MENSAGERIA_PUBLIC_BASE_URL":"https://"+domain,
    }
    unknown=set(seen)-set(config)
    if unknown:
        fail("Novas variáveis no modelo; revisar instalador: "+", ".join(sorted(unknown)))
    return ("# Instalação inicial. Não contém credenciais Meta/GCS/SMTP reais.\n"
            "# Configure-as apenas depois da homologação. Preserve as flags false.\n"
            "# META_APP_SECRET e META_WEBHOOK_VERIFY_TOKEN são aleatórios locais.\n"
            +"".join(k+"="+v+"\n" for k,v in config.items())).encode()


def unit_source(name):
    if name not in UNITS:
        fail("Unidade desconhecida.")
    b=secure_read(ROOT/"deploy/systemd"/name,128*1024)
    text=b.decode()
    if name in PATHS:
        if text != UPDATES_PATH_MODEL:
            fail("Modelo de solicitação de atualizações incompatível: "+name)
        return b
    if name in APT_UNITS:
        if text != APT_UNITS[name]:
            fail("Modelo APT privilegiado incompatível: "+name)
        return b
    if name.endswith(".service"):
        commands = [line.strip() for line in text.splitlines()
                    if line.lstrip().startswith("Exec")]
        main_commands = [line for line in commands if line.startswith("ExecStart=")]
        is_monitor = name == PREFIX+"-monitor.service"
        boot_wait = (
            'ExecStartPre=/usr/bin/python3 -I -c "import time; '
            'time.sleep(max(0, 120 - time.clock_gettime(time.CLOCK_BOOTTIME)))"'
        )
        allowed_pre = [boot_wait] if is_monitor else []
        if (text.count("User=mensageria")!=1 or text.count("Group=mensageria")!=1
                or len(main_commands)!=1 or not main_commands[0].startswith("ExecStart=/opt/")
                or [line for line in commands if not line.startswith("ExecStart=")] != allowed_pre):
            fail("Modelo systemd incompatível: "+name)
    if name==PREFIX+"-monitor.service":
        if "ProtectSystem=strict" not in text:
            fail("Proteção do monitor divergente.")
        # SQLite WAL pode precisar dos auxiliares no diretório de dados,
        # mas jamais autorizar gravação no arquivo principal.
        needed=("ReadWritePaths=/opt/conasems.mensageria/data",
                "ReadOnlyPaths=/opt/conasems.mensageria/data/mensageria.db",
                "InaccessiblePaths=-/opt/conasems.mensageria/data/.admin_mfa.key")
        for line in needed:
            if line not in text.splitlines():
                # Respeitar uma configuração mais restritiva já presente,
                # sem substituir as diretivas existentes.
                text=text.rstrip()+"\n"+line+"\n"
    return text.encode()


def nginx_text(domain, tls=False):
    domain=domain_value(domain)
    acme='''    location ^~ /.well-known/acme-challenge/ {
        root /var/www/conasems-mensageria-acme;
        default_type text/plain;
        try_files $uri =404;
        access_log off;
    }
'''
    http="""server {
    listen 80;
    server_name DOMAIN;
"""+acme+("    location / { return 308 https://DOMAIN$request_uri; }\n" if tls else
          "    location / { return 503; }\n")+"}\n"
    if not tls:
        return http.replace("DOMAIN",domain).encode()
    secure='''map $request_method $mensageria_login_ip {
    default "";
    POST $binary_remote_addr;
}
map $request_method $mensageria_login_global {
    default "";
    POST "login";
}
limit_req_zone $mensageria_login_ip zone=mensageria_login_ip:10m rate=6r/m;
limit_req_zone $mensageria_login_global zone=mensageria_login_global:1m rate=60r/m;
server {
    listen 443 ssl;
    server_name DOMAIN;
    ssl_certificate /etc/letsencrypt/live/DOMAIN/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/DOMAIN/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_cache shared:mensageria_tls:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;
    client_max_body_size 2m;
    client_body_timeout 120s;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_connect_timeout 10s;
    proxy_read_timeout 180s;
    proxy_send_timeout 180s;
    access_log off;
    location = /admin/login {
        client_max_body_size 16k;
        client_body_timeout 15s;
        limit_req zone=mensageria_login_ip burst=5 nodelay;
        limit_req zone=mensageria_login_global burst=20 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8091;
    }
    location = /webhook/whatsapp {
        client_max_body_size 2m;
        proxy_pass http://127.0.0.1:8091;
    }
    location ~ ^/admin/campanhas/[0-9]+/importar$ {
        client_max_body_size 55m;
        proxy_pass http://127.0.0.1:8091;
    }
    location = /admin/contatos/qualidade {
        client_max_body_size 55m;
        proxy_pass http://127.0.0.1:8091;
    }
    location / {
        proxy_pass http://127.0.0.1:8091;
    }
}
'''
    return (http+secure).replace("DOMAIN",domain).encode()


def state_write(state, phase):
    state["fase"]=phase
    state["atualizado_em"]=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())
    atomic(STATE,(json.dumps(state,ensure_ascii=False,indent=2)+"\n").encode(),0o600)


def service_health():
    for _ in range(25):
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                     "http://127.0.0.1:8091/health",timeout=2) as response:
                if response.status==200 and json.load(response)=={"status":"ok"}:
                    return
        except (OSError,ValueError):
            pass
        time.sleep(.5)
    fail("Health local indisponível; instalação não concluída.")


def ensure_root():
    if os.geteuid()!=0:
        fail("Execute esta operação com sudo.")


def grant_checkout_read(uid, gid):
    # O .git continua privado. Não tocar na base, nas importações, no .env
    # ou no ambiente virtual durante a segunda passagem, após pip.
    for dirpath,dirs,files in os.walk(ROOT,followlinks=False):
        path=Path(dirpath)
        for name in tuple(dirs):
            p=path/name
            if p.is_symlink():
                fail("Link simbólico inesperado no checkout.")
            if path==ROOT and name in (".git","data","imports","venv"):
                if name==".git":
                    os.chmod(p,0o700)
                dirs.remove(name)
        for p in [path,*[path/f for f in files if not (path==ROOT and f==".env")]]:
            st=p.lstat()
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                fail("Tipo de arquivo inesperado no checkout.")
            if st.st_uid!=uid:
                fail("Arquivo no checkout não pertence ao mantenedor.")
            os.chown(p,uid,gid)
            mode=0o2750 if stat.S_ISDIR(st.st_mode) else (0o750 if st.st_mode&0o111 else 0o640)
            os.chmod(p,mode)


def grant_venv_read(venv,uid,gid):
    # Serviço pode ler/executar, nunca gravar. Não segue links do venv.
    # Mantém o grupo de serviço nos novos arquivos de manutenção.
    for d,dirs,files in os.walk(venv,followlinks=False):
        for p in [Path(d),*[Path(d)/f for f in files]]:
            st=p.lstat()
            if stat.S_ISLNK(st.st_mode):
                continue
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                fail("Tipo de arquivo inesperado no ambiente Python.")
            os.chown(p,uid,gid)
            os.chmod(p,0o2750 if stat.S_ISDIR(st.st_mode) else (0o750 if st.st_mode&0o111 else 0o640))


def install(domain,operator):
    ensure_root()
    result=plan(domain,operator)
    if not result["pode_instalar"]:
        fail("Instalação recusada: "+"; ".join(result["bloqueios"]))
    # Validar o modelo antes de instalar pacotes ou criar o usuário.
    env_bytes=new_env(secure_read(ROOT/"deploy/.env.example",128*1024).decode(),domain)
    account=pwd.getpwnam(operator)
    CONF.mkdir(mode=0o700)
    state={"dominio":domain,"operador":operator,"commit":result["commit"]}
    state_write(state,"iniciada")
    try:
        print("Instalando dependências do sistema...",flush=True)
        cmd(["apt-get","--error-on=any","update"],timeout=1200)
        APT_MANUAL_STAMP.parent.mkdir(mode=0o755,exist_ok=True)
        atomic(APT_MANUAL_STAMP,b"")
        cmd(["apt-get","install","-y","--no-install-recommends",*PACKAGES],
            timeout=2400,extra_env={"DEBIAN_FRONTEND":"noninteractive"})
        cmd(["useradd","--system","--user-group","--home-dir",ROOT,
             "--no-create-home","--shell","/usr/sbin/nologin","mensageria"])
        svc=pwd.getpwnam("mensageria")
        # Git pertence ao mantenedor. Serviço tem leitura de código e venv;
        # não recebe acesso ao .git nem permissão de editar o checkout.
        grant_checkout_read(account.pw_uid,svc.pw_gid)
        for directory in (ROOT/"data",ROOT/"imports",*STATE_DIRS):
            directory.mkdir(mode=0o700)
            os.chown(directory,svc.pw_uid,svc.pw_gid)
            os.chmod(directory,0o700)
        os.chown(CONF,0,svc.pw_gid)
        os.chmod(CONF,0o750)
        atomic(ROOT/".env",env_bytes,0o640,account.pw_uid,svc.pw_gid,new=True)
        print("Criando ambientes Python isolados...",flush=True)
        # O mantenedor não precisa ser membro do grupo mensageria; o setgid
        # da raiz propaga o grupo dos arquivos novos. pip não roda como root.
        cmd(["python3","-m","venv",VENV],user=operator,cwd=ROOT,timeout=600)
        cmd([VENV/"bin/python","-m","pip","install","--upgrade","pip","setuptools","wheel"],user=operator,cwd=ROOT,timeout=1200)
        cmd([VENV/"bin/python","-m","pip","install","-e",".","-r","deploy/requirements-relatorios.txt"],user=operator,cwd=ROOT,timeout=1800)
        grant_checkout_read(account.pw_uid,svc.pw_gid)
        for venv in (GCS_VENV,AUDIT_VENV):
            venv.mkdir(mode=0o2750)
            os.chown(venv,account.pw_uid,svc.pw_gid)
            os.chmod(venv,0o2750)
            cmd(["python3","-m","venv",venv],user=operator,cwd=ROOT,timeout=600)
            cmd([venv/"bin/python","-m","pip","install","--upgrade","pip"],user=operator,cwd=ROOT,timeout=1200)
        cmd([GCS_VENV/"bin/python","-m","pip","install","-r","deploy/requirements-backup-gcs.txt"],user=operator,cwd=ROOT,timeout=1800)
        cmd([AUDIT_VENV/"bin/python","-m","pip","install","pip-audit"],user=operator,cwd=ROOT,timeout=1800)
        for venv in (VENV,GCS_VENV,AUDIT_VENV):
            grant_venv_read(venv,account.pw_uid,svc.pw_gid)
            cmd([venv/"bin/python","-m","pip","--no-cache-dir","check"],user="mensageria",cwd=ROOT)
        cmd([AUDIT_VENV/"bin/python","-I","-m","pip_audit","--version"],user="mensageria",cwd=ROOT)
        cmd([GCS_VENV/"bin/python","-c","from google.cloud import storage; import google_crc32c"],user="mensageria",cwd=ROOT)
        state_write(state,"dependencias_instaladas")
        print("Validando base nova e testes automatizados...",flush=True)
        cmd([VENV/"bin/python","scripts/inicializar_base_nova.py","--banco",ROOT/"data/mensageria.db","--confirmar"],
            user="mensageria",cwd=ROOT,mask=0o077,extra_env={"PYTHON_DOTENV_DISABLED":"1"},timeout=600)
        cmd([VENV/"bin/python","scripts/testar_tudo.py"],user="mensageria",cwd=ROOT,
            mask=0o077,extra_env={"PYTHON_DOTENV_DISABLED":"1","PYTHONDONTWRITEBYTECODE":"1"},timeout=1800)
        state_write(state,"base_e_testes_ok")
        for name in UNITS:
            atomic(SYSTEMD/name,unit_source(name),new=True)
        cmd(["systemctl","daemon-reload"])
        cmd(["systemd-analyze","verify",*[SYSTEMD/u for u in UNITS]],timeout=120)
        # Manter somente web local. Todos os serviços de saída e timers
        # ficam instalados, mas não habilitados nem iniciados.
        cmd(["systemctl","enable","--now",WEB])
        service_health()
        ACME.mkdir(mode=0o755)
        if nginx_conflicts():
            fail("Outro site Nginx foi configurado durante o provisionamento.")
        atomic(NGINX_FILE,nginx_text(domain),new=True)
        os.symlink(NGINX_FILE,NGINX_LINK)
        default=ENABLED/"default"
        removed=False
        if default.is_symlink() and default.resolve()==SITES/"default":
            default.unlink(); removed=True
        try:
            cmd(["nginx","-t"])
            cmd(["systemctl","enable","--now","nginx"])
            cmd(["systemctl","reload","nginx"])
        except BaseException:
            NGINX_LINK.unlink(missing_ok=True)
            if removed: os.symlink(SITES/"default",default)
            raise
        state_write(state,"instalada_local")
        print(json.dumps({"modo":"instalada_local","dominio":domain,"health_local":"ok",
                          "https_publico":False,"servicos_iniciados":[WEB],
                          "saidas_habilitadas":False},ensure_ascii=False,indent=2))
    except BaseException:
        # Se a instalação falhar, nunca manter o web do projeto ligado.
        if exists(SYSTEMD/WEB):
            try: cmd(["systemctl","disable","--now",WEB])
            except InstallError: pass
        state_write(state,"incompleta")
        raise


def read_state():
    if not STATE.is_file() or STATE.is_symlink() or STATE.stat().st_uid!=0 or STATE.stat().st_mode & 0o077:
        fail("Registro de instalação novo não localizado ou inválido.")
    state=json.loads(secure_read(STATE,128*1024))
    domain_value(state["dominio"])
    return state


def public_addresses(domain, local_json):
    # Exigir A/AAAA públicos diretamente atribuídos ao servidor (Linode).
    configured=set()
    for interface in local_json:
        for item in interface.get("addr_info",[]):
            if item.get("scope")=="global":
                configured.add(ipaddress.ip_address(item["local"]))
    resolved={ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(domain,80,type=socket.SOCK_STREAM)}
    if not resolved or any(ip not in configured or not ip.is_global for ip in resolved):
        fail("DNS do domínio não aponta exclusivamente para este servidor. Não emitir certificado.")
    # Esta primeira versão usa IPv4 no Nginx. Não aceitar AAAA sem listener.
    if any(ip.version!=4 for ip in resolved):
        fail("Instalação inicial aceita somente A/IPv4; revise AAAA e listener antes de publicar.")
    return sorted(map(str,resolved))


def publish(email):
    ensure_root()
    if not EMAIL.fullmatch(email or ""):
        fail("Informe e-mail de administração válido.")
    state=read_state()
    if state["fase"]!="instalada_local":
        fail("Publicação permitida apenas a partir de instalação local concluída.")
    domain=state["dominio"]
    if secure_read(NGINX_FILE,256*1024)!=nginx_text(domain) or not NGINX_LINK.is_symlink() or NGINX_LINK.resolve()!=NGINX_FILE:
        fail("Configuração HTTP inicial divergente.")
    if any(exists(p) for p in (Path("/etc/letsencrypt/live")/domain,HOOK)):
        fail("Certificado ou hook já existe. Revise manualmente; não sobrescrever.")
    addresses=public_addresses(domain,json.loads(cmd(["ip","-j","address","show","scope","global"],capture=True)))
    service_health()
    # Nenhum disparo é liberado por esta etapa.
    # Interpretar o .env com o Python da plataforma, sem ler valores secretos
    # no processo root, nem depender de dotenv no Python do sistema.
    probe = ("from dotenv import dotenv_values; "
             "v=dotenv_values('.env',interpolate=False); "
             "print('OK' if all(v.get(k)=='false' for k in "+repr(FLAGS)
             +") and all(v.get(k,'')=='' for k in "+repr(META_EMPTY)+") else 'BLOQUEADO')")
    if cmd([VENV/"bin/python","-c",probe],user="mensageria",cwd=ROOT,capture=True)!="OK":
        fail("As flags de saída devem continuar false e as credenciais Meta vazias até a publicação inicial.")
    for unit in (*TIMERS,*PATHS,*[x for x in SERVICES if x!=WEB]):
        active=cmd(["systemctl","show",unit,"-p","ActiveState","--value"],capture=True)
        if active not in ("inactive","failed"):
            fail("Serviço não deve estar ativo antes da publicação: "+unit)
    old=secure_read(NGINX_FILE,256*1024)
    hook_created=False
    state_write(state,"https_em_preparacao")
    try:
        cmd(["certbot","certonly","--webroot","-w",ACME,"--cert-name",domain,"-d",domain,
             "--non-interactive","--agree-tos","-m",email],timeout=600)
        HOOK.parent.mkdir(parents=True,exist_ok=True)
        atomic(HOOK,b"#!/bin/sh\nexec /usr/bin/systemctl reload nginx\n",0o755,new=True)
        hook_created=True
        atomic(NGINX_FILE,nginx_text(domain,True))
        cmd(["nginx","-t"])
        cmd(["systemctl","reload","nginx"])
        cmd(["systemctl","enable","--now","certbot.timer"])
        state_write(state,"https_publicado")
    except BaseException:
        # Fechar novamente a publicação. Preservar certificados emitidos,
        # exigir revisão manual antes de nova tentativa.
        try:
            atomic(NGINX_FILE,old)
            cmd(["nginx","-t"])
            cmd(["systemctl","reload","nginx"])
        finally:
            if hook_created:
                HOOK.unlink(missing_ok=True)
            state_write(state,"https_incompleta")
        raise
    print(json.dumps({"modo":"https_publicado","dominio":domain,"ips":addresses,
                      "saidas_habilitadas":False},ensure_ascii=False,indent=2))


def configure_backups(recipient, credential):
    ensure_root()
    state=read_state()
    if state["fase"] not in ("instalada_local","https_publicado"):
        fail("Conclua a instalação antes de configurar credenciais.")
    if not recipient and not credential:
        fail("Informe pelo menos um arquivo.")
    pending=[]
    if recipient:
        destination=CONF/"backup-recipients.txt"
        if exists(destination):
            fail("Destinatário público já configurado; não sobrescrever.")
        value=secure_read(recipient,4096)
        if not re.fullmatch(rb"age1[0-9a-z]{58}\n?",value):
            fail("Informe o único destinatário público age/X25519, não identity.key.")
        pending.append((destination,value.rstrip()+b"\n",0o644))
    if credential:
        destination=CONF/"backup-gcs.json"
        if exists(destination):
            fail("Credencial GCS já configurada; não sobrescrever.")
        st=credential.lstat()
        allowed={0,pwd.getpwnam(state["operador"]).pw_uid}
        if st.st_uid not in allowed or st.st_mode&0o077 or st.st_nlink!=1 or not stat.S_ISREG(st.st_mode):
            fail("A credencial GCS deve ser um arquivo privado (600), sem links.")
        value=secure_read(credential,64*1024)
        meta=json.loads(value)
        if (not isinstance(meta,dict) or meta.get("type")!="service_account"
                or meta.get("project_id")!="conasemsmensageria"
                or meta.get("client_email")!="mensageria-backup@conasemsmensageria.iam.gserviceaccount.com"
                or meta.get("token_uri")!="https://oauth2.googleapis.com/token"
                or not isinstance(meta.get("private_key"),str)
                or not meta["private_key"].startswith("-----BEGIN PRIVATE KEY-----")):
            fail("Credencial incompatível com a conta de upload prevista.")
        pending.append((destination,value,0o600))
    for destination,value,mode in pending:
        atomic(destination,value,mode,new=True)
    print(json.dumps({"modo":"credenciais_instaladas","arquivos":[str(p[0]) for p in pending],
                      "backup_iniciado":False,"upload_iniciado":False},ensure_ascii=False,indent=2))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    for n in ("planejar","instalar"):
        a=sub.add_parser(n)
        a.add_argument("--dominio",required=True)
        a.add_argument("--operador",default=os.getenv("SUDO_USER") or os.getenv("USER"))
        if n=="instalar": a.add_argument("--confirmar",action="store_true",required=True)
    a=sub.add_parser("publicar-https")
    a.add_argument("--email",required=True)
    a.add_argument("--confirmar",action="store_true",required=True)
    a=sub.add_parser("configurar-backups")
    a.add_argument("--destinatario-age",type=Path)
    a.add_argument("--credencial-gcs",type=Path)
    a.add_argument("--confirmar",action="store_true",required=True)
    sub.add_parser("status")
    args=p.parse_args()
    try:
        if args.action in ("planejar","instalar"):
            domain=domain_value(args.dominio)
            if not NAME.fullmatch(args.operador or ""):
                fail("Operador inválido.")
            if args.action=="planejar":
                result=plan(domain,args.operador)
                print(json.dumps(result,ensure_ascii=False,indent=2))
                return 0 if result["pode_instalar"] else 2
            install(domain,args.operador)
        elif args.action=="publicar-https":
            publish(args.email)
        elif args.action=="configurar-backups":
            configure_backups(args.destinatario_age,args.credencial_gcs)
        else:
            ensure_root()
            print(json.dumps(read_state(),ensure_ascii=False,indent=2))
        return 0
    except (InstallError,OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        print("Falha: "+(str(exc) if isinstance(exc,InstallError) else type(exc).__name__),file=sys.stderr)
        print("Não remova automaticamente dados ou serviços. Consulte a fase da instalação.",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())

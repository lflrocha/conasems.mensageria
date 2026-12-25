"""Transporte SMTP individual com TLS obrigatório, sem persistir conteúdo ou segredos."""
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.headerregistry import Address
from email.utils import format_datetime, make_msgid
import logging
import os
from pathlib import Path
import re
import smtplib
import ssl
import stat
import tempfile

from dotenv import load_dotenv
from ..exceptions import MensageriaError

logger = logging.getLogger(__name__)
PREFIX = "MENSAGERIA_SMTP_"
MAX_PASSWORD = 4096


class EmailError(MensageriaError):
    def __init__(self, code, message, *, uncertain=False):
        super().__init__(message)
        self.code = code
        self.uncertain = uncertain


def config_error(message):
    return EmailError("configuracao", message)


def mailbox(value):
    # Um endereço ASCII simples, sem nome, listas, comentários ou cabeçalhos.
    if not isinstance(value, str) or len(value) > 254:
        raise config_error("Endereço de e-mail inválido.")
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+", value):
        raise config_error("Endereço de e-mail inválido.")
    local, domain = value.rsplit("@", 1)
    if (len(local) > 64 or local.startswith(".") or local.endswith(".") or ".." in local
            or not valid_host(domain)):
        raise config_error("Endereço de e-mail inválido.")
    return value


def valid_host(value):
    return (isinstance(value, str) and 1 <= len(value) <= 253 and "." in value
            and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                    for label in value.split(".")))


def header_text(value, limit):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise config_error("Cabeçalho de e-mail inválido.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise config_error("Cabeçalho de e-mail inválido.") from None
    return value


@dataclass(frozen=True)
class SMTPConfig:
    enabled: bool
    host: str = "smtp.hostinger.com"
    port: int = 465
    tls: str = "ssl"
    username: str = ""
    sender: str = ""
    sender_name: str = "Conasems Mensageria"
    password_file: Path = None
    timeout: int = 10

    @classmethod
    def from_env(cls, environ=None):
        if environ is None:
            load_dotenv()
            environ = os.environ
        def get(key, default=""):
            return environ.get(PREFIX + key, default)
        flag = get("ENABLED", "false").strip().lower()
        if flag not in ("true", "false"):
            raise config_error("SMTP_ENABLED deve ser true ou false.")
        if flag == "false":
            return cls(False)
        try:
            config = cls(True, get("HOST", "smtp.hostinger.com").strip(),
                         int(get("PORT", "465")), get("TLS", "ssl").strip().lower(),
                         get("USERNAME").strip(), get("FROM").strip(),
                         get("FROM_NAME", "Conasems Mensageria"),
                         Path(get("PASSWORD_FILE")), int(get("TIMEOUT", "10")))
        except (TypeError, ValueError, OverflowError):
            raise config_error("Configuração numérica SMTP inválida.") from None
        config.validate()
        return config

    def validate(self):
        if not self.enabled:
            raise EmailError("desabilitado", "Envio de e-mail desabilitado.")
        if not valid_host(self.host) or not 1 <= self.port <= 65535:
            raise config_error("Servidor ou porta SMTP inválidos.")
        if self.tls not in ("ssl", "starttls"):
            raise config_error("TLS SMTP obrigatório: ssl ou starttls.")
        if not 2 <= self.timeout <= 30:
            raise config_error("Timeout SMTP deve estar entre 2 e 30 segundos.")
        mailbox(self.username)
        mailbox(self.sender)
        # A conta autenticada é o único remetente autorizado nesta fase.
        if self.username.casefold() != self.sender.casefold():
            raise config_error("O remetente deve corresponder à conta autenticada.")
        header_text(self.sender_name, 100)
        if not isinstance(self.password_file, Path) or not self.password_file.is_absolute():
            raise config_error("Informe um caminho absoluto para o arquivo da senha.")


def _password_bytes(value):
    if not isinstance(value, str) or not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise EmailError("credencial", "Senha SMTP inválida.")
    try:
        # smtplib usa ASCII para as respostas dos mecanismos de autenticação.
        data = value.encode("ascii")
    except UnicodeEncodeError:
        raise EmailError("credencial", "Use uma senha SMTP de caracteres ASCII.") from None
    if len(data) > MAX_PASSWORD:
        raise EmailError("credencial", "Senha SMTP inválida.")
    return data


def read_password(path):
    # Sem links simbólicos, grupos, outros usuários, arquivos especiais ou
    # conteúdo em variáveis de ambiente. O usuário do processo é o dono.
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
                or info.st_nlink != 1):
            raise EmailError("credencial", "Arquivo da senha SMTP não é privado.")
        with os.fdopen(fd, "rb") as stream:
            fd = None
            data = stream.read(MAX_PASSWORD + 1)
        if len(data) > MAX_PASSWORD:
            raise EmailError("credencial", "Senha SMTP inválida.")
        try:
            value = data.decode("ascii")
        except UnicodeError:
            raise EmailError("credencial", "Senha SMTP inválida.") from None
        _password_bytes(value)
        return value
    except OSError:
        raise EmailError("credencial", "Arquivo da senha SMTP indisponível.") from None
    finally:
        if fd is not None:
            os.close(fd)


def store_password(path, value):
    """Cria a credencial apenas uma vez, sem sobrescrever arquivos existentes."""
    data = _password_bytes(value)
    path = Path(path)
    temp = None
    try:
        parent = path.parent.stat()
        if (not path.is_absolute() or not stat.S_ISDIR(parent.st_mode)
                or parent.st_uid != os.geteuid() or stat.S_IMODE(parent.st_mode) != 0o700
                or path.parent.is_symlink()):
            raise EmailError("credencial", "Diretório da senha deve pertencer ao serviço e ter modo 700.")
        fd, temp = tempfile.mkstemp(prefix=".smtp-", dir=path.parent)
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # Publicação atômica, sem seguir links nem sobrescrever credenciais.
        os.link(temp, path)
    except FileExistsError:
        raise EmailError("credencial", "A credencial SMTP já existe; não foi substituída.") from None
    except OSError:
        raise EmailError("credencial", "Não foi possível criar a credencial SMTP.") from None
    finally:
        if temp is not None:
            os.unlink(temp)


class SMTPService:
    def __init__(self, config=None):
        self.config = config if config is not None else SMTPConfig.from_env()

    def status(self):
        if not self.config.enabled:
            return {"habilitado": False, "autenticacao": "nao_testada"}
        self.config.validate()
        read_password(self.config.password_file)
        return {"habilitado": True, "servidor": self.config.host,
                "porta": self.config.port, "tls": self.config.tls,
                "remetente": self.config.sender, "credencial_privada": True,
                "autenticacao": "nao_testada"}

    @staticmethod
    def _close(client, *, graceful=False):
        if client is not None:
            try:
                if graceful:
                    client.quit()
            except (OSError, smtplib.SMTPException):
                pass
            finally:
                try:
                    client.close()
                except (OSError, smtplib.SMTPException):
                    pass

    def _connect(self):
        c = self.config
        c.validate()
        password = read_password(c.password_file)
        client = None
        try:
            context = ssl.create_default_context()
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            if c.tls == "ssl":
                client = smtplib.SMTP_SSL(c.host, c.port, timeout=c.timeout, context=context)
                if client.ehlo()[0] != 250:
                    raise smtplib.SMTPException("EHLO")
            else:
                client = smtplib.SMTP(c.host, c.port, timeout=c.timeout)
                if client.ehlo()[0] != 250 or not client.has_extn("starttls"):
                    raise EmailError("tls", "Servidor não oferece STARTTLS obrigatório.")
                client.starttls(context=context)
                if client.ehlo()[0] != 250:
                    raise smtplib.SMTPException("EHLO")
            client.login(c.username, password)
            return client
        except BaseException as exc:
            self._close(client)
            if isinstance(exc, EmailError):
                raise
            if isinstance(exc, ssl.SSLError):
                raise EmailError("tls", "Falha na conexão TLS do SMTP.") from None
            if isinstance(exc, smtplib.SMTPNotSupportedError):
                raise EmailError("autenticacao", "Autenticação SMTP indisponível.") from None
            if isinstance(exc, smtplib.SMTPAuthenticationError):
                raise EmailError("autenticacao", "Autenticação SMTP recusada.") from None
            if isinstance(exc, (OSError, smtplib.SMTPException)):
                raise EmailError("conexao", "Não foi possível estabelecer a sessão SMTP.") from None
            raise

    def verify(self):
        client = self._connect()
        self._close(client, graceful=True)
        return {"autenticacao": "ok", "mensagem_enviada": False}

    def send(self, recipient, subject, body):
        """Envia um único e-mail textual; o aceite SMTP não prova entrega."""
        self.config.validate()
        recipient = mailbox(recipient)
        subject = header_text(subject, 200)
        if not isinstance(body, str) or not body.strip() or len(body) > 65536 or "\x00" in body:
            raise config_error("Conteúdo de e-mail inválido.")
        try:
            body.encode("utf-8")
        except UnicodeEncodeError:
            raise config_error("Conteúdo de e-mail inválido.") from None
        message = EmailMessage()
        message["From"] = Address(display_name=self.config.sender_name, addr_spec=self.config.sender)
        message["To"] = Address(addr_spec=recipient)
        message["Subject"] = subject
        message["Date"] = format_datetime(datetime.now(timezone.utc))
        message["Message-ID"] = make_msgid(domain=self.config.sender.rsplit("@", 1)[1])
        # ASCII no envelope; corpo UTF-8 em quoted-printable, sem depender de 8BITMIME.
        message.set_content(body, charset="utf-8", cte="quoted-printable")
        client = self._connect()
        accepted = False
        try:
            refused = client.send_message(message, from_addr=self.config.sender, to_addrs=[recipient])
            if refused:
                raise EmailError("recusado", "O servidor SMTP recusou o destinatário.")
            accepted = True
        except EmailError:
            logger.warning("SMTP recusado.")
            raise
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
            logger.warning("SMTP recusado.")
            raise EmailError("recusado", "O servidor SMTP recusou a mensagem.") from None
        except (OSError, smtplib.SMTPException):
            logger.warning("SMTP com resultado incerto; não reenviar automaticamente.")
            raise EmailError("incerto", "Resultado SMTP incerto; não reenviar automaticamente.",
                             uncertain=True) from None
        finally:
            self._close(client, graceful=accepted)
        identifier = str(message["Message-ID"])
        logger.info("SMTP aceito: message_id=%s", identifier)
        return {"status": "aceito", "message_id": identifier}

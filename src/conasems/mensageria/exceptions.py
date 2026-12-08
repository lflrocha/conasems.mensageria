
class MensageriaError(Exception):
    """Exceção base do conasems.mensageria."""
    pass


class WhatsAppAPIError(MensageriaError):
    """Erro retornado pela API do WhatsApp."""

    def __init__(self, status_code, response):

        self.status_code = status_code
        self.response = response

        error = response.get("error", {})

        self.code = error.get("code")
        self.subcode = error.get("error_subcode")
        self.error_type = error.get("type")
        self.trace_id = error.get("fbtrace_id")

        self.message = error.get(
            "message",
            "Erro desconhecido na API da Meta"
        )

        super().__init__(self.message)


class ConfigurationError(MensageriaError):
    """Erro de configuração."""
    pass


class InvalidPhoneError(MensageriaError):
    """Número de telefone inválido."""
    pass


class ConnectionError(MensageriaError):
    """Falha de comunicação com a API."""
    pass


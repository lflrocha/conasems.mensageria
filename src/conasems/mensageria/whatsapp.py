import re
import requests

from .config import Config

from .exceptions import (
    WhatsAppAPIError,
    InvalidPhoneError,
    ConfigurationError,
    ConnectionError,
)


class WhatsApp:

    def __init__(self):

        Config.validate()

        self.base_url = Config.BASE_URL
        self.phone_number_id = Config.PHONE_NUMBER_ID
        self.waba_id = Config.WABA_ID

        self.session = requests.Session()

        self.session.headers.update({
            "Authorization": (
                f"Bearer {Config.ACCESS_TOKEN}"
            ),
            "Content-Type": "application/json",
        })

    def _request(self, method, endpoint, **kwargs):

        if method.upper() == "POST" and endpoint.strip("/").endswith("/messages"):
            from .services.messaging_quota import authorize_http_send
            authorize_http_send(endpoint, kwargs.get("json") or {})

        url = (
            f"{self.base_url}/"
            f"{endpoint.lstrip('/')}"
        )

        try:

            response = self.session.request(
                method,
                url,
                timeout=Config.TIMEOUT,
                **kwargs
            )

        except requests.RequestException as exc:

            raise ConnectionError(
                "Falha de comunicação com a Meta."
            ) from exc

        try:

            data = response.json()

        except ValueError:

            data = {
                "error": {
                    "message": (
                        "Resposta inválida da Meta"
                    )
                }
            }

        if not response.ok or "error" in data:

            raise WhatsAppAPIError(
                response.status_code,
                data
            )

        return data

    @staticmethod
    def normalize_phone(phone):

        phone = str(phone).strip()

        if not re.fullmatch(r"\+?[\d\s().-]+", phone):
            raise InvalidPhoneError(
                "Número de telefone inválido"
            )

        phone = re.sub(r"[^0-9]", "", phone)

        if not 8 <= len(phone) <= 15:

            raise InvalidPhoneError(
                "Número de telefone inválido"
            )

        return phone

    def get_phone_info(self):

        return self._request(
            "GET",
            self.phone_number_id,
            params={
                "fields": (
                    "id,"
                    "display_phone_number,"
                    "verified_name,"
                    "quality_rating"
                )
            }
        )

    def send_text(self, phone, message):

        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": self.normalize_phone(phone),
            "type": "text",
            "text": {
                "preview_url": False,
                "body": message
            }
        }

        return self._request(
            "POST",
            f"{self.phone_number_id}/messages",
            json=payload
        )

    def send_template(
        self,
        phone,
        template_name,
        parameters=None,
        language="pt_BR",
        components=None
    ):

        template = {
            "name": template_name,
            "language": {
                "code": language
            }
        }

        template_components = list(components or [])

        if parameters:

            template_components.append({
                "type": "body",
                "parameters": [
                    {
                        "type": "text",
                        "text": str(value)
                    }
                    for value in parameters
                ]
            })

        if template_components:
            template["components"] = template_components

        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": self.normalize_phone(phone),
            "type": "template",
            "template": template
        }

        return self._request(
            "POST",
            f"{self.phone_number_id}/messages",
            json=payload
        )

    def list_templates(self):

        if not self.waba_id:

            raise ConfigurationError(
                "META_WABA_ID não configurado."
            )

        templates = []
        after = None
        seen = set()

        while True:

            params = {
                "fields": (
                    "id,name,status,category,"
                    "language,components"
                ),
                "limit": 100
            }

            if after:
                params["after"] = after

            response = self._request(
                "GET",
                f"{self.waba_id}/message_templates",
                params=params
            )

            if not isinstance(response, dict) or not isinstance(response.get("data"), list):
                raise ConfigurationError("Resposta incompleta de templates.")
            page = response["data"]
            templates.extend(page)
            paging = response.get("paging", {})
            if not isinstance(paging, dict):
                raise ConfigurationError("Paginacao invalida de templates.")
            if not paging.get("next"):
                break
            cursors = paging.get("cursors")
            after = cursors.get("after") if isinstance(cursors, dict) else None
            if not page or not isinstance(after, str) or not after or after in seen:
                raise ConfigurationError("Paginacao incompleta ou repetida de templates.")
            seen.add(after)

        return templates

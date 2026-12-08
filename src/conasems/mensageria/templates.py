
from .whatsapp import WhatsApp


class Templates:

    def __init__(self, api=None):
        self.api = api or WhatsApp()

    def list(self):
        return self.api.list_templates()

    def get(self, name, language="pt_BR"):

        for template in self.list():

            if (
                template.get("name") == name
                and template.get("language") == language
            ):
                return template

        return None

    def approved(self):

        return [
            template
            for template in self.list()
            if template.get("status") == "APPROVED"
        ]

    def pending(self):

        return [
            template
            for template in self.list()
            if template.get("status") == "PENDING"
        ]

    def rejected(self):

        return [
            template
            for template in self.list()
            if template.get("status") == "REJECTED"
        ]

    def by_category(self, category):

        return [
            template
            for template in self.list()
            if template.get("category") == category.upper()
        ]

    def is_approved(self, name, language="pt_BR"):

        template = self.get(name, language)

        return bool(
            template
            and template.get("status") == "APPROVED"
        )


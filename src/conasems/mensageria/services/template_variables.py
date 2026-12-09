
import re

from ..exceptions import MensageriaError


class TemplateVariables:

    PATTERN = re.compile(r"\{\{(\d+)\}\}")

    def __init__(self, template):

        self.template = template
        self.components = template.get("components", [])
        self.body = None

        for component in self.components:

            component_type = component.get(
                "type", ""
            ).upper()

            if component_type == "BODY":

                self.body = component.get("text", "")

            elif component_type == "HEADER":

                if (
                    component.get("format", "TEXT") != "TEXT"
                    or "{{" in component.get("text", "")
                ):

                    raise MensageriaError(
                        "Headers dinamicos ainda nao suportados."
                    )

            elif component_type == "BUTTONS":

                for button in component.get("buttons", []):

                    button_type = button.get("type")

                    if button_type == "URL":

                        if "{{" in button.get("url", ""):

                            raise MensageriaError(
                                "URL dinamica ainda nao suportada."
                            )

                    elif button_type not in (
                        "QUICK_REPLY",
                        "PHONE_NUMBER"
                    ):

                        raise MensageriaError(
                            "Tipo de botao nao suportado."
                        )

        if self.body is None:

            raise MensageriaError(
                "Template sem componente BODY."
            )

        self.positions = sorted({
            int(value)
            for value in self.PATTERN.findall(self.body)
        })

        remaining = self.PATTERN.sub("", self.body)

        if "{{" in remaining:

            raise MensageriaError(
                "Variaveis nomeadas ainda nao suportadas."
            )

        if self.positions != list(
            range(1, len(self.positions) + 1)
        ):

            raise MensageriaError(
                "Sequencia de variaveis invalida."
            )

    @property
    def count(self):

        return len(self.positions)

    def validate(self, parameters):

        if len(parameters) != self.count:

            raise MensageriaError(
                f"Template exige {self.count} variaveis, "
                f"mas foram informadas {len(parameters)}."
            )

        for index, value in enumerate(parameters, 1):

            if not isinstance(value, str) or not value.strip():

                raise MensageriaError(
                    f"Variavel {index} possui valor invalido."
                )

        return True

    def render(self, parameters):

        self.validate(parameters)

        return self.PATTERN.sub(
            lambda match: parameters[
                int(match.group(1)) - 1
            ],
            self.body
        )


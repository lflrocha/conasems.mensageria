
import os

from dotenv import load_dotenv

load_dotenv()


class Config:

    API_VERSION = os.getenv(
        "META_API_VERSION", "v25.0"
    )

    ACCESS_TOKEN = os.getenv("META_ACCESS_TOKEN")

    PHONE_NUMBER_ID = os.getenv(
        "META_PHONE_NUMBER_ID"
    )

    BUSINESS_ID = os.getenv("META_BUSINESS_ID")

    APP_ID = os.getenv("META_APP_ID")

    WABA_ID = os.getenv("META_WABA_ID")

    BASE_URL = (
        f"https://graph.facebook.com/{API_VERSION}"
    )

    TIMEOUT = 30

    @classmethod
    def validate(cls):

        required = {
            "META_ACCESS_TOKEN": cls.ACCESS_TOKEN,
            "META_PHONE_NUMBER_ID": cls.PHONE_NUMBER_ID,
        }

        missing = [
            name for name, value in required.items()
            if not value
        ]

        if missing:
            raise ValueError(
                "Variáveis não configuradas: "
                + ", ".join(missing)
            )


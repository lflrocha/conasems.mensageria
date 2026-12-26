
import os
import hmac
import logging

from dotenv import load_dotenv

from flask import (
    Flask,
    request,
    jsonify,
    Response,
)

from .storage import (
    init_db,
    save_event,
)

from .admin import init_admin
from .request_security import DEFAULT_BODY_LIMIT, valid_webhook_signature
from .indexing_policy import register_indexing


load_dotenv()


APP_SECRET = os.getenv("META_APP_SECRET")

VERIFY_TOKEN = os.getenv(
    "META_WEBHOOK_VERIFY_TOKEN"
)


if not APP_SECRET or not VERIFY_TOKEN:
    raise RuntimeError(
        "Credenciais do webhook não configuradas."
    )


logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s "
        "%(levelname)s "
        "%(message)s"
    )
)

logger = logging.getLogger(__name__)


app = Flask(__name__)

register_indexing(app)

app.config["MAX_CONTENT_LENGTH"] = DEFAULT_BODY_LIMIT

init_db()

init_admin(app)

def validate_signature(payload, signature):

    return valid_webhook_signature(APP_SECRET, payload, signature)


@app.route("/", methods=["GET"])
def index():

    return jsonify({
        "application": "Conasems Mensageria",
        "version": "0.1.0",
        "status": "online"
    })


@app.route("/health", methods=["GET"])
def health():

    return jsonify({
        "status": "ok"
    })


@app.route("/webhook/whatsapp", methods=["GET"])
def verify_webhook():

    mode = request.args.get("hub.mode")

    token = request.args.get(
        "hub.verify_token", ""
    )

    challenge = request.args.get(
        "hub.challenge"
    )

    valid_token = hmac.compare_digest(
        token.encode("utf-8"),
        VERIFY_TOKEN.encode("utf-8")
    )

    if (
        mode == "subscribe"
        and valid_token
        and challenge is not None
    ):

        logger.info(
            "Webhook verificado com sucesso."
        )

        return Response(
            challenge,
            status=200,
            mimetype="text/plain"
        )

    logger.warning(
        "Tentativa de verificação inválida."
    )

    return jsonify({
        "error": "Verification failed"
    }), 403


@app.route("/webhook/whatsapp", methods=["POST"])
def receive_webhook():

    raw_body = request.get_data()

    signature = request.headers.get(
        "X-Hub-Signature-256"
    )

    if not validate_signature(
        raw_body,
        signature
    ):

        logger.warning(
            "Assinatura do webhook inválida."
        )

        return jsonify({
            "error": "Invalid signature"
        }), 403

    try:
        payload = request.get_json(silent=True)
    except RecursionError:
        return jsonify({"error": "Invalid JSON"}), 400

    if not isinstance(payload, dict):

        return jsonify({
            "error": "Invalid JSON"
        }), 400

    if payload.get("object") != (
        "whatsapp_business_account"
    ):

        return jsonify({
            "error": "Unsupported object"
        }), 400

    try:

        inserted = save_event(payload)

    except Exception:

        logger.exception(
            "Erro ao armazenar evento."
        )

        return jsonify({
            "error": "Storage error"
        }), 500

    if inserted:

        logger.info(
            "Novo evento recebido e armazenado."
        )

    else:

        logger.info(
            "Evento duplicado ignorado."
        )

    return jsonify({
        "status": "received"
    }), 200


if __name__ == "__main__":

    app.run(
        host="127.0.0.1",
        port=8090,
        debug=False
    )


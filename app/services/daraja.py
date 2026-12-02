import base64
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


_access_token_cache = {"value": "", "expires_at": 0.0, "scope": None}


def daraja_configured(app):
    return bool(
        (app.config.get("DARAJA_CONSUMER_KEY") or "").strip()
        and (app.config.get("DARAJA_CONSUMER_SECRET") or "").strip()
        and (app.config.get("DARAJA_BUSINESS_SHORT_CODE") or "").strip()
        and (app.config.get("DARAJA_PASSKEY") or "").strip()
    )


def normalize_phone(value):
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if digits.startswith("254") and len(digits) == 12:
        return digits
    if digits.startswith("0") and len(digits) == 10:
        return "254" + digits[1:]
    if digits.startswith("7") and len(digits) == 9:
        return "254" + digits
    if digits.startswith("1") and len(digits) == 9:
        return "254" + digits
    return ""


def expected_stk_amount(total_cents):
    if not isinstance(total_cents, int) or total_cents <= 0 or total_cents % 100:
        raise DarajaRequestError(
            "The order total must be a positive whole-KSh amount for M-Pesa STK Push."
        )
    return total_cents // 100


def parse_callback_amount(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
        return None
    return int(amount)


def parse_transaction_time(value):
    value = str(value or "").strip()
    if not re.fullmatch(r"\d{14}", value):
        return None
    try:
        return datetime.strptime(value, "%Y%m%d%H%M%S")
    except ValueError:
        return None


def _base_urls(app):
    environment = (app.config.get("DARAJA_ENVIRONMENT") or "sandbox").strip().lower()
    if environment == "sandbox":
        return "https://sandbox.safaricom.co.ke", "sandbox"
    return "https://api.safaricom.co.ke", "production"


def get_access_token(app, timeout=20):
    if not daraja_configured(app):
        raise DarajaConfigurationError("Daraja credentials are not configured.")
    base_url, _ = _base_urls(app)
    scope = (base_url, app.config["DARAJA_CONSUMER_KEY"])
    now = time.monotonic()
    if (
        _access_token_cache["value"]
        and _access_token_cache["scope"] == scope
        and _access_token_cache["expires_at"] > now + 30
    ):
        return _access_token_cache["value"]

    credentials = (
        f"{app.config['DARAJA_CONSUMER_KEY']}:{app.config['DARAJA_CONSUMER_SECRET']}"
    ).encode("utf-8")
    authorization = base64.b64encode(credentials).decode("ascii")
    request = Request(
        f"{base_url}/oauth/v1/generate?grant_type=client_credentials",
        headers={
            "Authorization": f"Basic {authorization}",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise DarajaRequestError("Could not authenticate with Daraja.") from exc

    token = str(payload.get("access_token") or "").strip()
    expires_in = int(payload.get("expires_in") or 3600)
    if not token:
        raise DarajaRequestError("Daraja did not return an access token.")
    _access_token_cache["value"] = token
    _access_token_cache["expires_at"] = now + max(60, expires_in)
    _access_token_cache["scope"] = scope
    return token


class DarajaError(Exception):
    pass


class DarajaConfigurationError(DarajaError):
    pass


class DarajaRequestError(DarajaError):
    pass


def initiate_stk_push(app, order, phone, timeout=20):
    phone = normalize_phone(phone)
    if not phone:
        raise DarajaRequestError("Enter a valid Kenyan M-Pesa phone number.")
    if not daraja_configured(app):
        raise DarajaConfigurationError("Daraja STK Push is not configured.")
    if order.total_cents is None or order.total_cents <= 0:
        raise DarajaRequestError("The order total is not confirmed yet.")

    amount = expected_stk_amount(order.total_cents)

    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    base_url, _ = _base_urls(app)
    shortcode = str(app.config["DARAJA_BUSINESS_SHORT_CODE"]).strip()
    passkey = str(app.config["DARAJA_PASSKEY"]).strip()
    password = base64.b64encode(
        f"{shortcode}{passkey}{timestamp}".encode("utf-8")
    ).decode("ascii")
    callback_url = (
        (app.config.get("DARAJA_CALLBACK_URL") or "").strip()
        or f"{app.config.get('PUBLIC_BASE_URL', 'https://fitystore.top').rstrip('/')}/api/payments/daraja/callback"
    )
    payload = {
        "BusinessShortCode": shortcode,
        "Password": password,
        "Timestamp": timestamp,
        "TransactionType": app.config.get("DARAJA_TRANSACTION_TYPE") or "CustomerPayBillOnline",
        "Amount": amount,
        "PartyA": phone,
        "PartyB": shortcode,
        "PhoneNumber": phone,
        "CallBackURL": callback_url,
        "AccountReference": str(order.reference or "")[-12:],
        "TransactionDesc": f"FityStores order {order.reference}",
    }
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        f"{base_url}/mpesa/stkpush/v1/processrequest",
        data=body,
        headers={
            "Authorization": f"Bearer {get_access_token(app, timeout=timeout)}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise DarajaRequestError("Daraja STK Push could not be initiated.") from exc
    return result


def parse_stk_callback(payload):
    body = (payload or {}).get("Body", {})
    callback = body.get("stkCallback", {}) if isinstance(body, dict) else {}
    if not isinstance(callback, dict):
        callback = {}
    result_code = callback.get("ResultCode")
    result_description = str(callback.get("ResultDesc") or "").strip()
    try:
        result_code = None if isinstance(result_code, bool) else int(result_code)
    except (TypeError, ValueError):
        result_code = None

    metadata = {}
    callback_metadata = callback.get("CallbackMetadata", {})
    items = callback_metadata.get("Item", []) if isinstance(callback_metadata, dict) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "").strip()
        if name:
            metadata[name] = item.get("Value")
    return {
        "merchant_request_id": str(callback.get("MerchantRequestID") or "").strip(),
        "checkout_request_id": str(callback.get("CheckoutRequestID") or "").strip(),
        "result_code": result_code,
        "result_description": result_description,
        "receipt": str(metadata.get("MpesaReceiptNumber") or "").strip(),
        "amount": metadata.get("Amount"),
        "phone": normalize_phone(metadata.get("PhoneNumber")),
        "transaction_time": metadata.get("TransactionDate"),
    }

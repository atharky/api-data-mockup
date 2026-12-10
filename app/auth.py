"""Validación del token de Entra ID, hecha en el código para poder registrar por qué se rechaza.

Configuración por variables de entorno:
  TENANT_ID          id. del tenant de Entra (obligatoria)
  ALLOWED_AUDIENCES  audiencias aceptadas, separadas por comas
  REQUIRED_ROLE      rol de aplicación exigido (por defecto Orders.Read)
"""
import os
from functools import lru_cache

import jwt
from fastapi import HTTPException, Request

# Claims que se registran y se devuelven en /v1/whoami. Ninguno es secreto.
DIAGNOSTIC_CLAIMS = ("aud", "iss", "tid", "appid", "azp", "roles", "ver")
KNOWN_SCHEMES = ("bearer", "basic", "negotiate", "ntlm", "digest")

# Excepciones de PyJWT -> (estado HTTP, motivo). El orden importa: primero las subclases.
REJECTIONS = [
    (jwt.PyJWKClientConnectionError, 503, "jwks_unavailable"),
    (jwt.PyJWKClientError, 401, "unknown_signing_key"),
    (jwt.ExpiredSignatureError, 401, "token_expired"),
    (jwt.InvalidAudienceError, 401, "invalid_audience"),
    (jwt.InvalidIssuerError, 401, "invalid_issuer"),
    (jwt.MissingRequiredClaimError, 401, "missing_claim"),
    (jwt.InvalidSignatureError, 401, "invalid_signature"),
    (jwt.DecodeError, 401, "malformed_token"),
    (jwt.InvalidTokenError, 401, "invalid_token"),
]


class AuthError(Exception):
    def __init__(self, status: int, reason: str, detail: str = ""):
        self.status, self.reason, self.detail = status, reason, detail


def tenant_id() -> str:
    return os.environ["TENANT_ID"]


def allowed_audiences() -> list[str]:
    # Se lee en cada petición: cambiar la variable basta, no hay que redesplegar código.
    return [a.strip() for a in os.environ.get("ALLOWED_AUDIENCES", "").split(",") if a.strip()]


def required_role() -> str:
    return os.environ.get("REQUIRED_ROLE", "Orders.Read")


def accepted_issuers() -> list[str]:
    return [
        f"https://sts.windows.net/{tenant_id()}/",                 # tokens v1
        f"https://login.microsoftonline.com/{tenant_id()}/v2.0",   # tokens v2
    ]


def challenge() -> str:
    return f'Bearer authorization_uri="https://login.microsoftonline.com/{tenant_id()}/oauth2/authorize"'


@lru_cache
def _jwks_client() -> jwt.PyJWKClient:
    # Las mismas claves del tenant firman los tokens v1 y v2.
    return jwt.PyJWKClient(f"https://login.microsoftonline.com/{tenant_id()}/discovery/v2.0/keys")


def get_signing_key(token: str):
    """Clave pública que firmó el token. Los tests la sustituyen por una clave local."""
    return _jwks_client().get_signing_key_from_jwt(token).key


def read_authorization(request: Request) -> tuple[str | None, str | None]:
    """Devuelve (esquema, token) de la cabecera Authorization, o (None, None) si no llega."""
    header = request.headers.get("authorization")
    if header is None:
        return None, None
    scheme, _, token = header.partition(" ")
    return scheme, token.strip() or None


def loggable_scheme(scheme: str | None) -> str | None:
    # Si el cliente manda el token sin esquema, el "esquema" sería el propio token: no se registra.
    if scheme is None:
        return None
    return scheme if scheme.lower() in KNOWN_SCHEMES else "other"


def unverified_claims(token: str | None) -> dict:
    """Claims de diagnóstico leídos SIN validar, para verlos aunque el token se rechace."""
    if not token:
        return {}
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
    except jwt.InvalidTokenError:
        return {}
    return {name: claims[name] for name in DIAGNOSTIC_CLAIMS if name in claims}


def validate(token: str) -> dict:
    """Comprueba firma, emisor, caducidad y audiencia. Devuelve los claims o lanza AuthError."""
    try:
        return jwt.decode(
            token,
            get_signing_key(token),
            algorithms=["RS256"],
            audience=allowed_audiences(),
            issuer=accepted_issuers(),
            options={"require": ["exp", "iss", "aud"]},
        )
    except (jwt.PyJWKClientError, jwt.InvalidTokenError) as error:
        for error_type, status, reason in REJECTIONS:
            if isinstance(error, error_type):
                raise AuthError(status, reason, str(error)) from error
        raise


def authenticate(request: Request) -> dict:
    scheme, token = read_authorization(request)
    if scheme is None:
        raise AuthError(401, "missing_authorization_header")
    if scheme.lower() != "bearer":
        raise AuthError(401, "unsupported_scheme")
    if not token:
        raise AuthError(401, "empty_bearer_token")
    claims = validate(token)
    if required_role() not in (claims.get("roles") or []):
        raise AuthError(403, "missing_role", f"The token lacks the app role {required_role()}")
    return claims


def require_token(request: Request) -> dict:
    """Dependencia de FastAPI para los endpoints protegidos.

    Deja el resultado en request.state.auth para que el middleware de diagnóstico lo registre.
    """
    try:
        claims = authenticate(request)
    except AuthError as error:
        request.state.auth = {"result": "rejected", "reason": error.reason, "detail": error.detail}
        headers = {"WWW-Authenticate": challenge()} if error.status == 401 else None
        raise HTTPException(error.status, {"error": error.reason, "detail": error.detail}, headers)
    request.state.auth = {"result": "accepted", "reason": None, "detail": ""}
    return claims

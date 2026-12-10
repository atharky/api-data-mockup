"""API de prueba para observar qué token envía Power BI con una credencial de service principal."""
import json
import os

from fastapi import Depends, FastAPI, Query, Request

from . import auth, orders

VERSION = os.environ.get("APP_VERSION", "dev")

app = FastAPI(title="api-data-mockup", version=VERSION)


@app.middleware("http")
async def log_request(request: Request, call_next):
    """Una línea JSON por petición (salvo /health), también para rutas inexistentes.

    Nunca se registra el token ni la cabecera Authorization: solo si llegó, su esquema
    y unos claims no sensibles leídos sin validar.
    """
    response = await call_next(request)
    if request.url.path != "/health":
        scheme, token = auth.read_authorization(request)
        is_bearer = scheme is not None and scheme.lower() == "bearer"
        outcome = getattr(request.state, "auth", {"result": "not_protected", "reason": None, "detail": ""})
        # print y no logging: sale una línea JSON limpia en stdout, que es lo que recoge App Service.
        print(json.dumps({
            "event": "request",
            "method": request.method,
            "path": request.url.path,
            "query": request.url.query,
            "status": response.status_code,
            "has_authorization": scheme is not None,
            "scheme": auth.loggable_scheme(scheme),
            "token_present": token is not None,
            "claims": auth.unverified_claims(token) if is_bearer else {},
            **outcome,
            "user_agent": request.headers.get("user-agent"),
        }), flush=True)
    return response


@app.get("/health")
def health():
    return {"status": "ok", "version": VERSION}


@app.get("/")
def root(claims: dict = Depends(auth.require_token)):
    # Power BI prueba la conexión contra la URL base del origen, sin RelativePath.
    return {"service": "api-data-mockup", "version": VERSION}


@app.get("/v1/orders")
def list_orders(
    page: int = Query(1, ge=1),
    limit: int = Query(100, ge=1, le=100),
    status: str | None = None,
    claims: dict = Depends(auth.require_token),
):
    return orders.get_page(page, limit, status)


@app.get("/v1/whoami")
def whoami(claims: dict = Depends(auth.require_token)):
    return {name: claims[name] for name in (*auth.DIAGNOSTIC_CLAIMS, "exp") if name in claims}

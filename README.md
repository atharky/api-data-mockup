# api-data-mockup

API de prueba para comprobar dos cosas sobre Power BI y `Web.Contents`:

1. Si el servicio de Power BI refresca un modelo semántico que llama a una API protegida con Entra ID cuando la credencial del origen web es de tipo «Service principal».
2. Qué token envía en ese caso, sobre todo con qué audiencia (`aud`).

Es un mockup para un experimento, no un producto. La API valida el token en su propio código y registra una línea de diagnóstico por cada petición, también cuando la rechaza.

## Qué contiene

| Ruta | Contenido |
| --- | --- |
| [app/](app/) | La API (FastAPI): [main.py](app/main.py) con los endpoints y el log, [auth.py](app/auth.py) con la validación del token, [orders.py](app/orders.py) con los datos ficticios. |
| [tests/](tests/) | Tests de la validación con una clave de firma generada en el propio test. |
| [infra/main.bicep](infra/main.bicep) | App Service en Linux, Key Vault y, con el plan B1, Log Analytics. |
| [scripts/](scripts/) | `setup-entra.ps1`, `deploy.ps1` y `destroy.ps1`. |

### Endpoints

| Endpoint | Autenticación | Respuesta |
| --- | --- | --- |
| `GET /health` | Ninguna | Estado y versión. |
| `GET /v1/orders` | Token con el rol `Orders.Read` | 250 pedidos ficticios, paginados. Parámetros: `page` (1), `limit` (100, máximo 100; un valor mayor devuelve `422`) y `status` (`open`, `closed` o `cancelled`). |
| `GET /v1/whoami` | Token con el rol `Orders.Read` | Los claims `aud`, `iss`, `tid`, `appid` o `azp`, `roles`, `ver` y `exp` del token recibido. |
| `GET /` | Token con el rol `Orders.Read` | Nombre y versión. Existe porque Power BI prueba la conexión contra la URL base del origen, sin el `RelativePath`. |

Sin token o con un token inválido la respuesta es `401` con la cabecera `WWW-Authenticate: Bearer authorization_uri="https://login.microsoftonline.com/<tenant>/oauth2/authorize"`. Con un token válido que no lleva el rol, `403`. En los dos casos el cuerpo indica el motivo, por ejemplo `{"detail": {"error": "invalid_audience", "detail": "Audience doesn't match"}}`.

### Configuración

La API se configura con variables de entorno, que en Azure son los ajustes de la aplicación web:

| Variable | Valor |
| --- | --- |
| `TENANT_ID` | Id. del tenant. El Bicep lo toma de la suscripción. |
| `ALLOWED_AUDIENCES` | Audiencias aceptadas, separadas por comas. Se lee en cada petición. |
| `REQUIRED_ROLE` | Rol exigido. Por defecto `Orders.Read`. |
| `APP_VERSION` | Versión que devuelve `/health`. |

## El URI de id. de aplicación

El registro de la API usa **`api://<client-id>`**. Lo he elegido porque Entra lo admite siempre, sin tener un dominio verificado, y basta para probar la API con `curl`.

Con ese URI, la audiencia del token depende de la versión de token que emita Entra para la API:

| Versión del token | `aud` | `iss` |
| --- | --- | --- |
| v1 (la que emite un registro nuevo) | `api://<client-id>` | `https://sts.windows.net/<tenant>/` |
| v2 (`api.requestedAccessTokenVersion = 2`) | `<client-id>` | `https://login.microsoftonline.com/<tenant>/v2.0` |

La API acepta las dos audiencias y los dos emisores desde el primer despliegue.

### La alternativa: la URL pública de la API

La documentación de Power Query dice que, con la credencial «Cuenta organizativa», `Web.Contents` pide un token cuya audiencia es el origen de la URL: para `https://mi-api.azurewebsites.net/v1/orders` pediría `https://mi-api.azurewebsites.net`, y espera que ese sea el URI de id. de aplicación de la API ([Authentication in desktop apps](https://learn.microsoft.com/power-query/connector-authentication#connecting-with-microsoft-entra-id-using-the-web-and-odata-connectors)). No dice si la credencial «Service principal» hace lo mismo: es lo que mide este experimento.

Si resulta que sí, hay un obstáculo. Entra solo admite un URI `https://` cuando su dominio está verificado en el tenant ([restricciones de los URI de id.](https://learn.microsoft.com/entra/identity-platform/identifier-uri-restrictions)), y `azurewebsites.net` no es tuyo. No podrás registrar `https://<app>.azurewebsites.net`. Las consecuencias son dos:

- **El token no llegará a la API.** Entra rechazará la petición de token con el error `AADSTS500011` («resource principal not found»), y en el log de la API solo verás, como mucho, la llamada anónima previa. La audiencia que pidió Power BI se ve en el centro de administración de Entra, en *Registros de inicio de sesión* > *Inicios de sesión de la entidad de servicio*, columna *Recurso*.
- **Para continuar haría falta un dominio propio** verificado en el tenant y asignado a la aplicación web (el plan F1 no admite dominios propios; el B1 sí). Entonces:

  ```powershell
  # Añade el URI al registro de la API (hay que pasar la lista completa)
  az ad app update --id <client-id-api> --identifier-uris "api://<client-id-api>" "https://api.midominio.com"
  # Y acepta esa audiencia en la API
  az webapp config appsettings set -g <grupo> -n <app-web> --settings "ALLOWED_AUDIENCES=api://<client-id-api>,<client-id-api>,https://api.midominio.com"
  ```

### Añadir una audiencia sin redesplegar

```powershell
az webapp config appsettings set -g <grupo> -n <app-web> --settings "ALLOWED_AUDIENCES=<lista completa separada por comas>"
```

App Service reinicia la aplicación al cambiar el ajuste. `deploy.ps1` conserva el valor en los despliegues siguientes, salvo que le pases `-Audiences`.

## Despliegue

Requisitos: Azure CLI, PowerShell 7.4 o posterior y una sesión iniciada con `az login` en la suscripción de destino. Tu usuario necesita permiso para crear registros de aplicación y conceder roles de aplicación en el tenant (por ejemplo, Administrador de aplicaciones) y Colaborador en la suscripción.

`<prefijo>` son de 3 a 10 minúsculas o dígitos y empieza por letra; usa el mismo en los tres scripts.

1. **Registros de aplicación.** Crea `<prefijo>-api` (URI y rol `Orders.Read`) y `<prefijo>-client` (con el rol concedido). No crea ningún secreto.

   ```powershell
   ./scripts/setup-entra.ps1 -Prefix <prefijo>
   ```

2. **Infraestructura, secreto y código.** Crea el grupo de recursos, despliega el Bicep, genera el secreto del cliente y lo guarda en el Key Vault, y publica el código.

   ```powershell
   ./scripts/deploy.ps1 -Prefix <prefijo> -ResourceGroup <grupo> -Location westeurope
   ```

   Al terminar muestra la URL de la API y los nombres de la aplicación web y del Key Vault. El secreto no se imprime.

3. **Comprobación.** `https://<host>/health` debe responder `{"status":"ok",…}`. La primera petición tarda: el plan gratuito arranca la aplicación bajo demanda.

Los dos scripts se pueden repetir. Opciones de `deploy.ps1`:

| Opción | Efecto |
| --- | --- |
| `-Sku B1` | Plan Basic (unos 13 USD al mes) con Log Analytics y sin arranque en frío. Por defecto `F1`, gratuito. |
| `-Audiences a,b` | Sustituye la lista de audiencias aceptadas. |
| `-RotateSecret` | Genera un secreto nuevo, que sustituye al anterior. |

### Leer el secreto del cliente

```powershell
az keyvault secret show --vault-name <key-vault> --name client-secret --query value -o tsv
```

Imprime el secreto en la terminal. Para no verlo, cópialo al portapapeles añadiendo `| Set-Clipboard`. El Key Vault solo da acceso al usuario que ejecutó `deploy.ps1`. El secreto caduca al año.

## Probar con un token de client credentials

```powershell
$api      = 'https://<host>'
$tenant   = az account show --query tenantId -o tsv
$apiId    = az ad app list --filter "displayName eq '<prefijo>-api'" --query "[0].appId" -o tsv
$clientId = az ad app list --filter "displayName eq '<prefijo>-client'" --query "[0].appId" -o tsv
$secret   = az keyvault secret show --vault-name <key-vault> --name client-secret --query value -o tsv

$token = (Invoke-RestMethod -Method Post -Uri "https://login.microsoftonline.com/$tenant/oauth2/v2.0/token" -Body @{
    grant_type    = 'client_credentials'
    client_id     = $clientId
    client_secret = $secret
    scope         = "api://$apiId/.default"
}).access_token

Invoke-RestMethod "$api/v1/whoami" -Headers @{ Authorization = "Bearer $token" }
(Invoke-RestMethod "$api/v1/orders?limit=5" -Headers @{ Authorization = "Bearer $token" }).pagination
```

Con `curl`, para ver el `401` y su cabecera:

```powershell
curl.exe -i "$api/v1/orders"
curl.exe -s -H "Authorization: Bearer $token" "$api/v1/orders?page=3&status=closed"
```

Un rol recién concedido puede tardar un minuto en aparecer en los tokens. Si `whoami` responde `403` con `missing_role`, pide un token nuevo.

## Logs de diagnóstico

Cada petición, salvo las de `/health`, escribe una línea JSON:

```json
{"event": "request", "method": "GET", "path": "/v1/orders", "query": "page=1", "status": 401,
 "has_authorization": true, "scheme": "Bearer", "token_present": true,
 "claims": {"aud": "https://…", "iss": "https://sts.windows.net/…/", "tid": "…", "appid": "…", "roles": ["Orders.Read"], "ver": "1.0"},
 "result": "rejected", "reason": "invalid_audience", "detail": "Audience doesn't match",
 "user_agent": "Microsoft.Data.Mashup (…)"}
```

- `claims` se lee **sin validar** el token, así que aparece aunque la petición se rechace.
- `result` vale `accepted`, `rejected` o `not_protected` (rutas sin autenticación o inexistentes).
- Nunca se registra el token ni la cabecera `Authorization`. Si el esquema no es uno conocido, se registra como `other`.

Valores de `reason`:

| `reason` | Significado |
| --- | --- |
| `missing_authorization_header` | Petición anónima. |
| `empty_bearer_token` | Llegó `Authorization: Bearer` sin token. Es lo que envía Power Query para provocar el `401` inicial. |
| `unsupported_scheme` | Esquema distinto de `Bearer`. |
| `malformed_token` | No es un JWT. |
| `unknown_signing_key` | El token no está firmado con una clave del tenant. |
| `invalid_signature` | La firma no es válida. |
| `token_expired` | Caducado. |
| `invalid_issuer` | Emisor de otro tenant. |
| `invalid_audience` | `aud` no está en `ALLOWED_AUDIENCES`. |
| `missing_claim` | Falta `exp`, `iss` o `aud`. |
| `missing_role` | Token válido sin el rol `Orders.Read` (`403`). |
| `jwks_unavailable` | La API no pudo descargar las claves del tenant (`503`). |

### Con el plan F1: stream de logs

En directo, filtrando las líneas de diagnóstico:

```powershell
az webapp log tail -g <grupo> -n <app-web> | Select-String '"event"'
```

Para revisar lo ocurrido, descarga los ficheros (se conservan 3 días o 35 MB):

```powershell
az webapp log download -g <grupo> -n <app-web> --log-file "$env:TEMP\logs.zip"
```

### Con el plan B1: Log Analytics

En el portal, en el área de trabajo `<prefijo>-logs` > *Registros*. Los datos tardan unos minutos en llegar.

```kusto
AppServiceConsoleLogs
| where ResultDescription has '"event"'
| extend d = parse_json(extract(@"(\{.*\})", 1, ResultDescription))
| project TimeGenerated, path = d.path, status = d.status, result = d.result, reason = d.reason,
          scheme = d.scheme, aud = d.claims.aud, ver = d.claims.ver, appid = coalesce(d.claims.appid, d.claims.azp),
          user_agent = d.user_agent
| order by TimeGenerated desc
```

## Power BI

### Consulta M

URL base fija y `RelativePath`, para que el servicio reconozca un único origen (`https://<host>`):

```powerquery
let
    BaseUrl = "https://<host>",
    GetPage = (page as number) =>
        Json.Document(Web.Contents(BaseUrl, [
            RelativePath = "v1/orders",
            Query = [page = Number.ToText(page), limit = "100"]
        ])),
    First  = GetPage(1),
    Pages  = List.Transform({1..First[pagination][pages]}, each GetPage(_)[data]),
    Orders = Table.FromRecords(List.Combine(Pages)),
    Typed  = Table.TransformColumnTypes(Orders, {
        {"id", Int64.Type}, {"amount", type number}, {"created_at", type datetime}
    })
in
    Typed
```

### Credencial «Service principal» en el servicio

La documentación del conector Web incluye «Service principal» entre los tipos de autenticación de `Web.Contents` y dice que no funciona a través de una puerta de enlace local ni de red virtual ([Web](https://learn.microsoft.com/power-query/connectors/web/web)). No he podido comprobar las pantallas en un tenant, así que los nombres de las opciones pueden variar.

1. Publica el modelo desde Power BI Desktop. Anota antes qué ofrece Desktop en el cuadro de credenciales del origen: es la primera fila de la tabla de resultados.
2. En el servicio, abre la configuración del modelo semántico > *Credenciales del origen de datos* > *Editar credenciales* del origen `https://<host>`.
3. En *Método de autenticación* elige *Service principal* (*Entidad de servicio*) y rellena:
   - *Id. de inquilino*: el del tenant.
   - *Id. de la entidad de servicio*: el client id de `<prefijo>-client`.
   - *Clave de la entidad de servicio*: el secreto del Key Vault.
4. Deja la prueba de conexión activada la primera vez. Va contra `https://<host>/`, que está protegida, así que también deja rastro en el log.
5. Si ese cuadro no ofrece *Service principal*, crea una conexión en la nube: *Configuración* > *Administrar conexiones y puertas de enlace* > *Nueva* > *Nube* > tipo *Web*, con la misma URL base y los mismos datos, y asígnala al modelo en *Conexiones de puerta de enlace y de nube*.
6. Lanza una actualización y consulta el log.

Qué mirar en cada prueba:

- Si hay una petición previa anónima o con `empty_bearer_token`, y con qué `user_agent`.
- El `aud` y el `ver` de `claims`, aunque el resultado sea `rejected`.
- Si no llega ninguna petición con token, busca el fallo en los registros de inicio de sesión de Entra (ver [la alternativa](#la-alternativa-la-url-pública-de-la-api)).

### Resultados

| Fecha | Cliente (Desktop / servicio) | Tipo de credencial | ¿Llamada previa sin token? | `aud` recibida | `ver` | `appid` / `azp` | `User-Agent` | Resultado y motivo | Notas |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
|  | Desktop |  |  |  |  |  |  |  |  |
|  | Servicio: prueba de conexión |  |  |  |  |  |  |  |  |
|  | Servicio: actualización manual |  |  |  |  |  |  |  |  |
|  | Servicio: actualización programada |  |  |  |  |  |  |  |  |
|  |  |  |  |  |  |  |  |  |  |

## Desarrollo local

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest

$env:TENANT_ID = '<id. del tenant>'
$env:ALLOWED_AUDIENCES = 'api://<client-id-api>'
.\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

## Borrarlo todo

```powershell
./scripts/destroy.ps1 -Prefix <prefijo> -ResourceGroup <grupo> -IncludeEntra
```

Borra el grupo de recursos, purga el Key Vault (si no, su nombre queda ocupado 7 días) y elimina los dos registros de aplicación. Sin `-IncludeEntra` conserva los registros. Pide confirmación salvo con `-Force`.

Los registros borrados pasan 30 días en *Registros de aplicaciones* > *Aplicaciones eliminadas*. Si vuelves a ejecutar `setup-entra.ps1` en ese plazo se crean registros nuevos, con otros client id.

Quedan fuera del script la credencial y la conexión que hayas creado en Power BI.

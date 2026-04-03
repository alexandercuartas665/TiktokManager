# RedContact - Gestor de Cuentas Sociales

Prototipo funcional para:

- Configurar cuentas por red social (TikTok, Instagram, Facebook, YouTube).
- Guardar tokens cifrados en SQLite.
- Probar si el token funciona.
- Ejecutar pruebas de lectura/escritura de comentarios.
- Ejecutar pruebas de lectura/escritura de mensajes directos (donde la API de la red lo permite).

## Stack

- Python + FastAPI
- SQLAlchemy + SQLite
- Frontend prototipo: `Documentacion/prototipo.html`
- Docker / Docker Compose

## Ejecutar local sin Docker

1. Crear y activar entorno virtual.
2. Instalar dependencias:

```bash
pip install -r requirements.txt
```

3. Copiar variables de entorno:

```powershell
Copy-Item .env.example .env
```

4. Levantar API:

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8010
```

5. Abrir:

- Prototipo: `http://localhost:8010/`
- OpenAPI: `http://localhost:8010/docs`

## Ejecutar con Docker

1. Crear `.env` desde `.env.example`.
2. Levantar contenedor:

```bash
docker compose up --build
```

3. Abrir `http://localhost:8010/`.

## Variables importantes

- `SIMULATION_MODE=false`: usa conectores reales.
- `SIMULATION_MODE=true`: fuerza simulador para todas las redes.
- `TOKEN_ENCRYPTION_SECRET`: secreto para cifrar tokens en DB.
- `DATABASE_URL=sqlite:///./data/redcontact.db`

## Endpoints clave

- `GET /api/health`
- `GET /api/accounts`
- `PUT /api/accounts/{platform}`
- `POST /api/accounts/{platform}/test-token`
- `POST /api/accounts/{platform}/test-read-comments`
- `POST /api/accounts/{platform}/test-write-comment`
- `POST /api/accounts/{platform}/test-read-messages`
- `POST /api/accounts/{platform}/test-write-dm`
- `POST /api/accounts/tiktok/oauth/auth-url`
- `POST /api/accounts/tiktok/oauth/exchange-code`
- `POST /api/accounts/tiktok/oauth/refresh`
- `POST /api/accounts/tiktok-business/oauth/auth-url`
- `POST /api/accounts/tiktok-business/oauth/exchange-code`
- `POST /api/accounts/tiktok-business/oauth/refresh`
- `GET /api/inbox`
- `POST /api/inbox/sync/tiktok`
- `POST /api/inbox/sync/tiktok-business`
- `POST /api/inbox/{item_id}/reply/tiktok-business`
- `POST /api/inbox/{item_id}/scrape-comments` (experimental)
- `GET /api/videos`
- `POST /api/videos/sync/tiktok`
- `POST /api/videos/sync/tiktok-business`

## Notas de capacidades por red (modo real)

- Facebook/Instagram (Meta): validación token y comentarios por Graph API.
- Facebook: envío de DM vía Messenger API (requiere permisos).
- Instagram DM: requiere configuración adicional de Instagram Messaging.
- YouTube: lectura/respuesta a comentarios con OAuth.
- YouTube DM: no disponible en Data API.
- TikTok: validación de token, listado de videos y sincronización a bandeja.
- El módulo "Videos TikTok" sincroniza videos cargados y almacena métricas base (comentarios, likes, vistas).
- Si no hay acceso a Research API, la sincronización guarda resúmenes por video usando `comment_count` (sin texto de comentario).
- Para texto completo de comentarios se requiere Research API (`research.data.basic`) y client access token habilitado.
- Existe un scraping experimental de HTML público por item de bandeja; puede fallar por cambios de front, login o anti-bot.

## Flujo TikTok OAuth (sandbox o producción)

1. Configura `client_key`, `client_secret` y `redirect_uri` en la sección TikTok del prototipo.
2. Usa **Generar URL OAuth** para abrir autorización en TikTok.
3. Después del login, copia el `code` devuelto por TikTok.
4. Usa **Canjear Code** para guardar `access_token` y `refresh_token`.
5. Si expira el token, usa **Refresh Token**.
6. En Bandeja, usa **Sync TikTok** para descargar comentarios y almacenarlos en inbox.

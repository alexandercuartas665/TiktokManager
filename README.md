# RedContact - Gestor de Cuentas Sociales

Prototipo funcional para:

- Configurar cuentas por red social (TikTok, Instagram, Facebook, YouTube).
- Guardar tokens cifrados en SQLite.
- Probar si el token funciona.
- Ejecutar pruebas de lectura/escritura de comentarios.
- Ejecutar pruebas de lectura/escritura de mensajes directos (donde la API de la red lo permite).

## Stack

- Python + FastAPI
- SQLAlchemy + SQLite/PostgreSQL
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

Opcional (recomendado): inicializar DB manualmente antes de levantar.

```bash
python scripts/init_db.py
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
- `DATABASE_CONFIG_ENABLED=true`: habilita lectura de `config/database.json`.
- `DATABASE_CONFIG_FILE=config/database.json`: archivo JSON para elegir SQLite o PostgreSQL.

## Configuracion de base de datos en JSON

Archivo: `config/database.json`

```json
{
  "active": "sqlite",
  "sqlite": { "path": "./data/redcontact_business_v2.db" },
  "postgres": {
    "driver": "postgresql+psycopg2",
    "host": "localhost",
    "port": 5432,
    "database": "redcontact_business_v2",
    "user": "redcontact",
    "password": "redcontact"
  }
}
```

Notas:
- Si `active=postgres`, la API se conecta a PostgreSQL.
- Al iniciar, la app ejecuta `create_all` y deja tablas listas.
- Si defines `DATABASE_URL` en el entorno del proceso, ese valor tiene prioridad.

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
- `GET /api/inbox/{item_id}/messages`
- `POST /api/inbox/{item_id}/messages/send`
- `GET /api/videos`
- `POST /api/videos/sync/tiktok`
- `POST /api/videos/sync/tiktok-business`
- `GET /api/dashboard/metrics`
- `GET /api/leads`
- `POST /api/leads/from-inbox/{item_id}`

## Log de errores de respuesta

- Archivo: `logs/reply_errors.log`
- Se registra cuando una respuesta falla desde la bandeja (`/api/inbox/{item_id}/messages/send`), incluyendo contexto del item, detalle técnico y estado HTTP si aplica.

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

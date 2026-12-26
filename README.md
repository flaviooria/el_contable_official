# El Contable v2

Gestión de cuentas personales: importa `plantilla_movimientos.xlsx` (Fecha `dd/mm/aaaa`, Concepto, Movimiento, Importe, Disponible), clasifica y aprende categorías, y muestra resumen mensual, gráficos, gastos hormiga y proyección.

## Arrancar en local

```bash
uv sync
export CONTABLE_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
export CONTABLE_DB=data/contable.db            # opcional, este es el valor por defecto
uv run python -m app.admin.create_admin tu@email.com   # imprime un enlace de un solo uso (15 min)
uv run uvicorn app.main:app --reload
```

Copia `.env.example` a `.env` (mise lo carga). Para que las invitaciones se envíen por correo, rellena `SMTP_*` y `APP_BASE_URL`; si no, el admin ve el enlace en pantalla y se lo pasa al usuario.

Abre el enlace, elige tu contraseña y entrarás directamente. Si caduca, vuelve a ejecutar `create_admin` (con un usuario que ya existe genera un enlace nuevo, sirve para recuperar el acceso). El JWT de sesión dura 8 h, así que si cambias `CONTABLE_SECRET_KEY` se cierran todas las sesiones.

Convenciones y decisiones de diseño: [AGENTS.md](AGENTS.md).

## Calidad

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

## Estructura (vertical slicing)

`app/<feature>/{router.py, service.py, templates/}` para `auth`, `admin`, `accounts`, `transactions`, `categories`, `periods`, `pots`, `people` y `reports`. `db.py` contiene el esquema de SQLite y `security.py` las contraseñas (argon2), el JWT y las dependencias `CurrentUser` y `AdminUser`. Todas las consultas filtran por el `user_id` del JWT.

## Probar la imagen de producción en local

```bash
mise run secrets      # una vez: crea ./secrets (no se sube a git)
mise run docker-up    # docker compose up --build -> http://localhost:8090 (el 8000 queda para mise run dev)
```

Usa el mismo Dockerfile, los Docker secrets y las restricciones de producción (`compose.yml`). El admin es `CONTABLE_ADMIN_EMAIL` (por defecto `admin@example.com`) con la contraseña de `secrets/contable_admin_password.txt`; los correos van a tu Mailpit (`localhost:1025`).

## Despliegue (VPS con Traefik)

GitHub Actions (`.github/workflows/deploy.yml`, lanzado a mano) pasa los tests, construye `ghcr.io/flaviooria/el-contable-v2:sha-<commit>`, entra por SSH en el VPS y ejecuta `compose.prod.yml`. La app se sirve en `https://contable.${DOMAIN}`, en la red `proxy` de Traefik (entrypoint `websecure`, certresolver `cf`). `create_admin.py` no está en la imagen: el admin se define con `CONTABLE_ADMIN_EMAIL` y su contraseña como Docker secret.

Preparar el VPS (una vez):

```bash
# Como usuario deploy: si la carpeta es de otro usuario, git rechaza el pull del workflow ("dubious ownership")
git clone https://github.com/flaviooria/<repo>.git /opt/apps/<repo> && cd /opt/apps/<repo>
cp .env.prod.example .env.prod          # DOMAIN, CONTABLE_ADMIN_EMAIL, SMTP_*
python3 scripts/generate_secrets.py     # pide las contraseñas sin mostrarlas; carpeta 0700, ficheros 0444
```

Secrets del repo en GitHub: `VPS_HOST`, `VPS_USER`, `VPS_DEPLOY_KEY` y `VPS_KNOWN_HOSTS` (y opcionalmente la variable `VPS_DEPLOY_PATH`; por defecto `/opt/apps/<nombre del repo>`). La imagen la sube el `GITHUB_TOKEN` automático. Si el paquete de GHCR es público, el VPS la descarga sin credenciales; si es privado, añade también `VPS_GHCR_USERNAME` y `VPS_GHCR_TOKEN` (PAT classic con solo `read:packages`). GHCR crea el paquete como privado: tras el primer deploy, hazlo público en *Packages → el-contable-v2 → Package settings* y relanza el workflow. En el VPS, clona el repo por HTTPS (al ser público no necesita deploy key). Despliega desde *Actions → deploy → Run workflow*; el campo `git_sha` permite desplegar un commit concreto.

Para cambiar la contraseña del admin: edita `secrets/contable_admin_password.txt` y `docker compose -f compose.prod.yml --env-file .env.prod --env-file .env.deploy up -d --force-recreate`.

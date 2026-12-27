# AGENTS.md · El Contable v2

Guía para cualquier agente (o persona) que trabaje en este repo. El README explica cómo arrancar y desplegar; aquí están las convenciones y las decisiones de diseño.

## Qué es

App web de finanzas personales. Cada usuario importa el Excel de su banco (`plantilla_movimientos.xlsx`: Fecha `dd/mm/aaaa`, Concepto, Movimiento, Importe, Disponible). La app clasifica los movimientos en categorías, aprende de lo que corrige el usuario y muestra un resumen con gráficos, gastos hormiga, proyección de gasto y exportación a Excel. **Maneja datos bancarios reales**: la privacidad no es opcional.

## Stack y comandos

- Python 3.14 con **uv**, **FastAPI** y **Jinja2** (HTML renderizado en servidor), **SQLite**, pandas y openpyxl.
- Frontend: **[Basecoat](https://basecoatui.com)** (estilo shadcn en HTML, pack *Maia*) sobre **Tailwind CSS 4**, más Chart.js. Sin frameworks JS. Temas: *Corporate* en claro y *Dracula* en oscuro (tokens en `app/static/src/app.css`); el cambio de tema es el Theme Switcher de Basecoat (`basecoat.min.js`). Todo el JS propio está en `app/static/app.js`, nunca inline, porque la CSP es `script-src 'self'`.
- CSS: se edita `app/static/src/app.css` (tema de marca y ajustes) y se compila con `mise run css` (CLI standalone de Tailwind, sin Node) a `app/static/app.css`, que se versiona. `mise run check` falla si está desactualizado. Componentes de Basecoat con su HTML documentado (`btn` + `data-variant`, `card`, `field`, `alert`, `table`…); para importes, `text-positive` / `text-negative`.
- Herramientas: **ruff** (lint y formato, línea de 110), **mypy strict** y **pytest**.

```bash
mise run dev     # app en local con recarga
mise run check   # lint + tipos + tests: debe pasar antes de cada commit
mise run format  # formatea y aplica los arreglos automáticos
mise run css     # recompila el CSS (añade -- --watch para recompilar al guardar)
```

## Estructura (vertical slicing)

`app/<feature>/{router.py, service.py, templates/}`, una carpeta por funcionalidad: `auth`, `admin`, `accounts`, `transactions`, `categories`, `periods`, `pots`, `people` y `reports`.
- `router.py`: HTTP y formularios. La lógica va en `service.py`, que recibe `conn` y `user_id` y es fácil de testear.
- `app/db.py`: el esquema y las migraciones.
- `app/security.py`: contraseñas (argon2), JWT y las dependencias `CurrentUser` y `AdminUser`.

## Convenciones de código

- **Identificadores en inglés** (variables, tablas, rutas, funciones). **Textos para el usuario en español.**
- **El dinero se guarda en céntimos enteros** (`amount_cents`, `balance_cents`) y se pasa a euros solo para mostrarlo.
- **Aislamiento por usuario**: toda consulta filtra por el `user_id` del JWT, y una escritura sobre algo ajeno devuelve 404. Las tablas nuevas con `user_id` se añaden a `delete_user` (`app/admin/service.py`).
- **Migraciones** en `init_schema` (`app/db.py`): si falta una columna, `ALTER TABLE ... ADD COLUMN` con un valor por defecto seguro. Nunca se borran datos del usuario. Cada migración lleva su test.
- **Datos derivados, no guardados** cuando se pueden calcular (periodos, gastos fijos detectados). Así no se desincronizan.
- **Formularios**: funcionan sin JS (POST + redirección 303 a la misma página con sus filtros) y `app.js` los mejora guardando en segundo plano (`Accept: application/json`). Si falla el guardado en segundo plano, se envía el formulario normal: nunca se pierde un cambio.
- **Excel exportado**: el texto que empiece por `=` se guarda como texto, nunca como fórmula.
- **Accesibilidad**: cada campo tiene su `label` (aunque sea `visually-hidden`), los mensajes de estado van por `aria-live` y las ayudas usan `<details>`.
- **Sencillez (KISS/YAGNI)**: el cambio más pequeño que resuelva el problema entero. Si algo se aplaza, se dice.
- Comentarios solo para explicar el *porqué*.

## Tests

- Cada lógica nueva no trivial lleva su test, y una corrección de bug lleva un test que lo reproduce.
- **Solo datos inventados.** Nunca se copian a tests, fixtures, ejemplos o textos de ayuda los valores de `data/contable.db`: ni nombres de empresas o comercios, ni conceptos reales, sueldos, saldos o emails. Para reproducir un caso real se reconstruye su *forma* (por ejemplo, "la descripción cambia cada mes") con valores como `Empresa uno s.l.`, `SUPERMERCADO EJEMPLO` o importes redondos. Consultar la base de datos para diagnosticar está bien; copiar sus valores al repo, no.
- Lo mismo vale para las palabras clave de categorías (`app/categories/service.py`): solo marcas genéricas y conocidas, nada de comercios sacados de los movimientos de alguien.
- La plantilla de ejemplo se genera con `scripts/make_template.py` (datos falsos) y no se edita a mano.

## Git

- **Conventional Commits**: `type: resumen en imperativo, minúscula y sin punto` (`feat`, `fix`, `refactor`, `test`, `docs`, `chore`…), y usaando gitmoji p.e: feat(scope): 🎉 Init project. Ver https://gitmoji.dev/. El cuerpo explica el porqué.
- **Sin `Co-Authored-By` ni ninguna otra marca de IA** en los commits.
- Una rama por funcionalidad (`feat/...`); `main` siempre estable.
- Antes de commitear: `mise run check` en verde y nada de secretos. `.env`, `secrets/` y `data/` están en `.gitignore`.

## Decisiones de dominio

- **Categorías**: cada usuario tiene su propia lista, que empieza con las de partida; "Otros" e "Ingresos" no se pueden borrar. Cambiar la categoría de un movimiento solo afecta a ese movimiento (`category_manual = 1`). "Aplicar a los otros del mismo concepto" es un paso aparte y explícito, que además crea la regla para futuras importaciones.
- **Gasto fijo o variable**: se decide **por movimiento, nunca por categoría** (una transferencia puede ser fija y las demás no). Por defecto es variable y lo que elige el usuario siempre gana (`fixed_manual`). Si un gasto se repite una vez al mes durante 3 meses (mismo concepto con ±25 %, o mismo importe ≥ 10 €), se sugiere como fijo hasta que el usuario lo cambie.
- **Periodos de nómina** (`app/periods`): el usuario marca un ingreso como "Es mi nómina" y se recuerda solo su **concepto**, porque el banco cambia la descripción cada mes. Cada periodo va de una nómina al día antes de la siguiente. Una nómina que llega menos de 20 días después de otra (paga extra) no abre periodo. De momento hay **una sola nómina** por usuario. **Sobrante** = saldo de la cuenta justo antes de cobrar.
- **Proyección de gasto**: se hace por periodo (o por mes natural si no hay nómina marcada). Se calcula como fijos pagados + fijos pendientes (los fijos del periodo anterior que aún no han aparecido) + variables extrapoladas por día.
- **Huchas** (`app/pots`): son **por cuenta bancaria** y las crea el usuario a mano, decidiendo cuánto aparta o saca; en el banco no se mueve nada. Funcionan como sobres: un gasto de esa misma cuenta se puede pagar con una hucha (`transactions.pot_id`) y la descuenta. Se guardan como historial de apuntes (`pot_entries`); el saldo de una hucha es la suma de sus apuntes más sus gastos, y no se puede sacar más de lo que hay. **Disponible libre** = saldo de la cuenta (el "Disponible" de su último movimiento) − lo que queda en sus huchas (una hucha en negativo cuenta como 0). El sobrante del periodo actual se puede mandar a una hucha una sola vez (`leftover_of`), y el importe lo calcula el servidor, no el formulario. Borrar una hucha conserva sus gastos, pero sin hucha.
- **Gasto fijo o variable, filtro**: Movimientos y Resumen se pueden filtrar por *Gastos fijos* o *Gastos variables*. Los ingresos no entran en ninguno de los dos.
- **Personas y deudas** (`app/people`): el Resumen y la proyección cuentan **tal cual el banco** (una cena de 60 € son 60 € de gasto aunque un amigo deba 30 €); las deudas se ven aparte. Cada apunte (`debt_entries`) suma (+) cuando el usuario paga por la persona, le presta o le devuelve dinero, y resta (−) cuando la persona paga por el usuario o le paga. Saldo > 0: te debe; < 0: le debes. Un apunte puede venir de un movimiento del banco (`transaction_id`, nunca por más de lo que queda sin asignar en ese movimiento) o apuntarse a mano (lo que pagan otros no aparece en el banco). Al borrar una cuenta, las deudas se conservan sin su movimiento. El **extracto por correo** solo incluye lo compartido con esa persona, lleva `Reply-To` al correo del usuario, nunca se registra en los logs y se puede previsualizar antes de enviarlo.

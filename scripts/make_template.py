"""Builds a fake plantilla_movimientos.xlsx.

Usage: uv run python scripts/make_template.py assets/plantilla_movimientos.xlsx
"""

import sys
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Font

CARD = "Pago con tarjeta"
# Newest first, like the bank export. Amounts are fake.
ROWS = [
    ("28/09/2026", "Taxi 110                 ciudad       es", CARD, "-6.60"),
    ("28/09/2026", "Cafeteria la plaza       ciudad       es", CARD, "-11.80"),
    ("24/09/2026", "Minimarket la esquina", CARD, "-1.90"),
    ("23/09/2026", "Panaderia el horno", CARD, "-0.90"),
    ("22/09/2026", "Bazar oriente", CARD, "-7.20"),
    ("21/09/2026", "Spotify ab", CARD, "-9.99"),
    ("21/09/2026", "Amazon prime*ab12cd34", CARD, "-4.99"),
    ("21/09/2026", "Taxi nº 36", CARD, "-7.09"),
    ("21/09/2026", "Restaurante sushi tokio", CARD, "-58.80"),
    ("21/09/2026", "Comercio xyz centro", CARD, "-83.00"),
    ("18/09/2026", "Cafe bar los olivos", CARD, "-24.60"),
    ("17/09/2026", "Electro commerce sl", CARD, "-35.85"),
    ("15/09/2026", "Gimnasio fitness plus", CARD, "-18.15"),
    ("15/09/2026", "Netflix.com", CARD, "-14.99"),
    ("15/09/2026", "Heladeria el polo", CARD, "-1.70"),
    ("14/09/2026", "Bizum", "Enviado: tren", "-20.00"),
    ("14/09/2026", "Transferencia recibida", "Nomina empresa ejemplo", "1200.00"),
    ("14/09/2026", "Mercadona centro", CARD, "-2.80"),
    ("14/09/2026", "Restaurante el ejemplo", CARD, "-42.70"),
]
OPENING_BALANCE = Decimal("150.00")

workbook = Workbook()
sheet = workbook.active
sheet.title = "Movimientos"
sheet.append(["Fecha", "Concepto", "Movimiento", "Importe", "Disponible"])
for cell in sheet[1]:
    cell.font = Font(bold=True)

balance = OPENING_BALANCE + sum(Decimal(amount) for *_, amount in ROWS)
for date, concept, description, amount in ROWS:  # newest first: balance after this row
    sheet.append([date, concept, description, float(amount), float(balance)])
    balance -= Decimal(amount)
if balance != OPENING_BALANCE:
    sys.exit("Balances do not add up")

for column, width in zip("ABCDE", (15, 40, 30, 12, 15), strict=True):
    sheet.column_dimensions[column].width = width
workbook.properties.creator = "el-contable"
workbook.save(sys.argv[1])
print("first balance:", OPENING_BALANCE + sum(Decimal(a) for *_, a in ROWS))

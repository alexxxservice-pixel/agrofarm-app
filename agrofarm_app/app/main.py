import os
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeSerializer
from pydantic import BaseModel, Field

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://agrofarm:agrofarm_pass@localhost:5432/agrofarm_db",
)
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

SECRET_KEY = os.getenv("SECRET_KEY", "agrofarm_coursework_secret_key_2026")
BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
INIT_SQL_PATH = BASE_DIR / "db" / "init.sql"


def ensure_db_initialized() -> None:
    """Initialize PostgreSQL schema and seed data on first run if tables do not exist."""
    if not INIT_SQL_PATH.exists():
        return
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.users')")
            exists = cur.fetchone()[0] is not None
            if not exists:
                cur.execute(INIT_SQL_PATH.read_text(encoding="utf-8"))


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_db_initialized()
    yield


app = FastAPI(title="AgroFarm — Система управління фермою", lifespan=lifespan)
serializer = URLSafeSerializer(SECRET_KEY)


def get_conn():
    """Create a PostgreSQL connection with dict rows."""
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    """Convert Decimal and date/datetime fields to JSON-safe values."""
    out = {}
    for k, v in row.items():
        if isinstance(v, Decimal):
            out[k] = float(v)
        elif isinstance(v, (date, datetime)):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def fetch_all(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return [serialize_row(r) for r in cur.fetchall()]


def fetch_one(sql: str, params: tuple = ()) -> dict[str, Any] | None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return serialize_row(row) if row else None


def execute_write(sql: str, params: tuple = ()) -> dict[str, Any] | None:
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                row = cur.fetchone() if cur.description else None
            conn.commit()
            return serialize_row(row) if row else None
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(status_code=400, detail="Запис з таким унікальним значенням вже існує") from exc
    except psycopg.errors.CheckViolation as exc:
        raise HTTPException(status_code=400, detail="Значення не відповідає обмеженням цілісності (CHECK)") from exc
    except psycopg.errors.ForeignKeyViolation as exc:
        raise HTTPException(status_code=400, detail="Порушення посилальної цілісності (FOREIGN KEY)") from exc


def get_current_user(request: Request) -> dict[str, Any] | None:
    token = request.cookies.get("agrofarm_session")
    if not token:
        return None
    try:
        data = serializer.loads(token)
        return fetch_one(
            "SELECT user_id, username, full_name, role, created_at FROM users WHERE user_id = %s",
            (data["user_id"],),
        )
    except (BadSignature, KeyError):
        return None


def require_user(user: dict[str, Any] | None = Depends(get_current_user)) -> dict[str, Any]:
    if not user:
        raise HTTPException(status_code=401, detail="Необхідно увійти в систему")
    return user


# --- AUTHENTICATION ---

class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=60)
    password: str = Field(min_length=4, max_length=100)
    full_name: str = Field(min_length=2, max_length=120)
    role: str = "worker"


class LoginRequest(BaseModel):
    username: str
    password: str


@app.post("/api/auth/register")
def register(payload: RegisterRequest, response: Response):
    role = payload.role if payload.role in ("admin", "agronomist", "veterinarian", "worker") else "worker"
    user = execute_write(
        """
        INSERT INTO users (username, password_hash, full_name, role)
        VALUES (%s, crypt(%s, gen_salt('bf')), %s, %s)
        RETURNING user_id, username, full_name, role, created_at
        """,
        (payload.username.strip(), payload.password, payload.full_name.strip(), role),
    )
    token = serializer.dumps({"user_id": user["user_id"]})
    response.set_cookie("agrofarm_session", token, httponly=True, max_age=86400 * 7)
    return {"user": user}


@app.post("/api/auth/login")
def login(payload: LoginRequest, response: Response):
    user = fetch_one(
        """
        SELECT user_id, username, full_name, role, created_at
        FROM users
        WHERE username = %s AND password_hash = crypt(%s, password_hash)
        """,
        (payload.username.strip(), payload.password),
    )
    if not user:
        raise HTTPException(status_code=401, detail="Невірний логін або пароль")
    token = serializer.dumps({"user_id": user["user_id"]})
    response.set_cookie("agrofarm_session", token, httponly=True, max_age=86400 * 7)
    return {"user": user}


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie("agrofarm_session")
    return {"status": "ok"}


@app.get("/api/auth/me")
def me(user: dict[str, Any] | None = Depends(get_current_user)):
    return {"authenticated": bool(user), "user": user}


# --- DASHBOARD ---

@app.get("/api/dashboard")
def dashboard():
    stats = fetch_one(
        """
        SELECT
            (SELECT COALESCE(SUM(area_ha), 0) FROM fields) AS total_area_ha,
            (SELECT COUNT(*) FROM fields) AS fields_count,
            (SELECT COUNT(*) FROM plantings WHERE status = 'growing') AS active_plantings,
            (SELECT COALESCE(SUM(harvested_tons), 0) FROM plantings WHERE status = 'harvested') AS total_harvest_tons,
            (SELECT COUNT(*) FROM animals) AS animals_count,
            (SELECT COUNT(*) FROM animals WHERE health_status <> 'healthy') AS attention_animals,
            (SELECT COUNT(*) FROM v_low_stock_inventory) AS low_stock_count,
            (SELECT COUNT(*) FROM workers WHERE status = 'active') AS active_workers,
            (SELECT COALESCE(SUM(CASE WHEN tx_type = 'income' THEN amount ELSE -amount END), 0) FROM transactions) AS net_profit
        """
    )
    return stats or {}


# --- WORKERS & CROPS & FIELDS ---

class WorkerCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    position: str = Field(min_length=2, max_length=80)
    phone: str | None = None
    hire_date: date | None = None
    salary: float = Field(gt=0)
    status: str = "active"


@app.get("/api/workers")
def list_workers():
    return fetch_all("SELECT * FROM workers ORDER BY worker_id ASC")


@app.post("/api/workers")
def create_worker(payload: WorkerCreate, _: dict = Depends(require_user)):
    return execute_write(
        """
        INSERT INTO workers (full_name, position, phone, hire_date, salary, status)
        VALUES (%s, %s, %s, COALESCE(%s, CURRENT_DATE), %s, %s)
        RETURNING *
        """,
        (payload.full_name.strip(), payload.position.strip(), payload.phone, payload.hire_date, payload.salary, payload.status),
    )


@app.delete("/api/workers/{worker_id}")
def delete_worker(worker_id: int, _: dict = Depends(require_user)):
    execute_write("DELETE FROM workers WHERE worker_id = %s", (worker_id,))
    return {"status": "deleted"}


@app.get("/api/crops")
def list_crops():
    return fetch_all("SELECT * FROM crops ORDER BY crop_id ASC")


class CropCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    variety: str | None = None
    growing_days: int = Field(gt=0)
    expected_yield_t_per_ha: float = Field(gt=0)


@app.post("/api/crops")
def create_crop(payload: CropCreate, _: dict = Depends(require_user)):
    return execute_write(
        """
        INSERT INTO crops (name, variety, growing_days, expected_yield_t_per_ha)
        VALUES (%s, %s, %s, %s)
        RETURNING *
        """,
        (payload.name.strip(), payload.variety, payload.growing_days, payload.expected_yield_t_per_ha),
    )


class FieldCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    area_ha: float = Field(gt=0)
    soil_type: str = Field(min_length=2, max_length=60)
    status: str = "cultivated"
    responsible_worker_id: int | None = None


@app.get("/api/fields")
def list_fields():
    return fetch_all(
        """
        SELECT f.*, w.full_name AS responsible_worker_name
        FROM fields f
        LEFT JOIN workers w ON w.worker_id = f.responsible_worker_id
        ORDER BY f.field_id ASC
        """
    )


@app.post("/api/fields")
def create_field(payload: FieldCreate, _: dict = Depends(require_user)):
    return execute_write(
        """
        INSERT INTO fields (name, area_ha, soil_type, status, responsible_worker_id)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING *
        """,
        (payload.name.strip(), payload.area_ha, payload.soil_type.strip(), payload.status, payload.responsible_worker_id),
    )


@app.delete("/api/fields/{field_id}")
def delete_field(field_id: int, _: dict = Depends(require_user)):
    execute_write("DELETE FROM fields WHERE field_id = %s", (field_id,))
    return {"status": "deleted"}


# --- PLANTINGS ---

class PlantingCreate(BaseModel):
    field_id: int
    crop_id: int
    worker_id: int | None = None
    sowing_date: date
    expected_harvest_date: date
    harvested_tons: float = Field(ge=0, default=0)
    status: str = "growing"


class PlantingUpdate(BaseModel):
    status: str
    harvested_tons: float = Field(ge=0, default=0)
    actual_harvest_date: date | None = None


@app.get("/api/plantings")
def list_plantings(search: str = "", status: str = "", sort: str = "date_desc"):
    clauses = []
    params: list[Any] = []
    if search.strip():
        clauses.append("(LOWER(f.name) LIKE %s OR LOWER(c.name) LIKE %s)")
        q = f"%{search.strip().lower()}%"
        params.extend([q, q])
    if status.strip():
        clauses.append("p.status = %s")
        params.append(status.strip())
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    order_sql = {
        "date_desc": "p.sowing_date DESC, p.planting_id DESC",
        "tons_desc": "p.harvested_tons DESC, p.planting_id DESC",
        "area_desc": "f.area_ha DESC",
    }.get(sort, "p.sowing_date DESC")

    return fetch_all(
        f"""
        SELECT p.*, f.name AS field_name, f.area_ha, c.name AS crop_name, w.full_name AS worker_name
        FROM plantings p
        JOIN fields f ON f.field_id = p.field_id
        JOIN crops c ON c.crop_id = p.crop_id
        LEFT JOIN workers w ON w.worker_id = p.worker_id
        {where_sql}
        ORDER BY {order_sql}
        """,
        tuple(params),
    )


@app.post("/api/plantings")
def create_planting(payload: PlantingCreate, _: dict = Depends(require_user)):
    return execute_write(
        """
        INSERT INTO plantings (field_id, crop_id, worker_id, sowing_date, expected_harvest_date, harvested_tons, status)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (payload.field_id, payload.crop_id, payload.worker_id, payload.sowing_date, payload.expected_harvest_date, payload.harvested_tons, payload.status),
    )


@app.put("/api/plantings/{planting_id}")
def update_planting(planting_id: int, payload: PlantingUpdate, _: dict = Depends(require_user)):
    row = execute_write(
        """
        UPDATE plantings
        SET status = %s,
            harvested_tons = %s,
            actual_harvest_date = COALESCE(%s, CASE WHEN %s = 'harvested' THEN CURRENT_DATE ELSE actual_harvest_date END)
        WHERE planting_id = %s
        RETURNING *
        """,
        (payload.status, payload.harvested_tons, payload.actual_harvest_date, payload.status, planting_id),
    )
    if not row:
        raise HTTPException(status_code=404, detail="Посів не знайдено")
    return row


@app.delete("/api/plantings/{planting_id}")
def delete_planting(planting_id: int, _: dict = Depends(require_user)):
    execute_write("DELETE FROM plantings WHERE planting_id = %s", (planting_id,))
    return {"status": "deleted"}


# --- ANIMALS & VET RECORDS ---

class AnimalCreate(BaseModel):
    tag_number: str = Field(min_length=2, max_length=30)
    species: str = Field(min_length=2, max_length=50)
    breed: str | None = None
    birth_date: date | None = None
    weight_kg: float = Field(gt=0)
    health_status: str = "healthy"
    caretaker_id: int | None = None


class AnimalUpdate(BaseModel):
    weight_kg: float = Field(gt=0)
    health_status: str


@app.get("/api/animals")
def list_animals(search: str = "", health: str = ""):
    clauses = []
    params: list[Any] = []
    if search.strip():
        clauses.append("(LOWER(a.tag_number) LIKE %s OR LOWER(a.species) LIKE %s OR LOWER(COALESCE(a.breed, '')) LIKE %s)")
        q = f"%{search.strip().lower()}%"
        params.extend([q, q, q])
    if health.strip():
        clauses.append("a.health_status = %s")
        params.append(health.strip())
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return fetch_all(
        f"""
        SELECT a.*, w.full_name AS caretaker_name
        FROM animals a
        LEFT JOIN workers w ON w.worker_id = a.caretaker_id
        {where_sql}
        ORDER BY a.animal_id DESC
        """,
        tuple(params),
    )


@app.post("/api/animals")
def create_animal(payload: AnimalCreate, _: dict = Depends(require_user)):
    return execute_write(
        """
        INSERT INTO animals (tag_number, species, breed, birth_date, weight_kg, health_status, caretaker_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (payload.tag_number.strip(), payload.species.strip(), payload.breed, payload.birth_date, payload.weight_kg, payload.health_status, payload.caretaker_id),
    )


@app.put("/api/animals/{animal_id}")
def update_animal(animal_id: int, payload: AnimalUpdate, _: dict = Depends(require_user)):
    row = execute_write(
        "UPDATE animals SET weight_kg = %s, health_status = %s WHERE animal_id = %s RETURNING *",
        (payload.weight_kg, payload.health_status, animal_id),
    )
    if not row:
        raise HTTPException(status_code=404, detail="Тварину не знайдено")
    return row


@app.delete("/api/animals/{animal_id}")
def delete_animal(animal_id: int, _: dict = Depends(require_user)):
    execute_write("DELETE FROM animals WHERE animal_id = %s", (animal_id,))
    return {"status": "deleted"}


class VetRecordCreate(BaseModel):
    animal_id: int
    vet_name: str = Field(min_length=2, max_length=120)
    procedure_type: str
    record_date: date | None = None
    next_due_date: date | None = None
    notes: str | None = None


@app.get("/api/vet-records")
def list_vet_records():
    return fetch_all(
        """
        SELECT v.*, a.tag_number, a.species
        FROM vet_records v
        JOIN animals a ON a.animal_id = v.animal_id
        ORDER BY v.record_date DESC, v.record_id DESC
        """
    )


@app.post("/api/vet-records")
def create_vet_record(payload: VetRecordCreate, _: dict = Depends(require_user)):
    return execute_write(
        """
        INSERT INTO vet_records (animal_id, vet_name, procedure_type, record_date, next_due_date, notes)
        VALUES (%s, %s, %s, COALESCE(%s, CURRENT_DATE), %s, %s)
        RETURNING *
        """,
        (payload.animal_id, payload.vet_name.strip(), payload.procedure_type, payload.record_date, payload.next_due_date, payload.notes),
    )


# --- INVENTORY & MACHINERY ---

class InventoryCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    category: str
    quantity: float = Field(ge=0)
    unit: str = Field(min_length=1, max_length=20)
    min_threshold: float = Field(ge=0, default=0)


class InventoryUpdate(BaseModel):
    quantity: float = Field(ge=0)


@app.get("/api/inventory")
def list_inventory(category: str = ""):
    if category.strip():
        return fetch_all("SELECT * FROM inventory WHERE category = %s ORDER BY item_id ASC", (category.strip(),))
    return fetch_all("SELECT * FROM inventory ORDER BY item_id ASC")


@app.post("/api/inventory")
def create_inventory(payload: InventoryCreate, _: dict = Depends(require_user)):
    return execute_write(
        """
        INSERT INTO inventory (name, category, quantity, unit, min_threshold)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING *
        """,
        (payload.name.strip(), payload.category, payload.quantity, payload.unit.strip(), payload.min_threshold),
    )


@app.put("/api/inventory/{item_id}")
def update_inventory(item_id: int, payload: InventoryUpdate, _: dict = Depends(require_user)):
    row = execute_write(
        "UPDATE inventory SET quantity = %s, updated_at = NOW() WHERE item_id = %s RETURNING *",
        (payload.quantity, item_id),
    )
    if not row:
        raise HTTPException(status_code=404, detail="Позицію не знайдено")
    return row


@app.delete("/api/inventory/{item_id}")
def delete_inventory(item_id: int, _: dict = Depends(require_user)):
    execute_write("DELETE FROM inventory WHERE item_id = %s", (item_id,))
    return {"status": "deleted"}


@app.get("/api/machinery")
def list_machinery():
    return fetch_all(
        """
        SELECT m.*, w.full_name AS assigned_worker_name
        FROM machinery m
        LEFT JOIN workers w ON w.worker_id = m.assigned_worker_id
        ORDER BY m.machine_id ASC
        """
    )


class MachineryCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    model: str | None = None
    plate_number: str | None = None
    status: str = "operational"
    assigned_worker_id: int | None = None


@app.post("/api/machinery")
def create_machinery(payload: MachineryCreate, _: dict = Depends(require_user)):
    return execute_write(
        """
        INSERT INTO machinery (name, model, plate_number, status, assigned_worker_id)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING *
        """,
        (payload.name.strip(), payload.model, payload.plate_number, payload.status, payload.assigned_worker_id),
    )


# --- TRANSACTIONS ---

class TransactionCreate(BaseModel):
    tx_type: str
    category: str = Field(min_length=2, max_length=60)
    amount: float = Field(gt=0)
    tx_date: date | None = None
    description: str | None = None


@app.get("/api/transactions")
def list_transactions(tx_type: str = ""):
    if tx_type.strip():
        return fetch_all(
            "SELECT * FROM transactions WHERE tx_type = %s ORDER BY tx_date DESC, tx_id DESC",
            (tx_type.strip(),),
        )
    return fetch_all("SELECT * FROM transactions ORDER BY tx_date DESC, tx_id DESC")


@app.post("/api/transactions")
def create_transaction(payload: TransactionCreate, user: dict = Depends(require_user)):
    return execute_write(
        """
        INSERT INTO transactions (tx_type, category, amount, tx_date, description, created_by_user_id)
        VALUES (%s, %s, %s, COALESCE(%s, CURRENT_DATE), %s, %s)
        RETURNING *
        """,
        (payload.tx_type, payload.category.strip(), payload.amount, payload.tx_date, payload.description, user["user_id"]),
    )


@app.delete("/api/transactions/{tx_id}")
def delete_transaction(tx_id: int, _: dict = Depends(require_user)):
    execute_write("DELETE FROM transactions WHERE tx_id = %s", (tx_id,))
    return {"status": "deleted"}


# --- SQL REPORTS (Розділ 4.3.2) ---

REPORTS = {
    "yield": {
        "title": "Врожайність полів та ефективність культур",
        "sql": """
            SELECT f.name AS Поле, f.area_ha AS "Площа (га)", c.name AS Культура,
                   p.harvested_tons AS "Зібрано (т)",
                   ROUND(p.harvested_tons / NULLIF(f.area_ha, 0), 2) AS "Факт (т/га)",
                   c.expected_yield_t_per_ha AS "План (т/га)"
            FROM plantings p
            JOIN fields f ON f.field_id = p.field_id
            JOIN crops c ON c.crop_id = p.crop_id
            ORDER BY p.sowing_date DESC
        """,
    },
    "low_stock": {
        "title": "Критичні залишки на складі (VIEW v_low_stock_inventory)",
        "sql": """
            SELECT name AS Позиція, category AS Категорія, quantity AS Залишок,
                   min_threshold AS Мінімум, unit AS Одиниця, deficit AS Дефіцит
            FROM v_low_stock_inventory
            ORDER BY deficit DESC
        """,
    },
    "finance": {
        "title": "Фінансове зведення за категоріями (VIEW v_farm_finance_summary)",
        "sql": """
            SELECT tx_type AS Тип, category AS Категорія,
                   operations_count AS Операцій, total_amount AS "Сума (грн)"
            FROM v_farm_finance_summary
            ORDER BY tx_type, total_amount DESC
        """,
    },
    "workload": {
        "title": "Навантаження на активних працівників",
        "sql": """
            WITH stats AS (
                SELECT w.full_name AS Працівник, w.position AS Посада,
                       (SELECT COUNT(*) FROM fields f WHERE f.responsible_worker_id = w.worker_id) AS Полів,
                       (SELECT COUNT(*) FROM animals a WHERE a.caretaker_id = w.worker_id) AS Тварин,
                       (SELECT COUNT(*) FROM machinery m WHERE m.assigned_worker_id = w.worker_id) AS Техніки
                FROM workers w
                WHERE w.status = 'active'
            )
            SELECT * FROM stats
            ORDER BY (Полів + Тварин + Техніки) DESC
        """,
    },
}


@app.get("/api/reports/{report_id}")
def run_report(report_id: str):
    rep = REPORTS.get(report_id)
    if not rep:
        raise HTTPException(status_code=404, detail="Звіт не знайдено")
    rows = fetch_all(rep["sql"])
    return {"title": rep["title"], "sql": rep["sql"].strip(), "rows": rows}


# --- EXPORT / IMPORT ---

@app.get("/api/export")
def export_data():
    return JSONResponse(
        content={
            "exported_at": datetime.now().isoformat(),
            "fields": fetch_all("SELECT * FROM fields ORDER BY field_id"),
            "crops": fetch_all("SELECT * FROM crops ORDER BY crop_id"),
            "plantings": fetch_all("SELECT * FROM plantings ORDER BY planting_id"),
            "animals": fetch_all("SELECT * FROM animals ORDER BY animal_id"),
            "inventory": fetch_all("SELECT * FROM inventory ORDER BY item_id"),
            "transactions": fetch_all("SELECT * FROM transactions ORDER BY tx_id"),
        }
    )


class ImportPayload(BaseModel):
    inventory: list[InventoryCreate] = []


@app.post("/api/import")
def import_data(payload: ImportPayload, _: dict = Depends(require_user)):
    inserted = 0
    for item in payload.inventory:
        execute_write(
            """
            INSERT INTO inventory (name, category, quantity, unit, min_threshold)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (name) DO UPDATE SET quantity = EXCLUDED.quantity, updated_at = NOW()
            """,
            (item.name.strip(), item.category, item.quantity, item.unit.strip(), item.min_threshold),
        )
        inserted += 1
    return {"status": "ok", "imported_inventory": inserted}


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/login")
def login_page():
    return FileResponse(str(STATIC_DIR / "login.html"), headers={"Cache-Control": "no-cache"})


@app.get("/register")
def register_page():
    return FileResponse(str(STATIC_DIR / "register.html"), headers={"Cache-Control": "no-cache"})

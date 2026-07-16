import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import uuid
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from functools import wraps
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory, session


APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", APP_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "dividebem.json"
USERS_PATH = DATA_DIR / "users.json"
USER_DATA_DIR = DATA_DIR / "users"
SECRET_PATH = DATA_DIR / "secret_key.txt"
USER_DATA_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__, static_folder=None)
if os.environ.get("SECRET_KEY") or os.environ.get("FLASK_SECRET_KEY"):
    app.secret_key = os.environ.get("SECRET_KEY") or os.environ.get("FLASK_SECRET_KEY")
else:
    if not SECRET_PATH.exists():
        SECRET_PATH.write_text(secrets.token_hex(32), encoding="utf-8")
    app.secret_key = SECRET_PATH.read_text(encoding="utf-8").strip()


DEFAULT_TEMPLATES = [
    "Aluguel", "Condomínio", "Luz", "Água", "Internet", "Gás", "Mercado",
    "Feira", "Farmácia", "Limpeza", "Faxina", "Manutenção", "Transporte",
    "Combustível", "Estacionamento", "Assinaturas", "Streaming", "Telefone",
    "Seguro", "Imposto", "IPTU", "Material de escritório", "Café",
    "Funcionário", "Prestador de serviço", "Escola", "Pet", "Lazer",
    "Viagem", "Restaurante", "Presentes",
]
DEFAULT_CATEGORIES = [
    "Moradia", "Contas fixas", "Mercado", "Trabalho", "Saúde", "Transporte",
    "Assinaturas", "Manutenção", "Lazer", "Outros",
]
LEGACY_LAB_MEMBER_NAMES = {"Lucas", "Débora", "André", "Daniel", "Helen"}
LEGACY_LAB_TEMPLATES = {
    "Urgtec", "Dental", "Embalagem", "Laundry", "Scanner", "Terreno",
    "Admin", "Comissão", "Correio", "Forno", "Lalomere",
}


PLANS = {
    "free": {
        "name": "Gratis",
        "price_monthly": 0,
        "price_yearly": 0,
        "max_groups": 1,
        "max_members": 5,
        "max_expenses_month": 20,
        "receipts": False,
        "exports": True,
        "whatsapp": True,
        "features": [
            "1 grupo ativo",
            "5 participantes",
            "20 despesas por mes",
            "Resumo para WhatsApp",
            "Exportacao CSV",
        ],
    },
    "premium": {
        "name": "Premium",
        "price_monthly": 9.90,
        "price_yearly": 79.90,
        "product_monthly": "dividebem_premium_monthly",
        "product_yearly": "dividebem_premium_yearly",
        "max_groups": None,
        "max_members": None,
        "max_expenses_month": None,
        "receipts": True,
        "exports": True,
        "whatsapp": True,
        "features": [
            "Grupos ilimitados",
            "Participantes ilimitados",
            "Despesas ilimitadas",
            "Fotos de comprovantes",
            "Debitos e creditos por pessoa",
            "Relatorio detalhado",
            "Historico por mes",
            "Modelos prontos",
        ],
    },
}


def now_iso():
    return datetime.now().replace(microsecond=0).isoformat()


def new_id():
    return uuid.uuid4().hex


def money(value):
    text = str(value or "0").strip()
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        number = Decimal(text)
    except Exception:
        number = Decimal("0")
    return number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def as_float(value):
    return float(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def norm(text):
    return re.sub(r"\s+", " ", str(text or "").strip())


def normalize_email(email):
    return norm(email).casefold()


def load_users():
    if not USERS_PATH.exists():
        save_users({"users": []})
    with USERS_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_users(data):
    tmp = USERS_PATH.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    tmp.replace(USERS_PATH)


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt.encode("utf-8"), 220000)
    return salt, digest.hex()


def verify_password(password, salt, password_hash):
    _, digest = hash_password(password, salt)
    return hmac.compare_digest(digest, password_hash)


def public_user(user):
    return {"id": user["id"], "name": user.get("name", ""), "email": user.get("email", "")}


def current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    users = load_users()["users"]
    return next((user for user in users if user["id"] == user_id), None)


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user():
            return jsonify({"error": "Faça login para continuar.", "auth_required": True}), 401
        return fn(*args, **kwargs)
    return wrapper


def user_db_path(user_id):
    return USER_DATA_DIR / f"{re.sub(r'[^a-zA-Z0-9_-]', '', user_id)}.json"


def seed_db():
    group_id = new_id()
    members = []
    return {
        "app": {
            "name": "DivideBem",
            "tagline": "Contas claras em casa e no trabalho",
            "seed_version": 5,
        },
        "profile": {
            "name": "",
            "phone": "",
            "photo": "",
            "created_at": now_iso(),
        },
        "subscription": {
            "plan": "free",
            "status": "active",
            "billing_provider": "google_play",
            "updated_at": now_iso(),
        },
        "groups": [{
            "id": group_id,
            "name": "Minha casa",
            "kind": "home",
            "member_ids": [],
            "created_at": now_iso(),
        }],
        "members": members,
        "expenses": [],
        "templates": DEFAULT_TEMPLATES,
        "categories": DEFAULT_CATEGORIES,
    }


def migrate(data):
    changed = False
    if "app" not in data:
        data["app"] = {"name": "DivideBem", "tagline": "Contas claras em casa e no trabalho", "seed_version": 5}
        changed = True
    data["app"]["name"] = "DivideBem"
    data["app"]["tagline"] = "Contas claras em casa e no trabalho"
    data.setdefault("profile", {"name": "", "phone": "", "photo": "", "created_at": now_iso()})
    data.setdefault("subscription", {"plan": "free", "status": "active", "billing_provider": "google_play", "updated_at": now_iso()})
    if data["subscription"].get("plan") not in PLANS:
        data["subscription"]["plan"] = "free"
        changed = True
    data["subscription"].setdefault("status", "active")
    data["subscription"].setdefault("billing_provider", "google_play")
    data["subscription"].setdefault("updated_at", now_iso())
    data.setdefault("members", [])
    data.setdefault("expenses", [])
    data.setdefault("templates", [])
    data.setdefault("categories", [])
    if "groups" not in data:
        group_id = new_id()
        data["groups"] = [{
            "id": group_id,
            "name": "Minha casa",
            "kind": "home",
            "member_ids": [m["id"] for m in data["members"]],
            "created_at": now_iso(),
        }]
        changed = True
    if data["app"].get("seed_version", 1) < 5:
        has_only_legacy_members = data.get("members") and {m.get("name") for m in data["members"]}.issubset(LEGACY_LAB_MEMBER_NAMES)
        has_no_real_expenses = not data.get("expenses")
        if has_only_legacy_members and has_no_real_expenses:
            data["members"] = []
            for group in data["groups"]:
                group["member_ids"] = []
                if group.get("name") == "Casa / Trabalho":
                    group["name"] = "Minha casa"
                    group["kind"] = "home"
            changed = True
        data["templates"] = [t for t in data.get("templates", []) if t not in LEGACY_LAB_TEMPLATES]
        data["app"]["seed_version"] = 5
        changed = True
    for item in DEFAULT_TEMPLATES:
        if item.casefold() not in {t.casefold() for t in data["templates"]}:
            data["templates"].append(item)
            changed = True
    for item in DEFAULT_CATEGORIES:
        if item.casefold() not in {c.casefold() for c in data["categories"]}:
            data["categories"].append(item)
            changed = True
    for expense in data["expenses"]:
        if "group_id" not in expense:
            expense["group_id"] = data["groups"][0]["id"]
            changed = True
        expense.setdefault("category", "Outros")
        expense.setdefault("paid_by", "")
        expense.setdefault("status", "open")
        expense.setdefault("split_mode", "equal")
        expense.setdefault("weights", {})
        expense.setdefault("manual_shares", {})
        expense.setdefault("receipt", "")
        expense.setdefault("recurring", False)
    return changed


def load_db():
    user = current_user()
    path = user_db_path(user["id"]) if user else DB_PATH
    if not path.exists():
        data = seed_db()
        if user:
            data["profile"]["name"] = user.get("name", "")
        save_db(data)
        return data
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if migrate(data):
        save_db(data)
    return data


def save_db(data):
    user = current_user()
    path = user_db_path(user["id"]) if user else DB_PATH
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    tmp.replace(path)


def by_id(items):
    return {item["id"]: item for item in items}


def remember(data, key, value):
    value = norm(value)
    if not value:
        return
    existing = {item.casefold() for item in data.setdefault(key, [])}
    if value.casefold() not in existing:
        data[key].append(value)


def expense_view(expense, members):
    participant_ids = [pid for pid in expense.get("participants", []) if pid in members]
    total = money(expense.get("amount"))
    shares = {}
    mode = expense.get("split_mode", "equal")
    if participant_ids and mode == "manual":
        assigned = Decimal("0")
        for pid in participant_ids:
            value = money(expense.get("manual_shares", {}).get(pid, 0))
            shares[pid] = as_float(value)
            assigned += value
        diff = total - assigned
        if diff and participant_ids:
            shares[participant_ids[0]] = as_float(money(shares.get(participant_ids[0], 0)) + diff)
    elif participant_ids and mode == "percent":
        weights = expense.get("weights", {})
        weight_sum = sum(Decimal(str(weights.get(pid, 0) or 0)) for pid in participant_ids)
        if weight_sum <= 0:
            weight_sum = Decimal(len(participant_ids))
            weights = {pid: 1 for pid in participant_ids}
        assigned = Decimal("0")
        for index, pid in enumerate(participant_ids):
            if index == len(participant_ids) - 1:
                value = total - assigned
            else:
                value = (total * Decimal(str(weights.get(pid, 0))) / weight_sum).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                assigned += value
            shares[pid] = as_float(value)
    elif participant_ids:
        cents_total = int((total * 100).to_integral_value())
        base = cents_total // len(participant_ids)
        remainder = cents_total - base * len(participant_ids)
        for index, pid in enumerate(participant_ids):
            shares[pid] = (base + (1 if index < remainder else 0)) / 100
    return {
        **expense,
        "amount": as_float(total),
        "participant_count": len(participant_ids),
        "shares": shares,
    }


def filtered(expenses, args):
    month = args.get("month")
    query = norm(args.get("q")).casefold()
    group_id = args.get("group")
    member_id = args.get("member")
    status = args.get("status")
    category = args.get("category")
    day = args.get("date")
    out = []
    for expense in expenses:
        if month and not str(expense.get("date", "")).startswith(month):
            continue
        if group_id and expense.get("group_id") != group_id:
            continue
        if member_id and member_id not in expense.get("participants", []):
            continue
        if status and expense.get("status") != status:
            continue
        if category and expense.get("category") != category:
            continue
        if day and expense.get("date") != day:
            continue
        haystack = f"{expense.get('name', '')} {expense.get('notes', '')} {expense.get('category', '')}".casefold()
        if query and query not in haystack:
            continue
        out.append(expense)
    return out


def plan_key(data):
    plan = data.get("subscription", {}).get("plan", "free")
    return plan if plan in PLANS else "free"


def is_premium(data):
    return plan_key(data) == "premium"


def current_month():
    return date.today().isoformat()[:7]


def monthly_expense_count(data, month=None):
    month = month or current_month()
    return sum(1 for expense in data.get("expenses", []) if str(expense.get("date", "")).startswith(month))


def plan_status(data):
    key = plan_key(data)
    plan = PLANS[key]
    usage = {
        "groups": len(data.get("groups", [])),
        "members": len([m for m in data.get("members", []) if m.get("active", True)]),
        "expenses_month": monthly_expense_count(data),
    }
    return {
        "current": key,
        "subscription": data.get("subscription", {}),
        "plans": PLANS,
        "usage": usage,
        "limits": {
            "groups": plan.get("max_groups"),
            "members": plan.get("max_members"),
            "expenses_month": plan.get("max_expenses_month"),
            "receipts": plan.get("receipts"),
        },
        "premium_ready": False,
        "premium_message": "Assinatura Premium sera ativada pela cobranca do Google Play.",
    }


def limit_error(message):
    return jsonify({"error": message, "upgrade_required": True, "plans": PLANS}), 402


def dashboard(data, args=None):
    args = args or {}
    members = by_id(data["members"])
    expenses = [expense_view(e, members) for e in filtered(data["expenses"], args)]
    expenses.sort(key=lambda e: (e.get("date", ""), e.get("created_at", "")), reverse=True)
    totals = {m["id"]: 0 for m in data["members"]}
    paid_by = {m["id"]: 0 for m in data["members"]}
    for expense in expenses:
        if expense.get("paid_by") in paid_by:
            paid_by[expense["paid_by"]] = round(paid_by[expense["paid_by"]] + expense["amount"], 2)
        for pid, value in expense["shares"].items():
            totals[pid] = round(totals.get(pid, 0) + value, 2)
    balances = {pid: round(paid_by.get(pid, 0) - totals.get(pid, 0), 2) for pid in totals}
    return {
        "app": data["app"],
        "profile": data["profile"],
        "groups": data["groups"],
        "members": data["members"],
        "expenses": expenses,
        "plan": plan_status(data),
        "templates": sorted(data["templates"], key=str.casefold),
        "categories": sorted(data["categories"], key=str.casefold),
        "totals": totals,
        "paid_by": paid_by,
        "balances": balances,
        "grand_total": round(sum(e["amount"] for e in expenses), 2),
    }


@app.get("/")
def index():
    return send_from_directory(APP_DIR, "index.html")


@app.get("/privacy")
def privacy():
    return send_from_directory(APP_DIR, "privacy.html")


@app.get("/<path:path>")
def static_files(path):
    return send_from_directory(APP_DIR, path)


@app.get("/api/auth/status")
def auth_status():
    user = current_user()
    return jsonify({"authenticated": bool(user), "user": public_user(user) if user else None})


@app.post("/api/auth/register")
def auth_register():
    payload = request.get_json(force=True)
    name = norm(payload.get("name"))
    email = normalize_email(payload.get("email"))
    password = str(payload.get("password") or "")
    if not name or not email or len(password) < 6:
        return jsonify({"error": "Informe nome, e-mail e uma senha com pelo menos 6 caracteres."}), 400
    users_db = load_users()
    if any(user["email"] == email for user in users_db["users"]):
        return jsonify({"error": "Este e-mail já está cadastrado."}), 409
    salt, password_hash = hash_password(password)
    user = {
        "id": new_id(),
        "name": name,
        "email": email,
        "password_salt": salt,
        "password_hash": password_hash,
        "created_at": now_iso(),
    }
    users_db["users"].append(user)
    save_users(users_db)
    session["user_id"] = user["id"]
    data = seed_db()
    data["profile"]["name"] = name
    save_db(data)
    return jsonify({"authenticated": True, "user": public_user(user), "dashboard": dashboard(data)})


@app.post("/api/auth/login")
def auth_login():
    payload = request.get_json(force=True)
    email = normalize_email(payload.get("email"))
    password = str(payload.get("password") or "")
    user = next((item for item in load_users()["users"] if item["email"] == email), None)
    if not user or not verify_password(password, user.get("password_salt", ""), user.get("password_hash", "")):
        return jsonify({"error": "E-mail ou senha inválidos."}), 401
    session["user_id"] = user["id"]
    return jsonify({"authenticated": True, "user": public_user(user), "dashboard": dashboard(load_db())})


@app.post("/api/auth/logout")
def auth_logout():
    session.clear()
    return jsonify({"authenticated": False})


@app.delete("/api/auth/account")
@login_required
def delete_account():
    user = current_user()
    users_db = load_users()
    users_db["users"] = [item for item in users_db["users"] if item["id"] != user["id"]]
    save_users(users_db)
    path = user_db_path(user["id"])
    if path.exists():
        path.unlink()
    session.clear()
    return jsonify({"authenticated": False, "deleted": True})


@app.get("/api/dashboard")
@login_required
def api_dashboard():
    return jsonify(dashboard(load_db(), request.args))


@app.get("/api/plans")
def api_plans():
    return jsonify({"plans": PLANS})


@app.patch("/api/profile")
@login_required
def update_profile():
    data = load_db()
    payload = request.get_json(force=True)
    for key in ["name", "phone", "photo"]:
        if key in payload:
            data["profile"][key] = payload[key]
    save_db(data)
    return jsonify(dashboard(data, request.args))


@app.post("/api/groups")
@login_required
def create_group():
    data = load_db()
    payload = request.get_json(force=True)
    free_limit = PLANS["free"]["max_groups"]
    if not is_premium(data) and free_limit is not None and len(data["groups"]) >= free_limit:
        return limit_error("O plano gratis permite 1 grupo. Ative o Premium para criar grupos ilimitados.")
    group = {
        "id": new_id(),
        "name": norm(payload.get("name")) or "Novo grupo",
        "kind": payload.get("kind") or "home",
        "member_ids": payload.get("member_ids") or [],
        "created_at": now_iso(),
    }
    data["groups"].append(group)
    save_db(data)
    return jsonify(dashboard(data))


@app.post("/api/members")
@login_required
def create_member():
    data = load_db()
    payload = request.get_json(force=True)
    name = norm(payload.get("name"))
    if not name:
        return jsonify({"error": "Nome do participante é obrigatório."}), 400
    free_limit = PLANS["free"]["max_members"]
    active_members = len([m for m in data["members"] if m.get("active", True)])
    if not is_premium(data) and free_limit is not None and active_members >= free_limit:
        return limit_error("O plano gratis permite 5 participantes. Ative o Premium para participantes ilimitados.")
    member = {
        "id": new_id(),
        "name": name,
        "phone": norm(payload.get("phone")),
        "photo": payload.get("photo", ""),
        "active": True,
        "created_at": now_iso(),
    }
    data["members"].append(member)
    group_id = payload.get("group_id")
    if group_id:
        for group in data["groups"]:
            if group["id"] == group_id and member["id"] not in group["member_ids"]:
                group["member_ids"].append(member["id"])
    save_db(data)
    return jsonify(dashboard(data))


@app.patch("/api/members/<member_id>")
@login_required
def update_member(member_id):
    data = load_db()
    member = next((m for m in data["members"] if m["id"] == member_id), None)
    if not member:
        return jsonify({"error": "Participante não encontrado."}), 404
    payload = request.get_json(force=True)
    for key in ["name", "phone", "photo", "active"]:
        if key in payload:
            member[key] = payload[key]
    save_db(data)
    return jsonify(dashboard(data))


@app.post("/api/expenses")
@login_required
def create_expense():
    data = load_db()
    payload = request.get_json(force=True)
    name = norm(payload.get("name"))
    participants = payload.get("participants") or []
    if not name:
        return jsonify({"error": "Nome da despesa é obrigatório."}), 400
    if not participants:
        return jsonify({"error": "Selecione pelo menos um participante."}), 400
    expense_date = payload.get("date") or date.today().isoformat()
    free_limit = PLANS["free"]["max_expenses_month"]
    if not is_premium(data) and free_limit is not None and monthly_expense_count(data, expense_date[:7]) >= free_limit:
        return limit_error("O plano gratis permite 20 despesas por mes. Ative o Premium para despesas ilimitadas.")
    if not is_premium(data) and payload.get("receipt"):
        return limit_error("Fotos de comprovantes fazem parte do DivideBem Premium.")
    expense = {
        "id": new_id(),
        "group_id": payload.get("group_id") or data["groups"][0]["id"],
        "name": name,
        "category": payload.get("category") or "Outros",
        "amount": as_float(money(payload.get("amount"))),
        "date": expense_date,
        "due_date": payload.get("due_date") or "",
        "paid_by": payload.get("paid_by") or "",
        "participants": participants,
        "split_mode": payload.get("split_mode") or "equal",
        "weights": payload.get("weights") or {},
        "manual_shares": payload.get("manual_shares") or {},
        "status": payload.get("status") or "open",
        "recurring": bool(payload.get("recurring", False)),
        "receipt": payload.get("receipt") or "",
        "notes": norm(payload.get("notes")),
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    data["expenses"].append(expense)
    remember(data, "templates", name)
    remember(data, "categories", expense["category"])
    save_db(data)
    return jsonify(dashboard(data))


@app.patch("/api/expenses/<expense_id>")
@login_required
def update_expense(expense_id):
    data = load_db()
    expense = next((e for e in data["expenses"] if e["id"] == expense_id), None)
    if not expense:
        return jsonify({"error": "Despesa não encontrada."}), 404
    payload = request.get_json(force=True)
    if not is_premium(data) and payload.get("receipt") and payload.get("receipt") != expense.get("receipt"):
        return limit_error("Fotos de comprovantes fazem parte do DivideBem Premium.")
    for key in ["group_id", "name", "category", "date", "due_date", "paid_by", "split_mode", "status", "notes", "receipt"]:
        if key in payload:
            expense[key] = payload[key]
    for key in ["participants", "weights", "manual_shares"]:
        if key in payload:
            expense[key] = payload[key]
    if "amount" in payload:
        expense["amount"] = as_float(money(payload["amount"]))
    if "recurring" in payload:
        expense["recurring"] = bool(payload["recurring"])
    expense["updated_at"] = now_iso()
    remember(data, "templates", expense.get("name"))
    remember(data, "categories", expense.get("category"))
    save_db(data)
    return jsonify(dashboard(data))


@app.delete("/api/expenses/<expense_id>")
@login_required
def delete_expense(expense_id):
    data = load_db()
    before = len(data["expenses"])
    data["expenses"] = [e for e in data["expenses"] if e["id"] != expense_id]
    if len(data["expenses"]) == before:
        return jsonify({"error": "Despesa não encontrada."}), 404
    save_db(data)
    return jsonify(dashboard(data))


@app.get("/api/export.csv")
@login_required
def export_csv():
    data = dashboard(load_db(), request.args)
    members = data["members"]
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["Data", "Grupo", "Categoria", "Despesa", "Valor", "Status", *[m["name"] for m in members], "Observações"])
    groups = by_id(data["groups"])
    for expense in data["expenses"]:
        writer.writerow([
            expense.get("date", ""),
            groups.get(expense.get("group_id"), {}).get("name", ""),
            expense.get("category", ""),
            expense.get("name", ""),
            f'{expense["amount"]:.2f}'.replace(".", ","),
            expense.get("status", ""),
            *[f'{expense["shares"].get(m["id"], 0):.2f}'.replace(".", ",") for m in members],
            expense.get("notes", ""),
        ])
    return Response(out.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=dividebem.csv"})


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8798")), debug=True)

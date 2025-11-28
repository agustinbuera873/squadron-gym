from datetime import datetime, date, timedelta
import calendar
import os
try:
    import mercadopago
except Exception as e:
    mercadopago = None
    # Informar por consola si no está disponible la SDK
    print("Aviso: no se pudo importar mercadopago:", e)

from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from basededatos import db, crear_tabla, agregar_usuario, obtener_usuarios, borrar_usuario_por_id, editar_usuario, borrar_usuarios_vencidos, obtener_usuario_por_id, actualizar_fecha_vencimiento, registrar_pago_db

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev_key")  # usar var de entorno en producción

# Configuración de base de datos y SQLAlchemy
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///gimnasio.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db.init_app(app)

def add_months(d: date, months: int = 1) -> date:
    """Suma meses calendario a una fecha, ajustando al último día si es necesario.
    Ej.: 31/01 + 1 mes -> 28/02 (o 29/02 si es bisiesto). 06/10 + 1 mes -> 06/11.
    """
    y = d.year
    m = d.month
    total = (m - 1) + months
    y += total // 12
    m = (total % 12) + 1
    last_day = calendar.monthrange(y, m)[1]
    day = min(d.day, last_day)
    return date(y, m, day)

def extender_membresia_por_un_mes(usuario_id: int):
    """Extiende la membresía un mes calendario desde la fecha vigente o desde hoy."""
    u = obtener_usuario_por_id(usuario_id)
    if not u:
        return False
    hoy = date.today()
    # Nuevo criterio: siempre contar desde la fecha de pago (hoy),
    # aunque exista una fecha de vencimiento futura.
    base = hoy
    nueva_fv = add_months(base, 1).strftime("%d/%m/%Y")
    actualizar_fecha_vencimiento(usuario_id, nueva_fv)
    return nueva_fv

# Inicializar Mercado Pago con Access Token desde variable de entorno
MP_ACCESS_TOKEN = os.environ.get("MP_ACCESS_TOKEN")
mp = None

if mercadopago is not None and MP_ACCESS_TOKEN:
    try:
        mp = mercadopago.SDK(MP_ACCESS_TOKEN)
    except Exception as e:
        app.logger.exception("Error inicializando Mercado Pago: %s", e)
else:
    app.logger.warning("MERCADO PAGO: MP_ACCESS_TOKEN no definido o SDK no disponible")


def _build_tabla_context():
    usuarios = obtener_usuarios()
    hoy = date.today()
    usuarios_estado = []
    vencidos_detalle = []
    for u in usuarios:  # ahora u es dict
        fv = (u.get("fecha_vencimiento") or "").strip()
        try:
            fecha_venc = datetime.strptime(fv, "%d/%m/%Y").date() if fv else None
        except Exception:
            fecha_venc = None

        if fecha_venc is None:
            estado = "vencido"
        elif fecha_venc <= hoy:
            estado = "vencido"
        elif (fecha_venc - hoy).days <= 7:
            estado = "proximo"
        else:
            estado = "ok"
        usuarios_estado.append({"datos": u, "estado": estado})
        if estado == "vencido":
            vencidos_detalle.append({
                "id": u.get("id"),
                "nombre": f"{u.get('nombre','')} {u.get('apellido','')}",
                "fecha_vencimiento": u.get("fecha_vencimiento") or ""
            })
    return usuarios_estado, vencidos_detalle

@app.route("/")
def home():
    return render_template("home.html")

@app.route("/registro", methods=["GET", "POST"]) 
def registro():
    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        apellido = request.form.get("apellido", "").strip()
        telefono = request.form.get("telefono", "").strip()
        dni = request.form.get("dni", "").strip()
        fecha_vencimiento_raw = request.form.get("fecha_vencimiento", "")
        pago_inicial = request.form.get("pago_inicial")
        monto_raw = request.form.get("monto", "").strip()
        fecha_pago_raw = request.form.get("fecha_pago", "").strip()
        metodo_pago = request.form.get("metodo_pago", "").strip()
        comentarios = request.form.get("comentarios", "").strip()
        
        if not nombre or not apellido:
            flash("Nombre y apellido son obligatorios", "danger")
            return redirect(url_for("registro"))
        
        try:
            if fecha_vencimiento_raw:
                fecha_dt = datetime.strptime(fecha_vencimiento_raw, "%Y-%m-%d")
                fecha_vencimiento = fecha_dt.strftime("%d/%m/%Y")
            else:
                fecha_vencimiento = ""
        except Exception:
            flash("Fecha de vencimiento inválida. Seleccione una fecha válida.", "danger")
            return redirect(url_for("registro"))
        
        try:
            nuevo_id = agregar_usuario(nombre, apellido, telefono, dni, fecha_vencimiento)
            
            if pago_inicial:
                try:
                    if not (monto_raw and fecha_pago_raw and metodo_pago):
                        raise ValueError("Para registrar el pago inicial complete monto, fecha y método")
                    monto_float = float(monto_raw)
                    fecha_pago_dt = datetime.strptime(fecha_pago_raw, "%Y-%m-%d").date()
                    registrar_pago_db(nuevo_id, monto_float, fecha_pago_dt, metodo_pago, comentarios)
                    nueva_fv = add_months(fecha_pago_dt, 1).strftime("%d/%m/%Y")
                    actualizar_fecha_vencimiento(nuevo_id, nueva_fv)
                    flash(f"Usuario agregado y pago inicial registrado. Nueva fecha de vencimiento: {nueva_fv}", "success")
                except Exception as e:
                    app.logger.exception("Error registrando pago inicial en registro")
                    flash(f"Usuario agregado, pero hubo un problema al registrar el pago inicial: {str(e)}", "warning")
            else:
                flash("Usuario agregado correctamente", "success")
        except Exception:
            app.logger.exception("Error al agregar usuario")
            flash("Error al agregar usuario", "danger")
            return redirect(url_for("registro"))
        
        return redirect(url_for("admin", timer_user_id=nuevo_id))
    
    return render_template("registro.html")

@app.route("/admin")
def admin():
    # Mensaje al volver de Mercado Pago (back_urls)
    try:
        status = request.args.get("status") or request.args.get("collection_status")
        if status:
            status = status.lower()
            if status in ("approved", "accredited"):
                flash("Pago aprobado en Mercado Pago.", "success")
            elif status in ("rejected", "cancelled", "failure"):
                flash("El pago fue rechazado/cancelado en Mercado Pago.", "danger")
            else:
                flash("El pago quedó pendiente en Mercado Pago.", "warning")
            return redirect(url_for("admin"))
    except Exception:
        pass

    usuarios_estado, vencidos_detalle = _build_tabla_context()
    return render_template("index.html", usuarios_estado=usuarios_estado, vencidos_detalle=vencidos_detalle)

@app.route("/pago_efectivo/<int:usuario_id>", methods=["POST"]) 
def pago_efectivo(usuario_id):
    """
    Marca un pago en efectivo: extiende la membresía +30 días desde la fecha
    vigente si está en el futuro, o desde hoy si ya venció o no tiene fecha.
    """
    try:
        u = obtener_usuario_por_id(usuario_id)
        if not u:
            flash("Usuario no encontrado", "danger")
            return redirect(url_for("admin"))

        hoy = date.today()
        # Nuevo criterio: siempre desde hoy (fecha de pago)
        nueva_fv = add_months(hoy, 1).strftime("%d/%m/%Y")
        actualizar_fecha_vencimiento(usuario_id, nueva_fv)
        # Registrar pago en efectivo (monto opcional no ingresado en este flujo)
        try:
            registrar_pago_db(usuario_id, 0.0, hoy, "efectivo", "Pago rápido desde admin")
        except Exception:
            app.logger.exception("No se pudo registrar el pago en efectivo en DB")
        flash(f"Pago en efectivo registrado. Nueva fecha de vencimiento: {nueva_fv}", "success")
    except Exception:
        app.logger.exception("Error procesando pago en efectivo")
        flash("Error al registrar pago en efectivo", "danger")
    return redirect(url_for("admin"))

@app.route("/borrar/<int:usuario_id>", methods=["POST", "GET"])
def borrar(usuario_id):
    if request.method != "POST":
        flash("La acción de borrar requiere método POST", "warning")
        return redirect(url_for("admin"))
    try:
        borrar_usuario_por_id(usuario_id)
        flash("Usuario borrado correctamente", "success")
    except Exception as e:
        app.logger.exception("Error al borrar usuario")
        flash("Error al borrar usuario", "danger")
    return redirect(url_for("admin"))

@app.route("/editar/<int:usuario_id>", methods=["POST"]) 
def editar(usuario_id):
    nombre = request.form.get("nombre", "").strip()
    apellido = request.form.get("apellido", "").strip()
    telefono = request.form.get("telefono", "").strip()
    dni = request.form.get("dni", "").strip()
    fecha_vencimiento_raw = request.form.get("fecha_vencimiento", "")
    try:
        if '-' in fecha_vencimiento_raw:
            fecha_dt = datetime.strptime(fecha_vencimiento_raw, "%Y-%m-%d")
            fecha_vencimiento = fecha_dt.strftime("%d/%m/%Y")
        else:
            datetime.strptime(fecha_vencimiento_raw, "%d/%m/%Y")
            fecha_vencimiento = fecha_vencimiento_raw
    except Exception:
        flash("Fecha de vencimiento inválida al editar. Use el selector de fecha.", "danger")
        return redirect(url_for("admin"))
    try:
        editar_usuario(usuario_id, nombre, apellido, telefono, dni, fecha_vencimiento)
        flash("Usuario editado correctamente", "success")
    except Exception as e:
        app.logger.exception("Error al editar usuario")
        flash("Error al editar usuario", "danger")
    return redirect(url_for("admin"))

@app.route("/mp_checkout/<int:usuario_id>", methods=["GET","POST"])
def mp_checkout(usuario_id):
    """
    Checkout one-time: crea una preference y redirige al init_point de Mercado Pago.
    Precio fijo de ejemplo para 'Membresía mensual' (ajusta según tu lógica).
    """
    if mp is None:
        flash("Mercado Pago no configurado", "danger")
        return redirect(url_for("admin"))

    # ejemplo: obtener usuario por id si lo necesitas (aquí solo uso id)
    precio = 2499 / 100.0  # 24.99
    preference_data = {
        "items": [
            {
                "title": "Membresía mensual - Squadron GYM",
                "quantity": 1,
                "currency_id": "ARS",
                "unit_price": precio
            }
        ],
        "external_reference": str(usuario_id),
        "back_urls": {
            "success": url_for("admin", _external=True),
            "failure": url_for("admin", _external=True),
            "pending": url_for("admin", _external=True)
        },
        "auto_return": "approved",
        "metadata": {"usuario_id": usuario_id}
    }
    try:
        preference_response = mp.preference().create(preference_data)
        init_point = preference_response["response"].get("init_point")
        if not init_point:
            app.logger.error("MP preference sin init_point: %s", preference_response)
            flash("Error al crear checkout de Mercado Pago", "danger")
            return redirect(url_for("admin"))
        return redirect(init_point)
    except Exception:
        app.logger.exception("Error creando preference Mercado Pago")
        flash("Error al procesar el pago (Mercado Pago)", "danger")
        return redirect(url_for("admin"))

@app.route("/mp_subscription_create", methods=["POST"])
def mp_subscription_create():
    """
    Flujo básico de suscripción:
    1) Crear plan (si no lo tienes precreado).
    2) Crear preapproval (suscripción) para el usuario y obtener init_point para autorizar.
    Nota: este endpoint es minimal y debe ajustarse a tu modelo (emails, precios, periodicidad).
    """
    if mp is None:
        return jsonify({"error": "Mercado Pago no configurado"}), 400

    email = request.form.get("email") or "cliente@example.com"
    # ejemplo de plan (mensual). Ajusta valores según docs de Mercado Pago.
    plan_data = {
        "reason": "Plan mensual Squadron GYM",
        "auto_recurring": {
            "frequency": 1,
            "frequency_type": "months",
            "transaction_amount": 2499 / 100.0,
            "currency_id": "ARS"
        },
        "back_url": url_for("admin", _external=True)
    }
    try:
        # Crear plan
        plan_resp = mp.preapproval_plan().create(plan_data)
        plan_id = plan_resp["response"].get("id")
        if not plan_id:
            app.logger.error("No se obtuvo plan_id: %s", plan_resp)
            return jsonify({"error": "Error creando plan"}), 500

        # Crear preapproval (suscripción) para el payer
        preapproval_data = {
            "preapproval_plan_id": plan_id,
            "payer_email": email,
            "back_url": url_for("admin", _external=True),
            "auto_recurring": {
                "frequency": 1,
                "frequency_type": "months",
                "transaction_amount": 2499 / 100.0,
                "currency_id": "ARS"
            }
        }
        preapproval_resp = mp.preapproval().create(preapproval_data)
        init_point = preapproval_resp["response"].get("init_point") or preapproval_resp["response"].get("sandbox_init_point")
        if not init_point:
            app.logger.error("No init_point en preapproval: %s", preapproval_resp)
            return jsonify({"error": "Error creando suscripción"}), 500

        # Devuelve URL para que el cliente autorice la suscripción
        return jsonify({"init_point": init_point, "plan_id": plan_id})
    except Exception:
        app.logger.exception("Error creando suscripción Mercado Pago")
        return jsonify({"error": "Error interno al crear suscripción"}), 500

@app.route("/mp_webhook", methods=["POST", "GET"])
def mp_webhook():
    """
    Endpoint para recibir notificaciones de Mercado Pago (IPN / Webhooks).
    Configura esta URL en tu dashboard de Mercado Pago.
    Guarda/actualiza estado de pagos o suscripciones según preference_id / id.
    """
    if mp is None:
        return ("", 200)

    # MP puede enviar params por query y/o body
    args = request.args.to_dict() if request.args else {}
    body = request.get_json(force=True, silent=True) or request.form.to_dict() or {}
    app.logger.info("MP webhook recibido. args=%s body=%s", args, body)

    topic = args.get("type") or args.get("topic") or body.get("type") or body.get("topic")
    # Caso: pagos únicos (preference checkout)
    if topic == "payment":
        payment_id = args.get("id") or args.get("data.id") or body.get("id") or (body.get("data", {}) if isinstance(body, dict) else {}).get("id")
        try:
            if payment_id:
                resp = mp.payment().get(payment_id)
                pay = resp.get("response", {})
                status = pay.get("status")
                external_reference = pay.get("external_reference")
                if status == "approved" and external_reference:
                    try:
                        usuario_id = int(external_reference)
                        nueva_fv = extender_membresia_por_un_mes(usuario_id)
                        app.logger.info("Membresía extendida por pago aprobado. user=%s nueva_fv=%s", usuario_id, nueva_fv)
                    except Exception:
                        app.logger.exception("No se pudo extender membresía desde webhook")
        except Exception:
            app.logger.exception("Error procesando webhook de payment")
        return ("", 200)

    # Otros topics (opcionalmente preapproval para suscripciones)
    if topic == "preapproval":
        pre_id = args.get("id") or args.get("data.id") or body.get("id") or (body.get("data", {}) if isinstance(body, dict) else {}).get("id")
        try:
            if pre_id:
                resp = mp.preapproval().get(pre_id)
                pre = resp.get("response", {})
                status = pre.get("status")  # authorized, paused, cancelled
                # Si usas suscripciones ligadas a un usuario, agrega external_reference cuando creas el preapproval
                usuario_ref = pre.get("external_reference")
                if status in ("authorized", "approved") and usuario_ref:
                    try:
                        usuario_id = int(usuario_ref)
                        nueva_fv = extender_membresia_por_un_mes(usuario_id)
                        app.logger.info("Membresía extendida por suscripción. user=%s nueva_fv=%s", usuario_id, nueva_fv)
                    except Exception:
                        app.logger.exception("No se pudo extender membresía desde preapproval webhook")
        except Exception:
            app.logger.exception("Error procesando webhook de preapproval")
        return ("", 200)

    return ("", 200)

@app.route("/mp_status")
def mp_status():
    if mp is None:
        return jsonify({"ok": False, "msg": "MP no configurado"}), 400
    try:
        # simple ping a la API para validar credenciales
        resp = mp.merchant_orders().search({"limit":1})
        return jsonify({"ok": True, "mp_response": bool(resp)}), 200
    except Exception as e:
        app.logger.exception("Error comprobando MP")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/pagos")
def pagos():
    return render_template("pagos.html")

@app.route("/cleanup_expired", methods=["POST","GET"])
def cleanup_expired():
    # Requiere autenticación si es necesario; aquí es simple
    try:
        count = borrar_usuarios_vencidos()
        flash(f"{count} usuarios vencidos eliminados", "success")
    except Exception:
        app.logger.exception("Error en limpieza de usuarios vencidos")
        flash("Error al limpiar usuarios vencidos", "danger")
    return redirect(url_for("admin"))

# Scheduler (opcional): instalar APScheduler -> py -m pip install APScheduler
try:
    from apscheduler.schedulers.background import BackgroundScheduler
except Exception as _e:
    BackgroundScheduler = None
    # No detener la app si no está APScheduler
    print("Aviso: APScheduler no instalado. Limpieza programada deshabilitada.")

def scheduled_cleanup():
    with app.app_context():
        try:
            borrar_usuarios_vencidos()
        except Exception:
            app.logger.exception("Error en scheduled_cleanup")

def start_scheduler():
    if BackgroundScheduler is None:
        return None
    sched = BackgroundScheduler()
    sched.add_job(scheduled_cleanup, "interval", hours=24)  # cada 24h
    sched.start()
    return sched

if __name__ == "__main__":
    # Aseguramos el contexto de aplicación para crear tablas
    with app.app_context():
        crear_tabla()

    # Evitar iniciar el scheduler dos veces con el reloader de Flask
    if (not app.debug) or (os.environ.get("WERKZEUG_RUN_MAIN") == "true"):
        scheduler = start_scheduler()

    app.run(debug=True)
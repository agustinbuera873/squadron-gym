from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, date

db = SQLAlchemy()

class Usuario(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    apellido = db.Column(db.String(100), nullable=False)
    telefono = db.Column(db.String(20), nullable=False)
    dni = db.Column(db.String(20), nullable=False)
    # permitir valor vacío/nulo y establecer valor por defecto vacío
    fecha_vencimiento = db.Column(db.String(20), nullable=True, default="")
    # relación con pagos
    pagos = db.relationship('Pago', backref='usuario', lazy=True)

class Pago(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'), nullable=False)
    monto = db.Column(db.Float, nullable=False)
    fecha_pago = db.Column(db.Date, nullable=False)
    metodo_pago = db.Column(db.String(20), nullable=False)  # efectivo | transferencia | mercadopago
    comentarios = db.Column(db.Text, nullable=True)
    creado_en = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

def crear_tabla(app=None):
    """
    Crea las tablas. Si se pasa la app, se asegura el app_context.
    """
    if app is not None:
        with app.app_context():
            db.create_all()
    else:
        db.create_all()

def agregar_usuario(nombre, apellido, telefono, dni, fecha_vencimiento):
    usuario = Usuario(
        nombre=nombre,
        apellido=apellido,
        telefono=telefono,
        dni=dni,
        fecha_vencimiento=fecha_vencimiento
    )
    try:
        db.session.add(usuario)
        db.session.commit()
        return usuario.id
    except Exception:
        db.session.rollback()
        raise

def obtener_usuarios():
    usuarios = Usuario.query.all()
    salida = []
    for u in usuarios:
        ultimo_pago = (
            Pago.query.filter_by(usuario_id=u.id)
            .order_by(Pago.fecha_pago.desc(), Pago.creado_en.desc())
            .first()
        )
        salida.append({
            "id": u.id,
            "nombre": u.nombre,
            "apellido": u.apellido,
            "telefono": u.telefono,
            "dni": u.dni,
            "fecha_vencimiento": u.fecha_vencimiento,
            "ultimo_metodo_pago": (ultimo_pago.metodo_pago if ultimo_pago else "")
        })
    return salida

def obtener_usuario_por_id(usuario_id):
    """
    Devuelve un dict con los datos del usuario o None si no existe.
    """
    u = Usuario.query.get(usuario_id)
    if not u:
        return None
    return {
        "id": u.id,
        "nombre": u.nombre,
        "apellido": u.apellido,
        "telefono": u.telefono,
        "dni": u.dni,
        "fecha_vencimiento": u.fecha_vencimiento or "",
    }

def borrar_usuario_por_id(usuario_id):
    usuario = Usuario.query.get(usuario_id)
    if usuario:
        try:
            db.session.delete(usuario)
            db.session.commit()
            return True
        except Exception:
            db.session.rollback()
            raise
    return False

def actualizar_fecha_vencimiento(usuario_id, fecha_vencimiento):
    """
    Actualiza únicamente la fecha_vencimiento (string DD/MM/YYYY) del usuario.
    """
    usuario = Usuario.query.get(usuario_id)
    if usuario:
        try:
            usuario.fecha_vencimiento = fecha_vencimiento
            db.session.commit()
            return True
        except Exception:
            db.session.rollback()
            raise
    return False

def editar_usuario(usuario_id, nombre, apellido, telefono, dni, fecha_vencimiento):
    usuario = Usuario.query.get(usuario_id)
    if usuario:
        try:
            usuario.nombre = nombre
            usuario.apellido = apellido
            usuario.telefono = telefono
            usuario.dni = dni
            usuario.fecha_vencimiento = fecha_vencimiento
            db.session.commit()
            return True
        except Exception:
            db.session.rollback()
            raise
    return False

def borrar_usuarios_vencidos():
    """
    Borra usuarios cuya fecha_vencimiento (DD/MM/YYYY) sea menor a hoy.
    Devuelve la cantidad eliminada.
    """
    hoy = date.today()
    usuarios = Usuario.query.all()
    borrados = 0
    for u in usuarios:
        fv = u.fecha_vencimiento or ""
        try:
            fecha_dt = datetime.strptime(fv, "%d/%m/%Y").date()
        except Exception:
            continue
        if fecha_dt < hoy:
            try:
                db.session.delete(u)
                borrados += 1
            except Exception:
                db.session.rollback()
                raise
    if borrados:
        db.session.commit()
    return borrados

def registrar_pago_db(usuario_id: int, monto: float, fecha_pago: date, metodo_pago: str, comentarios: str = None):
    pago = Pago(
        usuario_id=usuario_id,
        monto=monto,
        fecha_pago=fecha_pago,
        metodo_pago=metodo_pago,
        comentarios=comentarios or ""
    )
    try:
        db.session.add(pago)
        db.session.commit()
        return pago.id
    except Exception:
        db.session.rollback()
        raise

def obtener_ultimo_pago(usuario_id: int):
    return (
        Pago.query.filter_by(usuario_id=usuario_id)
        .order_by(Pago.fecha_pago.desc(), Pago.creado_en.desc())
        .first()
    )


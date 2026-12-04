from datetime import datetime
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session
from database import Base, engine, get_db
from models import DoseLog, Medication, User
from notifications import send_push_notification
from scheduler import start_scheduler


def ensure_schema():
    if engine.dialect.name == "sqlite":
        with engine.begin() as conn:
            cols = [
                row[1] for row in conn.execute(text("PRAGMA table_info(users)"))
            ]
            if "chronic_diseases" not in cols:
                conn.execute(
                    text("ALTER TABLE users ADD COLUMN chronic_diseases VARCHAR")
                )
    elif engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS chronic_diseases VARCHAR"
                )
            )


Base.metadata.create_all(bind=engine)
ensure_schema()

app = FastAPI(title="Chronic Medication Adherence API")
scheduler = None


class UserCreate(BaseModel):
    name: str
    role: str
    chronic_diseases: str | None = None
    fcm_token: str | None = None


class UserUpdate(BaseModel):
    name: str | None = None
    chronic_diseases: str | None = None
    fcm_token: str | None = None


class MedicationCreate(BaseModel):
    patient_id: int
    doctor_id: int
    name: str
    dosage: str | None = None
    notes: str | None = None
    scheduled_time: str
    grace_minutes: int = 15


class DoseActionRequest(BaseModel):
    reason: str | None = None


@app.on_event("startup")
def on_startup():
    global scheduler
    scheduler = start_scheduler()


@app.on_event("shutdown")
def on_shutdown():
    if scheduler:
        scheduler.shutdown()


@app.get("/users/")
def list_users(role: str | None = None, db: Session = Depends(get_db)):
    q = db.query(User)
    if role:
        q = q.filter(User.role == role)
    return q.all()


@app.post("/users/")
def create_user(user: UserCreate, db: Session = Depends(get_db)):
    if user.role not in ("patient", "doctor"):
        raise HTTPException(
            status_code=400, detail="الدور يجب أن يكون patient أو doctor"
        )
    u = User(
        name=user.name,
        role=user.role,
        chronic_diseases=user.chronic_diseases,
        fcm_token=user.fcm_token,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


@app.put("/users/{user_id}")
def update_user(
    user_id: int, payload: UserUpdate, db: Session = Depends(get_db)
):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="المستخدم غير موجود")
    if payload.name is not None:
        u.name = payload.name
    if payload.chronic_diseases is not None:
        u.chronic_diseases = payload.chronic_diseases
    if payload.fcm_token is not None:
        u.fcm_token = payload.fcm_token
    db.commit()
    db.refresh(u)
    return u


@app.post("/medications/")
def create_medication(
    med: MedicationCreate, db: Session = Depends(get_db)
):
    p = (
        db.query(User)
        .filter(User.id == med.patient_id, User.role == "patient")
        .first()
    )
    d = (
        db.query(User)
        .filter(User.id == med.doctor_id, User.role == "doctor")
        .first()
    )
    if not p or not d:
        raise HTTPException(
            status_code=404, detail="تأكد من وجود المريض والطبيب"
        )
    m = Medication(
        patient_id=med.patient_id,
        doctor_id=med.doctor_id,
        name=med.name,
        dosage=med.dosage,
        notes=med.notes,
        scheduled_time=med.scheduled_time,
        grace_minutes=med.grace_minutes,
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    return m


@app.get("/medications/patient/{patient_id}")
def get_patient_medications(patient_id: int, db: Session = Depends(get_db)):
    return (
        db.query(Medication).filter(Medication.patient_id == patient_id).all()
    )


@app.post("/doses/{dose_log_id}/confirm")
def confirm_dose(dose_log_id: int, db: Session = Depends(get_db)):
    log = db.query(DoseLog).filter(DoseLog.id == dose_log_id).first()
    if not log:
        raise HTTPException(status_code=404, detail="سجل الجرعة غير موجود")
    now = datetime.now()
    log.status = "taken"
    log.confirmed_at = now
    log.responded_at = now
    db.commit()
    db.refresh(log)

    med = (
        db.query(Medication).filter(Medication.id == log.medication_id).first()
    )
    if med:
        patient = db.query(User).filter(User.id == med.patient_id).first()
        doctor = db.query(User).filter(User.id == med.doctor_id).first()
        patient_name = patient.name if patient else f"#{med.patient_id}"
        send_push_notification(
            token=doctor.fcm_token if doctor else None,
            title="تأكيد أخذ العلاج",
            body=f"أكد المريض {patient_name} أخذ جرعة ({med.name})",
            data={"type": "dose_confirmed", "dose_log_id": str(log.id)},
        )

    return {
        "message": "تم تأكيد أخذ العلاج بنجاح",
        "dose_log_id": log.id,
        "status": log.status,
    }


@app.post("/doses/{dose_log_id}/skip")
def skip_dose(
    dose_log_id: int,
    payload: DoseActionRequest | None = None,
    db: Session = Depends(get_db),
):
    log = db.query(DoseLog).filter(DoseLog.id == dose_log_id).first()
    if not log:
        raise HTTPException(status_code=404, detail="سجل الجرعة غير موجود")
    now = datetime.now()
    log.status = "skipped"
    log.responded_at = now
    if payload and payload.reason:
        log.reason = payload.reason
    db.commit()
    db.refresh(log)

    med = (
        db.query(Medication).filter(Medication.id == log.medication_id).first()
    )
    if med:
        patient = db.query(User).filter(User.id == med.patient_id).first()
        doctor = db.query(User).filter(User.id == med.doctor_id).first()
        patient_name = patient.name if patient else f"#{med.patient_id}"
        send_push_notification(
            token=doctor.fcm_token if doctor else None,
            title="عدم أخذ الجرعة",
            body=f"أفاد المريض {patient_name} بعدم أخذ جرعة ({med.name})",
            data={"type": "dose_skipped", "dose_log_id": str(log.id)},
        )

    return {
        "message": "تم تسجيل عدم أخذ الجرعة",
        "dose_log_id": log.id,
        "status": log.status,
    }


@app.get("/doses/pending/{patient_id}")
def get_pending_doses(patient_id: int, db: Session = Depends(get_db)):
    rows = (
        db.query(DoseLog, Medication)
        .join(Medication, DoseLog.medication_id == Medication.id)
        .filter(
            Medication.patient_id == patient_id, DoseLog.status == "pending"
        )
        .all()
    )
    return [
        {
            "id": log.id,
            "medication_id": med.id,
            "medication_name": med.name,
            "dosage": med.dosage,
            "notes": med.notes,
            "scheduled_for": log.scheduled_for,
            "status": log.status,
        }
        for log, med in rows
    ]


@app.get("/doses/patient/{patient_id}")
def get_patient_dose_history(patient_id: int, db: Session = Depends(get_db)):
    rows = (
        db.query(DoseLog, Medication)
        .join(Medication, DoseLog.medication_id == Medication.id)
        .filter(Medication.patient_id == patient_id)
        .order_by(DoseLog.scheduled_for.desc())
        .all()
    )
    return [
        {
            "id": log.id,
            "medication_id": med.id,
            "medication_name": med.name,
            "dosage": med.dosage,
            "scheduled_for": log.scheduled_for,
            "status": log.status,
            "confirmed_at": log.confirmed_at,
            "responded_at": log.responded_at,
            "reason": log.reason,
        }
        for log, med in rows
    ]


@app.get("/doses/doctor/{doctor_id}")
def get_doctor_doses(doctor_id: int, db: Session = Depends(get_db)):
    rows = (
        db.query(DoseLog, Medication, User)
        .join(Medication, DoseLog.medication_id == Medication.id)
        .join(User, Medication.patient_id == User.id)
        .filter(Medication.doctor_id == doctor_id)
        .order_by(DoseLog.id.desc())
        .all()
    )
    return [
        {
            "id": log.id,
            "medication_id": med.id,
            "medication_name": med.name,
            "dosage": med.dosage,
            "notes": med.notes,
            "scheduled_time": med.scheduled_time,
            "scheduled_for": log.scheduled_for,
            "status": log.status,
            "confirmed_at": log.confirmed_at,
            "responded_at": log.responded_at,
            "reason": log.reason,
            "doctor_notified": log.doctor_notified,
            "patient_id": med.patient_id,
            "patient_name": patient.name,
            "chronic_diseases": patient.chronic_diseases,
        }
        for log, med, patient in rows
    ]


@app.delete("/users/clear")
def clear_users_by_role(role: str | None = None, db: Session = Depends(get_db)):
    q = db.query(User)
    if role in ("patient", "doctor"):
        q = q.filter(User.role == role)

    target_users = q.all()
    user_ids = [u.id for u in target_users]
    if not user_ids:
        return {"message": "لا توجد أسماء لحذفها", "deleted_count": 0}

    meds_q = db.query(Medication).filter(
        (Medication.patient_id.in_(user_ids)) | (Medication.doctor_id.in_(user_ids))
    )
    med_ids = [m.id for m in meds_q.all()]
    if med_ids:
        db.query(DoseLog).filter(DoseLog.medication_id.in_(med_ids)).delete(
            synchronize_session=False
        )
        meds_q.delete(synchronize_session=False)

    deleted_count = (
        db.query(User)
        .filter(User.id.in_(user_ids))
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"message": "تم حذف الأسماء المحددة بنجاح", "deleted_count": deleted_count}


@app.delete("/users/{user_id}")
def delete_user(user_id: int, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="المستخدم غير موجود")

    meds_q = db.query(Medication).filter(
        (Medication.patient_id == user_id) | (Medication.doctor_id == user_id)
    )
    med_ids = [m.id for m in meds_q.all()]
    if med_ids:
        db.query(DoseLog).filter(DoseLog.medication_id.in_(med_ids)).delete(
            synchronize_session=False
        )
        meds_q.delete(synchronize_session=False)

    db.delete(user)
    db.commit()
    return {"message": "تم حذف المستخدم بنجاح", "id": user_id}
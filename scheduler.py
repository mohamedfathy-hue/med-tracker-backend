from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session
from database import SessionLocal
from models import DoseLog, Medication, User
from notifications import send_push_notification

BAGHDAD_TZ = ZoneInfo("Asia/Baghdad")


def _now_baghdad() -> datetime:
    return datetime.now(BAGHDAD_TZ).replace(tzinfo=None)


def check_doses() -> None:
    db: Session = SessionLocal()
    try:
        now = _now_baghdad()
        current_hm = now.strftime("%H:%M")
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        scheduled_slot = now.replace(second=0, microsecond=0)

        medications = db.query(Medication).all()
        for med in medications:
            if med.scheduled_time == current_hm:
                existing = (
                    db.query(DoseLog)
                    .filter(
                        DoseLog.medication_id == med.id,
                        DoseLog.scheduled_for >= today_start,
                    )
                    .first()
                )
                if not existing:
                    new_log = DoseLog(
                        medication_id=med.id,
                        scheduled_for=scheduled_slot,
                        status="pending",
                    )
                    db.add(new_log)
                    db.commit()
                    db.refresh(new_log)

                    patient = db.query(User).filter(User.id == med.patient_id).first()
                    dosage_text = f" ({med.dosage})" if med.dosage else ""
                    send_push_notification(
                        token=patient.fcm_token if patient else None,
                        title="موعد أخذ العلاج",
                        body=f"حان وقت {med.name}{dosage_text}",
                        data={
                            "type": "dose_reminder",
                            "dose_log_id": str(new_log.id),
                            "patient_id": str(med.patient_id),
                        },
                    )
                    print(
                        f"[PATIENT ALERT] حان موعد علاج ({med.name}) "
                        f"للمريض #{med.patient_id} | DoseLog #{new_log.id}"
                    )

        pending_logs = db.query(DoseLog).filter(DoseLog.status == "pending").all()
        for log in pending_logs:
            med = db.query(Medication).filter(Medication.id == log.medication_id).first()
            if (
                med
                and now >= log.scheduled_for + timedelta(minutes=med.grace_minutes)
                and not log.doctor_notified
            ):
                log.status = "missed"
                log.doctor_notified = 1
                db.commit()

                patient = db.query(User).filter(User.id == med.patient_id).first()
                doctor = db.query(User).filter(User.id == med.doctor_id).first()
                patient_name = patient.name if patient else f"#{med.patient_id}"
                send_push_notification(
                    token=doctor.fcm_token if doctor else None,
                    title="تنبيه: جرعة فائتة",
                    body=f"المريض {patient_name} لم يؤكد جرعة ({med.name})",
                    data={
                        "type": "dose_missed",
                        "dose_log_id": str(log.id),
                        "patient_id": str(med.patient_id),
                    },
                )
                print(
                    f"[DOCTOR ALERT] المريض #{med.patient_id} لم يؤكد أخذ علاج "
                    f"({med.name}) | DoseLog #{log.id}"
                )
    except Exception as exc:
        db.rollback()
        print(f"[SCHEDULER ERROR] {exc}")
    finally:
        db.close()


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=BAGHDAD_TZ)
    scheduler.add_job(
        check_doses,
        "interval",
        seconds=30,
        id="check_doses_job",
        replace_existing=True,
    )
    scheduler.start()
    print(
        f"[SCHEDULER] بدأ المجدول بنجاح عند الساعة {_now_baghdad().strftime('%H:%M:%S')}"
    )
    return scheduler
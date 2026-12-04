from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship
from database import Base


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    role = Column(String, nullable=False)  # "doctor" | "patient"
    chronic_diseases = Column(String, nullable=True)  # مثال: الضغط، السكري
    fcm_token = Column(String, nullable=True)
    medications = relationship(
        "Medication", foreign_keys="Medication.patient_id", back_populates="patient"
    )


class Medication(Base):
    __tablename__ = "medications"
    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    dosage = Column(String, nullable=True)  # مثال: حبة 500mg
    notes = Column(String, nullable=True)   # مثال: بعد الفطور
    scheduled_time = Column(String, nullable=False)  # "HH:MM"
    grace_minutes = Column(Integer, default=15)
    patient = relationship("User", foreign_keys=[patient_id], back_populates="medications")
    doctor = relationship("User", foreign_keys=[doctor_id])
    logs = relationship("DoseLog", back_populates="medication")


class DoseLog(Base):
    __tablename__ = "dose_logs"
    id = Column(Integer, primary_key=True, index=True)
    medication_id = Column(Integer, ForeignKey("medications.id"), nullable=False)
    scheduled_for = Column(DateTime, nullable=False)
    status = Column(String, default="pending")  # "pending" | "taken" | "skipped" | "missed"
    confirmed_at = Column(DateTime, nullable=True)
    responded_at = Column(DateTime, nullable=True)
    reason = Column(String, nullable=True)
    doctor_notified = Column(Integer, default=0)
    medication = relationship("Medication", back_populates="logs")
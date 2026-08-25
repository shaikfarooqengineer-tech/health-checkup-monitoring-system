# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/models.py
# PURPOSE: All Pydantic models, Enums, and permission mapping dicts.
# ══════════════════════════════════════════════════════════════════════════════

import uuid
from enum import Enum
from datetime import datetime
from typing import List, Optional, Dict
from pydantic import BaseModel, Field, ConfigDict, field_validator


# ─── User Role Models ────────────────────────────────────────────────────────

class UserRole(str, Enum):
    SUPERADMIN = "superadmin"
    HOSPITAL_ADMIN = "hospital_admin"
    STAFF = "staff"
    PATIENT = "patient"


# ─── Permission Models ────────────────────────────────────────────────────────

class Permission(str, Enum):
    CREATE_HOSPITAL = "create_hospital"
    MANAGE_HOSPITAL = "manage_hospital"
    ADD_STAFF = "add_staff"
    ADD_PATIENT = "add_patient"
    VIEW_PATIENT_DATA = "view_patient_data"
    EDIT_PATIENT_DATA = "edit_patient_data"
    ASSIGN_DEVICES = "assign_devices"
    VIEW_IOT_STREAM = "view_iot_stream"


# ─── Role Create Permission Mapping ──────────────────────────────────────────

ROLE_CREATE_PERMISSIONS: Dict[UserRole, List[UserRole]] = {
    UserRole.SUPERADMIN:     [UserRole.SUPERADMIN, UserRole.HOSPITAL_ADMIN],
    UserRole.HOSPITAL_ADMIN: [UserRole.STAFF, UserRole.PATIENT],
    UserRole.STAFF:          [UserRole.PATIENT],   # staff can enroll patients
    UserRole.PATIENT:        [],                    # patients cannot create users
}


# ─── Health & Telemetry Schemas ─────────────────────────────────────────────

class Patient(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    room: str
    age: int
    status: str
    avatar_url: Optional[str] = None


class Vitals(BaseModel):
    heart_rate: int
    heart_rate_status: str
    respiration_rate: int
    respiration_status: str
    sleep_status: str
    sleep_quality: str
    fall_detected: bool
    fall_status: str


class RoomStatus(BaseModel):
    presence_detected: bool
    distance: float
    light: int
    temperature: float
    motion: str


class DeviceStatus(BaseModel):
    radar_sensor: str
    signal: str
    battery: int


class Alert(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    type: str
    message: str
    time: str
    severity: str


class SleepQuality(BaseModel):
    total_hours: float
    total_minutes: int
    deep_sleep_hours: float
    deep_sleep_minutes: int
    quality_percentage: int
    quality_label: str


class ActivityLevel(BaseModel):
    movement: str
    steps: int


class DashboardData(BaseModel):
    patient: Patient
    vitals: Vitals
    room_status: RoomStatus
    device_status: DeviceStatus
    alerts: List[Alert]
    sleep_quality: SleepQuality
    activity_level: ActivityLevel
    heart_rate_history: List[dict]
    respiration_history: List[dict]
    timestamp: str


# ─── Hospital Schemas ────────────────────────────────────────────────────────

class HospitalCreate(BaseModel):
    name: str
    address: Optional[str] = None


class Hospital(BaseModel):
    hospital_id: str = Field(default_factory=lambda: f"hospital_{uuid.uuid4().hex[:12]}")
    name: str
    address: Optional[str] = None
    created_by: str  # superadmin user_id
    created_at: datetime


# ─── Auth & User Schemas ─────────────────────────────────────────────────────

class User(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    username: Optional[str] = None
    email: str
    name: str
    picture: Optional[str] = None
    role: UserRole
    hospital_id: Optional[str] = None
    can_create_patients: bool = True
    can_assign_devices: bool = False
    created_at: datetime


class UserCreate(BaseModel):
    username: str
    password: str
    email: str
    name: str
    role: UserRole  # superadmin | hospital_admin | staff | patient
    hospital_id: Optional[str] = None
    can_create_patients: bool = True


class StaffPermissionUpdate(BaseModel):
    can_create_patients: bool


class PatientCreate(BaseModel):
    username: str
    password: str
    email: str
    name: str
    room: Optional[str] = None
    age: Optional[int] = None
    status: str = "Admitted"


class UserUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    username: Optional[str] = None
    picture: Optional[str] = None


class PatientUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    username: Optional[str] = None
    room: Optional[str] = None
    age: Optional[int] = None
    status: Optional[str] = None


class LoginRequest(BaseModel):
    username: str
    password: str


class AdminRegister(BaseModel):
    username: str
    password: str
    email: str
    name: str
    company_name: str


class SessionData(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    session_token: str
    expires_at: datetime
    created_at: datetime


class PasswordResetRequest(BaseModel):
    username: str


class PasswordResetConfirm(BaseModel):
    token: str
    new_password: str


# ─── Device Models ───────────────────────────────────────────────────────────

class DeviceType(str, Enum):
    SLEEP_MONITOR = "sleep_monitor"
    BERRY = "BM"


class DeviceCreate(BaseModel):
    device_serial: str
    device_type: str = Field(
        default="sleep_monitor",
        description="Device type identifier ('sleep_monitor' or 'BM')"
    )
    firmware_version: Optional[str] = None

    @field_validator("device_type")
    @classmethod
    def validate_device_type(cls, v: str) -> str:
        allowed = [dt.value for dt in DeviceType]
        if v not in allowed:
            raise ValueError(f"Invalid device_type '{v}'. Must be one of {allowed}")
        return v


class DeviceAssign(BaseModel):
    hospital_id: str


class DeviceAssignToPatient(BaseModel):
    patient_id: str


class Device(BaseModel):
    model_config = ConfigDict(extra="ignore")
    device_id: str
    device_serial: str
    device_type: str
    firmware_version: Optional[str] = None
    hospital_id: Optional[str] = None
    assigned_patient_id: Optional[str] = None
    status: str  # "available" | "assigned_to_hospital" | "assigned_to_patient"
    last_seen: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class DevicePermissionUpdate(BaseModel):
    can_assign_devices: bool


# ─── Auxiliary & Administrative Schemas ──────────────────────────────────────

class Employee(BaseModel):
    model_config = ConfigDict(extra="ignore")
    employee_id: str
    name: str
    email: str
    phone: Optional[str] = None
    department: Optional[str] = None
    position: Optional[str] = None
    join_date: str
    status: str = "active"  # active, on_leave, inactive
    created_at: datetime


class EmployeeCreate(BaseModel):
    name: str
    email: str
    phone: Optional[str] = None
    department: Optional[str] = None
    position: Optional[str] = None
    join_date: str


class EmployeeUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    department: Optional[str] = None
    position: Optional[str] = None
    join_date: Optional[str] = None
    status: Optional[str] = None


class Activity(BaseModel):
    model_config = ConfigDict(extra="ignore")
    activity_id: str
    user_id: str
    user_name: str
    action: str  # created, updated, deleted, completed
    entity_type: str  # project, task, client, meeting, document, employee
    entity_name: str
    description: str
    created_at: datetime


class Notification(BaseModel):
    model_config = ConfigDict(extra="ignore")
    notification_id: str
    user_id: str
    title: str
    message: str
    type: str  # task_assigned, meeting_reminder, project_update
    is_read: bool = False
    created_at: datetime


class KnowledgeArticle(BaseModel):
    model_config = ConfigDict(extra="ignore")
    article_id: str
    title: str
    content: str
    category: str  # technical, hr, process, general
    tags: List[str] = []
    author_id: str
    author_name: str
    created_at: datetime
    updated_at: datetime


class KnowledgeArticleCreate(BaseModel):
    title: str
    content: str
    category: str
    tags: List[str] = []


class BerryTelemetryPayload(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    event_id: str
    device_type: str = "BM"
    device_id: str
    firmware: Optional[float] = None
    client_id: Optional[str] = None
    status: Optional[str] = None
    uptime_ms: Optional[int] = None
    ts: int
    epoch: int
    iso_timestamp: str
    event_type: str = "vitals"
    timestamp: str
    patient_id: Optional[str] = None

    hr: Optional[float] = None
    rr: Optional[float] = None
    sys: Optional[int] = None
    dia: Optional[int] = None
    mean_bp: Optional[int] = None
    cuff_pressure: Optional[int] = 0
    spo2: Optional[float] = None
    temp: Optional[float] = None
    height_cm: Optional[float] = None
    weight_kg: Optional[float] = None

    ecg_status: Optional[int] = 0
    spo2_status: Optional[int] = 0
    temp_status: Optional[int] = 0
    nibp_status: Optional[int] = 0

    news2_score: Optional[int] = None
    news2_band: Optional[str] = None
    cardiac_risk_label: Optional[str] = None
    cardiac_risk_probability: Optional[float] = None
    fusion_condition: Optional[str] = None
    final_risk_level: Optional[str] = None
    final_explanation: Optional[str] = None

    ecg_wave_batch: List[int] = Field(default_factory=list)
    spo2_wave_batch: List[int] = Field(default_factory=list)

    schema_name: str = Field(default="telemetry", alias="schema")
    site_id: Optional[str] = None
    room_id: Optional[str] = None
    bb: Optional[float] = None


class IngestionPayload(BaseModel):
    device_serial: str
    collection: str
    payload: dict

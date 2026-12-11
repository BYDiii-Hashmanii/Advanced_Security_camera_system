import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Identity, REAL, Text, UniqueConstraint, create_engine, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


load_dotenv(Path(__file__).resolve().parents[1] / '.env')
database_url = os.getenv('DATABASE_URL')
if not database_url:
    raise RuntimeError('Set DATABASE_URL in sentinel-backend/.env or in the environment.')

engine = create_engine(database_url, pool_pre_ping=True, hide_parameters=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Person(Base):
    __tablename__ = 'people'

    person_id: Mapped[str] = mapped_column(primary_key=True)
    full_name: Mapped[str]
    role_type: Mapped[str]
    status: Mapped[str]
    department: Mapped[str]
    phone: Mapped[str | None]
    avatar_url: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FaceTemplate(Base):
    __tablename__ = 'face_templates'
    __table_args__ = (CheckConstraint('cardinality(embedding) = 512 AND array_ndims(embedding) = 1'),)

    template_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey('people.person_id', ondelete='CASCADE'), index=True)
    image_path: Mapped[str]
    embedding: Mapped[list[float]] = mapped_column(ARRAY(REAL))
    model_version: Mapped[str] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Camera(Base):
    __tablename__ = 'cameras'

    camera_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    name: Mapped[str]
    location_group: Mapped[str]
    zone_label: Mapped[str]
    resolution: Mapped[str]


class Recipient(Base):
    __tablename__ = 'recipients'

    recipient_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)


class AlertRule(Base):
    __tablename__ = 'alert_rules'
    __table_args__ = (UniqueConstraint('person_id', 'recipient_id'),)

    rule_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey('people.person_id', ondelete='CASCADE'))
    recipient_id: Mapped[int] = mapped_column(ForeignKey('recipients.recipient_id'), index=True)
    camera_id: Mapped[int | None] = mapped_column(ForeignKey('cameras.camera_id', ondelete='CASCADE'), index=True)
    cooldown_seconds: Mapped[int] = mapped_column(default=300)
    enabled: Mapped[bool] = mapped_column(default=True)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DetectionEvent(Base):
    __tablename__ = 'detection_events'

    event_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    person_id: Mapped[str | None] = mapped_column(ForeignKey('people.person_id', ondelete='SET NULL'), index=True)
    camera_id: Mapped[int | None] = mapped_column(ForeignKey('cameras.camera_id', ondelete='SET NULL'), index=True)
    camera_label: Mapped[str]
    detected_label: Mapped[str]
    detected_status: Mapped[str]
    distance: Mapped[float | None] = mapped_column(REAL)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class Alert(Base):
    __tablename__ = 'alerts'
    __table_args__ = (UniqueConstraint('event_id', 'rule_id'),)

    alert_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey('detection_events.event_id', ondelete='SET NULL'))
    rule_id: Mapped[int | None] = mapped_column(ForeignKey('alert_rules.rule_id', ondelete='SET NULL'), index=True)
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey('recipients.recipient_id'), index=True)
    severity: Mapped[str]
    title: Mapped[str]
    camera_label: Mapped[str]
    description: Mapped[str]
    is_unread: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class Account(Base):
    __tablename__ = 'accounts'

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    email: Mapped[str] = mapped_column(unique=True)
    phone: Mapped[str | None] = mapped_column(unique=True)
    role: Mapped[str]
    password_hash: Mapped[str]
    recovery_hash: Mapped[str]
    avatar: Mapped[str | None]
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey('recipients.recipient_id'), unique=True)


class AccountSession(Base):
    __tablename__ = 'account_sessions'

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey('accounts.id', ondelete='CASCADE'), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AccountInvite(Base):
    __tablename__ = 'account_invites'

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    recipient_id: Mapped[int] = mapped_column(ForeignKey('recipients.recipient_id'), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Passkey(Base):
    __tablename__ = 'passkeys'

    credential_id: Mapped[str] = mapped_column(primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey('accounts.id', ondelete='CASCADE'), index=True)
    public_key: Mapped[bytes]
    sign_count: Mapped[int]


class PasskeyChallenge(Base):
    __tablename__ = 'passkey_challenges'

    id: Mapped[str] = mapped_column(primary_key=True)
    account_id: Mapped[str | None] = mapped_column(ForeignKey('accounts.id', ondelete='CASCADE'))
    challenge: Mapped[bytes]
    purpose: Mapped[str]
    origin: Mapped[str]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class CameraInput(Base):
    __tablename__ = 'camera_inputs'

    camera_id: Mapped[int] = mapped_column(ForeignKey('cameras.camera_id', ondelete='CASCADE'), primary_key=True)
    device_id: Mapped[str | None]
    server_index: Mapped[int | None] = mapped_column(unique=True)


class AlertReview(Base):
    __tablename__ = 'alert_reviews'

    alert_id: Mapped[int] = mapped_column(ForeignKey('alerts.alert_id', ondelete='CASCADE'), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey('accounts.id', ondelete='CASCADE'), primary_key=True)
    read: Mapped[bool] = mapped_column(default=True)
    dismissed: Mapped[bool] = mapped_column(default=False)


class SightingThumbnail(Base):
    __tablename__ = 'sighting_thumbnails'

    event_id: Mapped[int] = mapped_column(ForeignKey('detection_events.event_id', ondelete='CASCADE'), primary_key=True)
    jpeg: Mapped[bytes]


class SightingReview(Base):
    __tablename__ = 'sighting_reviews'

    event_id: Mapped[int] = mapped_column(ForeignKey('detection_events.event_id', ondelete='CASCADE'), primary_key=True)
    state: Mapped[str]
    person_id: Mapped[str | None] = mapped_column(ForeignKey('people.person_id', ondelete='SET NULL'))


class PersonClearance(Base):
    __tablename__ = 'person_clearances'

    person_id: Mapped[str] = mapped_column(ForeignKey('people.person_id', ondelete='CASCADE'), primary_key=True)
    property_name: Mapped[str] = mapped_column(primary_key=True)
    zones: Mapped[list[str]] = mapped_column(ARRAY(Text))
    family_tier: Mapped[str | None]


class ConsoleAction(Base):
    __tablename__ = 'console_actions'

    action_id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    account_id: Mapped[str | None] = mapped_column(ForeignKey('accounts.id', ondelete='SET NULL'))
    camera_id: Mapped[int | None] = mapped_column(ForeignKey('cameras.camera_id', ondelete='SET NULL'))
    action: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert

from ..database import Account, AccountInvite, Alert, AlertReview, AlertRule, Camera, Person, Recipient, SessionLocal
from ..security import AdminAccount, CurrentAccount, now
from ..shared import camera_number


router = APIRouter()


class AlertCreate(BaseModel):
    severity: str = 'warning'
    title: str
    camera: str
    description: str
    recipient: str | None = None


class AlertRuleCreate(BaseModel):
    person_id: str
    recipient: str = Field(min_length=1, max_length=120)
    camera_id: str | None = None
    cooldown_seconds: int = Field(default=300, ge=1, le=86400)
    enabled: bool = True


def serialize_alert(alert: Alert, recipient: str | None) -> dict:
    return {
        'id': str(alert.alert_id),
        'severity': alert.severity,
        'title': alert.title,
        'time': alert.created_at.strftime('%Y-%m-%d %H:%M'),
        'camera': alert.camera_label,
        'description': alert.description,
        'unread': alert.is_unread,
        'recipient': recipient,
    }


def get_recipient(db, name: str) -> int:
    name = name.strip()
    if not name:
        raise HTTPException(422, 'Enter a recipient name.')
    key = name.lower()
    aliases = db.execute(
        select(Recipient, Account.id).outerjoin(Account, Account.recipient_id == Recipient.recipient_id)
        .where(func.lower(func.btrim(Recipient.name)) == key).order_by(Recipient.recipient_id)
    ).all()
    linked = [recipient for recipient, account_id in aliases if account_id is not None]
    if linked:
        return unique_recipient(linked, name).recipient_id

    if aliases:
        pending_ids = set(db.scalars(select(AccountInvite.recipient_id).where(
            AccountInvite.recipient_id.in_([recipient.recipient_id for recipient, _ in aliases]), AccountInvite.expires_at > now(),
        )))
        pending = [recipient for recipient, _ in aliases if recipient.recipient_id in pending_ids]
        if pending:
            return unique_recipient(pending, name).recipient_id

    profiles = db.scalars(select(Account.recipient_id).where(
        Account.role == 'recipient', Account.recipient_id.is_not(None),
        or_(*(func.lower(func.btrim(field)) == key for field in (Account.name, Account.email, Account.phone))),
    ).limit(2)).all()
    if len(profiles) > 1:
        raise HTTPException(422, 'More than one account matches this recipient. Enter their invitation name or account email.')
    if profiles:
        return profiles[0]
    if aliases:
        return unique_recipient([recipient for recipient, _ in aliases], name).recipient_id

    statement = insert(Recipient).values(name=name)
    return db.scalar(
        statement.on_conflict_do_update(index_elements=[Recipient.name], set_={'name': name})
        .returning(Recipient.recipient_id)
    )


def unique_recipient(recipients: list[Recipient], name: str) -> Recipient:
    if len(recipients) == 1:
        return recipients[0]
    exact = next((recipient for recipient in recipients if recipient.name == name), None)
    if exact is not None:
        return exact
    raise HTTPException(422, 'More than one recipient matches this name. Enter the exact invitation name.')


def save_rule(db, person_id: str, recipient_id: int, **rule_settings) -> int:
    statement = insert(AlertRule).values(
        person_id=person_id, recipient_id=recipient_id, **rule_settings,
    )
    if rule_settings:
        statement = statement.on_conflict_do_update(
            index_elements=[AlertRule.person_id, AlertRule.recipient_id], set_=rule_settings,
        )
    else:
        statement = statement.on_conflict_do_update(
            index_elements=[AlertRule.person_id, AlertRule.recipient_id], set_={'enabled': True},
        )
    return db.scalar(statement.returning(AlertRule.rule_id))


@router.post('/api/alert-rules')
def add_alert_rule(payload: AlertRuleCreate, account: AdminAccount):
    with SessionLocal.begin() as db:
        if db.get(Person, payload.person_id) is None:
            raise HTTPException(404, 'Person not found.')
        camera_id = camera_number(payload.camera_id) if payload.camera_id else None
        if camera_id is not None and db.get(Camera, camera_id) is None:
            raise HTTPException(404, 'Camera not found.')
        rule_id = save_rule(
            db, payload.person_id, get_recipient(db, payload.recipient), camera_id=camera_id,
            cooldown_seconds=payload.cooldown_seconds, enabled=payload.enabled,
        )
    return {'id': rule_id}


@router.get('/api/alerts')
def get_alerts(account: CurrentAccount):
    statement = (select(Alert, Recipient.name, AlertReview)
                 .outerjoin(Recipient)
                 .outerjoin(AlertReview, and_(AlertReview.alert_id == Alert.alert_id, AlertReview.account_id == account.id))
                 .where(AlertReview.dismissed.is_not(True)).order_by(Alert.created_at.desc()).limit(50))
    if account.role == 'recipient':
        statement = statement.where(Alert.recipient_id == account.recipient_id)
    with SessionLocal() as db:
        return [dict(serialize_alert(alert, name), unread=alert.is_unread and not (review and review.read))
                for alert, name, review in db.execute(statement)]


@router.post('/api/alerts')
def create_alert(payload: AlertCreate, account: AdminAccount):
    with SessionLocal.begin() as db:
        alert = Alert(
            severity=payload.severity, title=payload.title, camera_label=payload.camera,
            description=payload.description, recipient_id=get_recipient(db, payload.recipient) if payload.recipient else None,
        )
        db.add(alert)
        db.flush()
        return serialize_alert(alert, payload.recipient)


@router.post('/api/alerts/mark-read')
def mark_all_alerts_read(account: CurrentAccount):
    with SessionLocal.begin() as db:
        statement = select(Alert.alert_id).where(Alert.is_unread)
        if account.role == 'recipient':
            statement = statement.where(Alert.recipient_id == account.recipient_id)
        alerts = db.scalars(statement).all()
        if alerts:
            db.execute(insert(AlertReview).values([
                {'alert_id': alert_id, 'account_id': account.id, 'read': True} for alert_id in alerts
            ]).on_conflict_do_update(index_elements=[AlertReview.alert_id, AlertReview.account_id], set_={'read': True}))
    return {'status': 'ok'}


@router.delete('/api/alerts/{alert_id}')
def dismiss_alert(alert_id: int, account: CurrentAccount):
    with SessionLocal.begin() as db:
        alert = db.get(Alert, alert_id)
        if alert is None or (account.role == 'recipient' and alert.recipient_id != account.recipient_id):
            raise HTTPException(404, 'Alert not found.')
        db.execute(insert(AlertReview).values(alert_id=alert_id, account_id=account.id, read=True, dismissed=True)
                   .on_conflict_do_update(index_elements=[AlertReview.alert_id, AlertReview.account_id],
                                          set_={'read': True, 'dismissed': True}))
    return {'status': 'ok'}

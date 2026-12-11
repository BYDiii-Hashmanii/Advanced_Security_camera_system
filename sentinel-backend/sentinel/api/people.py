import asyncio
import re
import uuid

import cv2
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from ..database import AlertRule, FaceTemplate, Person, Recipient, SessionLocal
from ..recognition import MAX_IMAGE_BYTES, MODEL_VERSION, FaceInputError, decode_image, extract_512d_embedding
from ..shared import AVATAR_DIR, PERSON_STATUSES
from .alerts import get_recipient, save_rule


router = APIRouter()


class PersonStatus(BaseModel):
    status: str


def serialize_person(person: Person, recipient: str | None = None) -> dict:
    return {
        'id': person.person_id,
        'name': person.full_name,
        'role': person.role_type,
        'status': person.status,
        'dateLabel': f"Added: {person.created_at.strftime('%Y-%m-%d %H:%M')}",
        'createdAt': person.created_at.isoformat(),
        'department': person.department,
        'avatar': person.avatar_url,
        'phone': person.phone,
        'alertRecipient': recipient,
    }


@router.get('/api/people')
def get_people():
    first_recipient = (
        select(Recipient.name).join(AlertRule).where(
            AlertRule.person_id == Person.person_id, AlertRule.enabled, AlertRule.camera_id.is_(None),
        )
        .order_by(AlertRule.rule_id).limit(1).correlate(Person).scalar_subquery()
    )
    with SessionLocal() as db:
        rows = db.execute(select(Person, first_recipient).order_by(Person.created_at.desc())).all()
        return [serialize_person(person, recipient) for person, recipient in rows]


@router.post('/api/enroll')
async def enroll_person(
    name: str = Form(..., max_length=120),
    person_id: str = Form('', max_length=64),
    status: str = Form('Known'),
    department: str = Form('General Clearance', max_length=120),
    phone: str = Form('', max_length=40),
    alert_recipient: str = Form('', max_length=120),
    replace_recipient: bool = Form(False),
    file: UploadFile | None = File(None),
):
    if not name.strip() or status not in PERSON_STATUSES:
        raise HTTPException(422, 'Provide a name and a valid person status.')
    pid = person_id.strip() or uuid.uuid4().hex
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', pid):
        raise HTTPException(422, 'Person ID may contain letters, numbers, underscores, and hyphens.')

    raw_image = await file.read(MAX_IMAGE_BYTES + 1) if file else None
    try:
        return await asyncio.to_thread(
            save_enrollment, pid, name.strip(), status, department, phone.strip() or None,
            alert_recipient.strip(), raw_image, replace_recipient,
        )
    except FaceInputError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


def save_enrollment(pid, name, status, department, phone, recipient, raw_image, replace_recipient):
    avatar = None
    if raw_image is not None:
        image = decode_image(raw_image)
        embedding = extract_512d_embedding(image)
        success, jpeg = cv2.imencode('.jpg', image)
        if not success:
            raise FaceInputError('Could not prepare the enrollment photo.')
        avatar = AVATAR_DIR / f'{uuid.uuid4().hex}.jpg'

    try:
        if avatar:
            avatar.write_bytes(jpeg.tobytes())
        with SessionLocal.begin() as db:
            values = {
                'full_name': name,
                'role_type': 'Family' if status == 'Family Member' else 'Staff',
                'status': status,
                'department': 'Home Villa • Family' if status == 'Family Member' else department,
                'phone': phone,
            }
            if avatar:
                values['avatar_url'] = f'/avatars/{avatar.name}'
            statement = insert(Person).values(person_id=pid, **values)
            person = db.scalar(
                statement.on_conflict_do_update(index_elements=[Person.person_id], set_=values).returning(Person)
            )
            if avatar:
                db.add(FaceTemplate(
                    person_id=pid, image_path=avatar.name, embedding=embedding, model_version=MODEL_VERSION,
                ))
            recipient_id = get_recipient(db, recipient) if recipient else None
            if replace_recipient:
                previous = delete(AlertRule).where(AlertRule.person_id == pid, AlertRule.camera_id.is_(None))
                if recipient_id is not None:
                    previous = previous.where(AlertRule.recipient_id != recipient_id)
                db.execute(previous)
            if recipient_id is not None:
                save_rule(db, pid, recipient_id)
            return serialize_person(person, db.get(Recipient, recipient_id).name if recipient_id is not None else None)
    except Exception:
        if avatar:
            avatar.unlink(missing_ok=True)
        raise


@router.patch('/api/people/{person_id}/status')
def update_person_status(person_id: str, payload: PersonStatus):
    if payload.status not in PERSON_STATUSES:
        raise HTTPException(422, 'Choose a valid person status.')
    with SessionLocal.begin() as db:
        person = db.get(Person, person_id)
        if person is None:
            raise HTTPException(404, 'Person not found.')
        person.status = payload.status
        person.role_type = 'Family' if payload.status == 'Family Member' else 'Staff'
        return serialize_person(person)


@router.delete('/api/people/{person_id}')
def delete_person(person_id: str):
    with SessionLocal.begin() as db:
        person = db.get(Person, person_id, with_for_update=True)
        if person is None:
            raise HTTPException(404, 'Person not found.')
        files = db.scalars(select(FaceTemplate.image_path).where(FaceTemplate.person_id == person_id)).all()
        db.delete(person)
    for filename in files:
        if re.fullmatch(r'[a-f0-9]{32}\.jpg', filename):
            (AVATAR_DIR / filename).unlink(missing_ok=True)
    return {'deleted': person_id}

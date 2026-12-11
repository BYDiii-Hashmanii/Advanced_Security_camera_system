from io import BytesIO

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert

from ..database import Camera, ConsoleAction, DetectionEvent, Person, PersonClearance, SessionLocal, SightingReview, SightingThumbnail
from ..security import AdminAccount
from ..shared import camera_number


router = APIRouter(tags=['monitoring'])
ACCESS_ZONES = ['Main Gate • Perimeter access', 'Front Door / Entrance • Keyless smart lock',
                'Garage & Driveway • Vehicle roller shutter']
PROPERTIES = {'Home Villa', 'Corporate Office'}
FAMILY_TIERS = {'Full Home Access', 'Smart Lock Bypass', 'Silent Entry'}


class TriageDecision(BaseModel):
    person_id: str | None = None


class ClearanceChange(BaseModel):
    property_name: str = 'Home Villa'
    zones: list[str] | None = Field(default=None, max_length=3)
    family_tier: str | None = None


class CameraAction(BaseModel):
    action: str
    camera_id: str | None = None


class ReportRequest(BaseModel):
    password: str = Field(min_length=8, max_length=100)


def unresolved():
    return (select(DetectionEvent).outerjoin(SightingReview, SightingReview.event_id == DetectionEvent.event_id)
            .where(DetectionEvent.detected_status == 'Unknown', SightingReview.event_id.is_(None)))


def sightings(person_id: str):
    return (select(DetectionEvent).outerjoin(SightingReview, SightingReview.event_id == DetectionEvent.event_id)
            .where(or_(DetectionEvent.person_id == person_id, SightingReview.person_id == person_id))
            .order_by(DetectionEvent.created_at.desc()))


def serialize_event(event: DetectionEvent) -> dict:
    return {'id': event.event_id, 'time': event.created_at.isoformat(), 'camera': event.camera_label,
            'cameraId': f'CAM {event.camera_id:02d}' if event.camera_id else None,
            'personId': event.person_id, 'label': event.detected_label,
            'status': event.detected_status, 'distance': event.distance}


@router.get('/api/overview')
def overview(account: AdminAccount):
    with SessionLocal() as db:
        counts = dict(db.execute(select(Person.status, func.count()).group_by(Person.status)).all())
        return {'total': sum(counts.values()), 'known': counts.get('Known', 0) + counts.get('Family Member', 0),
                'restricted': counts.get('Known But Restricted', 0),
                'unknown': db.scalar(select(func.count()).select_from(unresolved().subquery()))}


@router.get('/api/sightings/unknown')
def unknown_sightings(account: AdminAccount):
    statement = (unresolved().add_columns(SightingThumbnail.event_id.is_not(None))
                 .outerjoin(SightingThumbnail, SightingThumbnail.event_id == DetectionEvent.event_id)
                 .order_by(DetectionEvent.created_at.desc()).limit(100))
    with SessionLocal() as db:
        return [dict(serialize_event(event), thumbnailUrl=f'/api/sightings/{event.event_id}/thumbnail' if has_photo else None)
                for event, has_photo in db.execute(statement)]


@router.get('/api/sightings/{event_id}/thumbnail')
def sighting_thumbnail(event_id: int, account: AdminAccount):
    with SessionLocal() as db:
        photo = db.get(SightingThumbnail, event_id)
        if photo is None:
            raise HTTPException(404, 'No photo was saved for this sighting.')
        return Response(photo.jpeg, media_type='image/jpeg', headers={'Cache-Control': 'private, no-store'})


@router.get('/api/sightings/recent')
def recent_sightings(account: AdminAccount):
    with SessionLocal() as db:
        rows = db.scalars(select(DetectionEvent).order_by(DetectionEvent.created_at.desc()).limit(30))
        return [serialize_event(row) for row in rows]


@router.post('/api/sightings/{event_id}/review')
def review_sighting(event_id: int, payload: TriageDecision, account: AdminAccount):
    with SessionLocal.begin() as db:
        event = db.get(DetectionEvent, event_id, with_for_update=True)
        if event is None or event.detected_status != 'Unknown':
            raise HTTPException(404, 'Unknown sighting not found.')
        if payload.person_id and db.get(Person, payload.person_id) is None:
            raise HTTPException(404, 'Person not found.')
        state = 'identified' if payload.person_id else 'dismissed'
        statement = (insert(SightingReview).values(event_id=event_id, state=state, person_id=payload.person_id)
                     .on_conflict_do_nothing().returning(SightingReview.event_id))
        if db.scalar(statement) is None:
            raise HTTPException(409, 'This sighting has already been reviewed.')
    return {'status': state}


@router.get('/api/people/{person_id}/sightings')
def person_sightings(person_id: str, account: AdminAccount):
    with SessionLocal() as db:
        if db.get(Person, person_id) is None:
            raise HTTPException(404, 'Person not found.')
        return [serialize_event(row) for row in db.scalars(sightings(person_id).limit(100))]


@router.get('/api/people/{person_id}/clearance')
def get_clearance(person_id: str, account: AdminAccount):
    with SessionLocal() as db:
        rows = db.scalars(select(PersonClearance).where(PersonClearance.person_id == person_id))
        return [{'property_name': row.property_name, 'zones': row.zones, 'family_tier': row.family_tier} for row in rows]


@router.put('/api/people/{person_id}/clearance')
def save_clearance(person_id: str, payload: ClearanceChange, account: AdminAccount):
    prop, zones, tier = payload.property_name, payload.zones, payload.family_tier
    if (prop not in PROPERTIES or (zones is not None and set(zones) - set(ACCESS_ZONES))
            or (tier and tier not in FAMILY_TIERS)):
        raise HTTPException(422, 'Choose an available property, access zone, and family tier.')
    if zones is None and not tier:
        raise HTTPException(422, 'Select a family tier or submit the property zones.')
    with SessionLocal.begin() as db:
        person = db.get(Person, person_id, with_for_update=True)
        if person is None:
            raise HTTPException(404, 'Person not found.')
        row = db.get(PersonClearance, (person_id, prop))
        if row is None:
            row = PersonClearance(person_id=person_id, property_name=prop, zones=[])
            db.add(row)
        if zones is not None:
            row.zones = [zone for zone in ACCESS_ZONES if zone in zones]
        if tier:
            row.family_tier = tier
            person.status, person.role_type = 'Family Member', 'Family'
    return {'status': 'saved'}


@router.post('/api/camera-actions')
def record_camera_action(payload: CameraAction, account: AdminAccount):
    if payload.action not in {'alarm-start', 'alarm-stop', 'snapshot', 'intercom-start', 'intercom-stop'}:
        raise HTTPException(422, 'Unknown camera action.')
    with SessionLocal.begin() as db:
        camera_id = camera_number(payload.camera_id) if payload.camera_id else None
        if camera_id and db.get(Camera, camera_id) is None:
            raise HTTPException(404, 'Camera not found.')
        db.add(ConsoleAction(account_id=account.id, camera_id=camera_id, action=payload.action))
    return {'status': 'saved'}


@router.post('/api/people/{person_id}/dossier')
def export_dossier(person_id: str, payload: ReportRequest, account: AdminAccount):
    from reportlab.lib.pdfencrypt import StandardEncryption
    from reportlab.pdfgen.canvas import Canvas

    with SessionLocal() as db:
        person = db.get(Person, person_id)
        if person is None:
            raise HTTPException(404, 'Person not found.')
        events = db.scalars(sightings(person_id).limit(1000)).all()
    buffer = BytesIO()
    encryption = StandardEncryption(payload.password, canModify=0, strength=128)
    pdf = Canvas(buffer, encrypt=encryption)
    pdf.setTitle('Intelligent Sentinel Sighting Report')
    pdf.setFont('Helvetica-Bold', 16)
    pdf.drawString(48, 786, 'Intelligent Sentinel Sighting Report')
    pdf.setFont('Helvetica', 11)
    pdf.drawString(48, 758, f'{person.full_name[:68]} ({person.person_id[:40]})')
    y = 725
    for item in events:
        if y < 48:
            pdf.showPage()
            pdf.setFont('Helvetica', 11)
            y = 786
        distance = f'distance {item.distance:.3f}' if item.distance is not None else 'distance unavailable'
        pdf.drawString(48, y, f'{item.created_at:%Y-%m-%d %H:%M}  {item.camera_label[:35]}  {item.detected_status}  {distance}')
        y -= 18
    if not events:
        pdf.drawString(48, y, 'No sightings recorded for this person.')
    pdf.save()
    return Response(buffer.getvalue(), media_type='application/pdf',
                    headers={'Content-Disposition': 'attachment; filename="sighting-report.pdf"', 'Cache-Control': 'no-store'})

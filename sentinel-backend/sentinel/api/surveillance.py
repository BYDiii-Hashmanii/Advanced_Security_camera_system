import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from time import monotonic

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from numpy import ndarray
from sqlalchemy import or_, select

from ..database import Alert, AlertRule, Camera, DetectionEvent, Person, SessionLocal, SightingThumbnail
from ..recognition import MAX_IMAGE_BYTES, FaceInputError, analyze_frame_sync, decode_frame, make_face_thumbnail
from ..security import SESSION_COOKIE, session_account
from ..shared import camera_number


router = APIRouter()
logger = logging.getLogger(__name__)


def record_detections(detections: list[dict], camera_label: str, image: ndarray | None = None):
    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        camera = db.get(Camera, camera_number(camera_label)) if camera_label != 'Webcam' else None
        location = camera.name if camera else 'Webcam'
        for detection in detections:
            person_id = detection['personId']
            if person_id and db.get(Person, person_id, with_for_update={'read': True}) is None:
                continue
            event = DetectionEvent(
                person_id=person_id, camera_id=camera.camera_id if camera else None, camera_label=location,
                detected_label=detection['label'], detected_status=detection['status'], distance=detection['distance'],
            )
            db.add(event)
            if person_id is None:
                if image is not None and detection['status'] == 'Unknown' and detection.get('box'):
                    jpeg = make_face_thumbnail(image, detection['box'])
                    if jpeg:
                        db.flush()
                        db.add(SightingThumbnail(event_id=event.event_id, jpeg=jpeg))
                continue
            rules = db.scalars(
                select(AlertRule).where(
                    AlertRule.person_id == person_id, AlertRule.enabled,
                    or_(AlertRule.camera_id.is_(None), AlertRule.camera_id == event.camera_id),
                ).order_by(AlertRule.rule_id).with_for_update()
            )
            for rule in rules:
                if rule.last_notified_at and now < rule.last_notified_at + timedelta(seconds=rule.cooldown_seconds):
                    continue
                db.flush()
                db.add(Alert(
                    event_id=event.event_id, rule_id=rule.rule_id, recipient_id=rule.recipient_id,
                    severity='critical' if detection['status'] == 'Known But Restricted' else 'info',
                    title=f"{detection['label']} detected", camera_label=location,
                    description=f"{detection['label']} was recognized at {location}.",
                ))
                rule.last_notified_at = now


def record_browser_detections(detections: list[dict], camera_label: str, frame: str):
    image = None
    if any(item['status'] == 'Unknown' and item.get('box') for item in detections):
        try:
            image = decode_frame(frame)
        except FaceInputError:
            pass
    record_detections(detections, camera_label, image)


def allowed_socket_origin(websocket: WebSocket) -> bool:
    origin = websocket.headers.get('origin')
    scheme = 'https' if websocket.url.scheme == 'wss' else 'http'
    expected = f'{scheme}://{websocket.url.netloc}'
    return not origin or origin in {expected, 'http://localhost:4200', 'http://127.0.0.1:4200'}


@router.websocket('/ws/surveillance')
async def surveillance_ws(websocket: WebSocket):
    if not allowed_socket_origin(websocket):
        await websocket.close(code=1008)
        return
    account = await asyncio.to_thread(session_account, websocket.cookies.get(SESSION_COOKIE))
    if account is None or account.role != 'admin':
        await websocket.close(code=1008)
        return
    await websocket.accept()
    previous_ids = set()
    recent = {}
    analysis_failed = False
    storage_failed = False
    try:
        while True:
            raw_msg = await websocket.receive_text()
            if len(raw_msg) > (MAX_IMAGE_BYTES * 4 // 3) + 1024:
                await websocket.send_json({'detections': [], 'error': 'Frame is too large.'})
                continue
            try:
                payload = json.loads(raw_msg) if raw_msg.startswith('{') else {'frame': raw_msg}
                frame = payload.get('frame', '')
                camera_label = payload.get('camera_id') or 'Webcam'
                if camera_label != 'Webcam':
                    camera_number(camera_label)
                if not isinstance(frame, str):
                    raise ValueError('Frame must be a string.')
            except (ValueError, TypeError, HTTPException):
                await websocket.send_json({'detections': [], 'error': 'Invalid surveillance frame.'})
                previous_ids.clear()
                continue
            try:
                detections = await asyncio.to_thread(analyze_frame_sync, frame) if frame else []
                analysis_failed = False
            except Exception:
                if not analysis_failed:
                    logger.exception('Surveillance face analysis failed for %s', camera_label)
                analysis_failed = True
                await websocket.send_json({'detections': [], 'error': 'Face analysis failed. Check the Sentinel server log.'})
                previous_ids.clear()
                continue

            now = monotonic()
            recent = {key: timestamp for key, timestamp in recent.items() if now - timestamp < 15}
            current_ids = {(camera_label, item['personId']) for item in detections}
            events = []
            for item in detections:
                key = (camera_label, item['personId'])
                if key in previous_ids and key not in recent:
                    events.append(item)
                    recent[key] = now
            if events:
                try:
                    await asyncio.to_thread(record_browser_detections, events, camera_label, frame)
                    storage_failed = False
                except Exception:
                    if not storage_failed:
                        logger.exception('Surveillance could not save sightings for %s', camera_label)
                    storage_failed = True
            previous_ids = current_ids
            await websocket.send_json({
                'detections': detections,
                'warning': 'Live detection is working, but sightings could not be saved.' if storage_failed else None,
            })
    except WebSocketDisconnect:
        pass

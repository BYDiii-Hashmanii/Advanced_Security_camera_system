import asyncio

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..database import Camera, CameraInput, SessionLocal
from ..monitor import monitors
from ..shared import camera_number


router = APIRouter()


class CameraCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    location: str = 'Home'
    zone: str = ''
    resolution: str = '1080p'
    device_id: str = Field(default='', max_length=200)
    server_index: int | None = Field(default=None, ge=0, le=31)


def serialize_camera(camera: Camera, camera_input: CameraInput | None) -> dict:
    server_camera = camera_input is not None and camera_input.server_index is not None
    worker = monitors.get(camera.camera_id) if server_camera else None
    online = bool(worker and worker.latest())
    return {
        'id': f'CAM {camera.camera_id:02d}',
        'name': camera.name,
        'location': camera.location_group,
        'zone': camera.zone_label,
        'resolution': camera.resolution,
        'status': worker.error or 'Monitoring' if online else 'Starting or offline' if server_camera else 'Configured',
        'online': online,
        'deviceId': camera_input.device_id if camera_input else None,
        'serverCamera': server_camera,
    }


@router.get('/api/cameras')
def get_cameras():
    with SessionLocal() as db:
        statement = select(Camera, CameraInput).outerjoin(CameraInput).order_by(Camera.camera_id)
        return [serialize_camera(camera, camera_input) for camera, camera_input in db.execute(statement)]


@router.post('/api/cameras')
def add_camera(payload: CameraCreate):
    if not payload.name.strip():
        raise HTTPException(422, 'Enter a camera name.')
    try:
        with SessionLocal.begin() as db:
            camera = Camera(
                name=payload.name.strip(), location_group=payload.location,
                zone_label=payload.zone.strip() or f'{payload.location} Perimeter', resolution=payload.resolution,
            )
            db.add(camera)
            db.flush()
            camera_input = None
            if payload.device_id or payload.server_index is not None:
                camera_input = CameraInput(camera_id=camera.camera_id,
                                           device_id=payload.device_id if payload.server_index is None else None,
                                           server_index=payload.server_index)
                db.add(camera_input)
    except IntegrityError as exc:
        raise HTTPException(409, 'That server camera index is already configured.') from exc
    if payload.server_index is not None:
        monitors.start(camera.camera_id, payload.server_index)
    return serialize_camera(camera, camera_input)


@router.delete('/api/cameras/{camera_id}')
def delete_camera(camera_id: str):
    number = camera_number(camera_id)
    with SessionLocal.begin() as db:
        camera = db.get(Camera, number)
        if camera is None:
            raise HTTPException(404, 'Camera not found.')
        db.delete(camera)
    monitors.stop(number)
    return {'deleted': camera_id}


@router.get('/api/cameras/{camera_id}/stream')
async def camera_stream(camera_id: str):
    worker = monitors.get(camera_number(camera_id))
    if worker is None:
        raise HTTPException(404, 'Server camera not found.')

    async def frames():
        previous = None
        while not worker.stopped.is_set():
            jpeg = worker.latest()
            if jpeg is not None and jpeg is not previous:
                previous = jpeg
                yield b'--sentinel\r\nContent-Type: image/jpeg\r\n\r\n' + jpeg + b'\r\n'
            await asyncio.sleep(0.1)

    return StreamingResponse(frames(), media_type='multipart/x-mixed-replace; boundary=sentinel',
                             headers={'Cache-Control': 'no-store'})


@router.get('/api/cameras/{camera_id}/snapshot')
def camera_snapshot(camera_id: str):
    worker = monitors.get(camera_number(camera_id))
    jpeg = worker.latest() if worker else None
    if jpeg is None:
        raise HTTPException(404, 'The camera has not provided a frame.')
    return Response(jpeg, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})

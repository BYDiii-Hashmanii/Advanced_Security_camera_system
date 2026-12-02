import os
import uuid
import json
import base64
import asyncio
import shutil
from datetime import datetime

import cv2
import numpy as np
from fastapi import FastAPI, UploadFile, File, Form, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from database import Base, engine, SessionLocal, Person, FaceTemplate, Camera, DetectionEvent, Alert
from model import extract_512d_embedding, analyze_frame_sync

DB_DIR = "enrolled_faces"
os.makedirs(DB_DIR, exist_ok=True)

# Automatically create PostgreSQL tables on startup
Base.metadata.create_all(bind=engine)

app = FastAPI(title="Intelligent Sentinel AI Backend (PostgreSQL)")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:4200"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/avatars", StaticFiles(directory=DB_DIR), name="avatars")


class CameraCreate(BaseModel):
    name: str
    location: str = "Home"
    zone: str = ""
    resolution: str = "1080p"


class AlertCreate(BaseModel):
    severity: str = "warning"
    title: str
    camera: str
    description: str
    recipient: str | None = None


def serialize_person(p: Person) -> dict:
    return {
        "id": p.person_id,
        "name": p.full_name,
        "role": p.role_type,
        "status": p.status,
        "dateLabel": f"Added: {p.created_at.strftime('%Y-%m-%d %I:%M %p') if p.created_at else 'Just now'}",
        "department": p.department,
        "avatar": p.avatar_url or "https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=120&h=120&fit=crop&crop=face",
        "phone": p.phone,
        "alertRecipient": p.alert_recipient,
    }


def serialize_camera(c: Camera) -> dict:
    return {
        "id": c.camera_id,
        "name": c.name,
        "location": c.location_group,
        "zone": c.zone_label or "",
        "resolution": c.resolution,
        "status": c.status_text,
        "online": c.is_online,
        "detectedSubject": "Perimeter Active",
    }


def serialize_alert(a: Alert) -> dict:
    return {
        "id": str(a.alert_id),
        "severity": a.severity,
        "title": a.title,
        "time": a.created_at.strftime("%I:%M %p") if a.created_at else "Just now",
        "camera": a.camera_label or "CAM 01",
        "description": a.description,
        "unread": a.is_unread,
    }


# ==================== 1. PEOPLE ENDPOINTS ====================
@app.get("/api/people")
def get_people():
    with SessionLocal() as db:
        rows = db.query(Person).order_by(Person.created_at.desc()).all()
        return [serialize_person(p) for p in rows]


@app.post("/api/enroll")
async def enroll_person(
    name: str = Form(...),
    person_id: str = Form(""),
    status: str = Form("Known"),
    department: str = Form("General Clearance"),
    phone: str = Form(""),
    alert_recipient: str = Form(""),
    file: UploadFile = File(...),
):
    pid = person_id.strip() or str(uuid.uuid4().int)[:5]
    safe_name = "".join(c for c in name if c.isalnum() or c in (" ", "_")).strip().replace(" ", "_")
    ext = os.path.splitext(file.filename or "face.jpg")[1] or ".jpg"
    saved_filename = f"{pid}__{safe_name}{ext}"
    saved_path = os.path.join(DB_DIR, saved_filename)

    with open(saved_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    # Extract 512D FaceNet vector and save into PostgreSQL pgvector
    embedding_vec = await asyncio.to_thread(extract_512d_embedding, saved_path)
    avatar_url = f"http://localhost:8000/avatars/{saved_filename}"

    with SessionLocal() as db:
        existing = db.query(Person).filter(Person.person_id == pid).first()
        if existing:
            existing.full_name = name.strip()
            existing.status = status
            existing.department = department
            existing.phone = phone.strip() or None
            existing.alert_recipient = alert_recipient.strip() or None
            existing.avatar_url = avatar_url
            person = existing
        else:
            person = Person(
                person_id=pid,
                full_name=name.strip(),
                role_type="Family" if status == "Family Member" else "Staff",
                status=status,
                department="Home Villa • Family" if status == "Family Member" else department,
                phone=phone.strip() or None,
                avatar_url=avatar_url,
                alert_recipient=alert_recipient.strip() or None,
            )
            db.add(person)

        template = FaceTemplate(
            person_id=pid,
            image_path=saved_path,
            embedding=embedding_vec,
        )
        db.add(template)
        db.commit()
        db.refresh(person)
        return serialize_person(person)


@app.delete("/api/people/{person_id}")
def delete_person(person_id: str):
    with SessionLocal() as db:
        person = db.query(Person).filter(Person.person_id == person_id).first()
        if not person:
            raise HTTPException(status_code=404, detail="Person not found")

        for fname in os.listdir(DB_DIR):
            if fname.startswith(f"{person_id}__"):
                os.remove(os.path.join(DB_DIR, fname))

        db.delete(person)
        db.commit()
        return {"deleted": person_id}


# ==================== 2. CAMERAS ENDPOINTS ====================
@app.get("/api/cameras")
def get_cameras():
    with SessionLocal() as db:
        rows = db.query(Camera).order_by(Camera.camera_id.asc()).all()
        return [serialize_camera(c) for c in rows]


@app.post("/api/cameras")
def add_camera(payload: CameraCreate):
    with SessionLocal() as db:
        count = db.query(Camera).count()
        cam_id = f"CAM {str(count + 1).zfill(2)}"
        while db.query(Camera).filter(Camera.camera_id == cam_id).first():
            count += 1
            cam_id = f"CAM {str(count + 1).zfill(2)}"

        cam = Camera(
            camera_id=cam_id,
            name=payload.name.strip(),
            location_group=payload.location,
            zone_label=payload.zone.strip() or f"{payload.location} Perimeter",
            resolution=payload.resolution,
            status_text="Live online",
            is_online=True,
        )
        db.add(cam)
        db.commit()
        db.refresh(cam)
        return serialize_camera(cam)


@app.delete("/api/cameras/{camera_id}")
def delete_camera(camera_id: str):
    with SessionLocal() as db:
        cam = db.query(Camera).filter(Camera.camera_id == camera_id).first()
        if not cam:
            raise HTTPException(status_code=404, detail="Camera not found")
        db.delete(cam)
        db.commit()
        return {"deleted": camera_id}


# ==================== 3. ALERTS ENDPOINTS ====================
@app.get("/api/alerts")
def get_alerts():
    with SessionLocal() as db:
        rows = db.query(Alert).order_by(Alert.created_at.desc()).limit(50).all()
        return [serialize_alert(a) for a in rows]


@app.post("/api/alerts")
def create_alert(payload: AlertCreate):
    with SessionLocal() as db:
        alert = Alert(
            severity=payload.severity,
            title=payload.title,
            camera_label=payload.camera,
            description=payload.description,
            recipient=payload.recipient,
            is_unread=True,
        )
        db.add(alert)
        db.commit()
        db.refresh(alert)
        return serialize_alert(alert)


@app.post("/api/alerts/mark-read")
def mark_all_alerts_read():
    with SessionLocal() as db:
        db.query(Alert).update({Alert.is_unread: False})
        db.commit()
        return {"status": "ok"}


# ==================== 4. LIVE SURVEILLANCE WEBSOCKET ====================
@app.websocket("/ws/surveillance")
async def surveillance_ws(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            raw_msg = await websocket.receive_text()
            camera_id = "CAM 01"

            # Support both JSON ({ frame, camera_id }) and plain Base64 data URLs
            if raw_msg.startswith("{"):
                parsed = json.loads(raw_msg)
                data_url = parsed.get("frame", "")
                camera_id = parsed.get("camera_id", "CAM 01")
            else:
                data_url = raw_msg

            if not data_url:
                await websocket.send_json({"detections": []})
                continue

            detections = await asyncio.to_thread(analyze_frame_sync, data_url)

            # Log detected sightings into PostgreSQL detection_events
            if detections:
                with SessionLocal() as db:
                    for det in detections:
                        ev = DetectionEvent(
                            person_id=det.get("person_id"),
                            camera_id=camera_id,
                            detected_label=det["label"],
                            detected_status=det["status"],
                            confidence_pct=det.get("confidence_num", 0.0),
                        )
                        db.add(ev)
                    db.commit()

            await websocket.send_json({"detections": detections})

    except WebSocketDisconnect:
        print("Angular Surveillance Client Disconnected")
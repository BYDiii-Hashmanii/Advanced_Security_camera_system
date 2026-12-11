import base64
import binascii
import os
from pathlib import Path
from threading import Lock

import cv2
import numpy as np
from sqlalchemy import select

from .database import FaceTemplate, Person, SessionLocal


MODEL_VERSION = 'Facenet512:tf:opencv:aligned:base'
MAX_IMAGE_BYTES = 5 * 1024 * 1024
# Starting values. Tune them against recordings from the actual deployment camera.
MATCH_DISTANCE = 0.30
MIN_IDENTITY_MARGIN = 0.05
inference_lock = Lock()


class FaceInputError(ValueError):
    pass


def decode_image(data: bytes) -> np.ndarray:
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise FaceInputError('Provide an image no larger than 5 MB.')
    try:
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    except cv2.error as exc:
        raise FaceInputError('The file could not be decoded as an image.') from exc
    if image is None or max(image.shape[:2]) > 4096:
        raise FaceInputError('Provide a valid image no larger than 4096 pixels on either side.')
    return image


def represent_faces(image: np.ndarray) -> list[dict]:
    weights = Path(os.getenv('DEEPFACE_HOME') or Path.home()) / '.deepface' / 'weights' / 'facenet512_weights.h5'
    if not weights.is_file():
        raise RuntimeError(f'Offline FaceNet512 weights are missing at {weights}.')

    # This app records the TensorFlow preprocessing and model configuration with each face template.
    os.environ['DEEPFACE_BACKEND_ENGINE'] = 'tensorflow'
    from deepface import DeepFace
    from deepface.modules.exceptions import FaceNotDetected

    with inference_lock:
        try:
            return DeepFace.represent(
                img_path=image, model_name='Facenet512', detector_backend='opencv',
                enforce_detection=True, align=True, normalization='base',
            )
        except FaceNotDetected:
            return []


def unit_vector(values: list[float]) -> np.ndarray:
    vector = np.asarray(values, dtype=np.float32)
    norm = np.linalg.norm(vector)
    if vector.shape != (512,) or not np.isfinite(norm) or norm == 0:
        raise FaceInputError('The image could not produce a valid face embedding.')
    return vector / norm


def extract_512d_embedding(image: np.ndarray) -> list[float]:
    faces = represent_faces(image)
    if len(faces) != 1:
        raise FaceInputError('The enrollment image must contain exactly one detectable face.')
    return unit_vector(faces[0]['embedding']).tolist()


def decode_frame(data_url: str) -> np.ndarray:
    try:
        data = base64.b64decode(data_url.rsplit(',', 1)[-1], validate=True)
    except binascii.Error as exc:
        raise FaceInputError('Invalid frame encoding.') from exc
    return decode_image(data)


def analyze_frame_sync(data_url: str) -> list[dict]:
    try:
        return analyze_image(decode_frame(data_url))
    except FaceInputError:
        return []


def make_face_thumbnail(image: np.ndarray, box: dict[str, int]) -> bytes | None:
    x, y, width, height = (box[key] for key in ('x', 'y', 'w', 'h'))
    if width <= 0 or height <= 0:
        return None
    margin = round(max(width, height) * 0.15)
    bottom = min(image.shape[0], y + height + margin)
    right = min(image.shape[1], x + width + margin)
    top, left = max(0, y - margin), max(0, x - margin)
    if bottom <= top or right <= left:
        return None
    crop = image[top:bottom, left:right]
    if max(crop.shape[:2]) > 256:
        scale = 256 / max(crop.shape[:2])
        crop = cv2.resize(crop, (max(1, round(crop.shape[1] * scale)), max(1, round(crop.shape[0] * scale))),
                          interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode('.jpg', crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return encoded.tobytes() if ok else None


def analyze_image(image: np.ndarray) -> list[dict]:
    faces = represent_faces(image)
    if not faces:
        return []

    with SessionLocal() as db:
        templates = db.execute(
            select(Person.person_id, Person.full_name, Person.status, FaceTemplate.embedding)
            .join(FaceTemplate).where(FaceTemplate.model_version == MODEL_VERSION, Person.status != 'Unknown')
        ).all()
    gallery = np.array([row.embedding for row in templates], dtype=np.float32).reshape(-1, 512)
    detections = []
    for face in faces:
        distances = np.clip(1 - gallery @ unit_vector(face['embedding']), 0, 2)
        ordered = np.argsort(distances)
        best = int(ordered[0]) if len(ordered) else None
        distance = float(distances[best]) if best is not None else None
        match = None
        if best is not None and distance <= MATCH_DISTANCE:
            candidate = templates[best]
            alternative = next((int(i) for i in ordered if templates[i].person_id != candidate.person_id), None)
            if alternative is None or float(distances[alternative]) - distance >= MIN_IDENTITY_MARGIN:
                match = candidate

        region = face['facial_area']
        detections.append({
            'box': {key: int(region[key]) for key in ('x', 'y', 'w', 'h')},
            'personId': match.person_id if match else None,
            'label': match.full_name if match else 'Unknown person',
            'status': match.status if match else 'Unknown',
            'distance': distance,
            'confidence': f'cosine distance {distance:.3f}' if distance is not None else 'No enrolled match',
        })
    return detections

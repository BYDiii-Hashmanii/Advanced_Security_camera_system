import logging
from dataclasses import dataclass, field
from threading import Event, Lock, Thread
from time import monotonic

import cv2
from sqlalchemy import select

from .api.surveillance import record_detections
from .database import CameraInput, SessionLocal
from .recognition import analyze_image


logger = logging.getLogger(__name__)


class DetectionWindow:
    def __init__(self):
        self.previous = set()
        self.recent = {}

    def confirm(self, detections, camera_label):
        timestamp = monotonic()
        self.recent = {key: seen for key, seen in self.recent.items() if timestamp - seen < 15}
        current = {(camera_label, item['personId']) for item in detections}
        confirmed = []
        for item in detections:
            key = camera_label, item['personId']
            if key in self.previous and key not in self.recent:
                self.recent[key] = timestamp
                confirmed.append(item)
        self.previous = current
        return confirmed


@dataclass
class CameraMonitor:
    camera_id: int
    index: int
    stopped: Event = field(default_factory=Event)
    frame: bytes | None = None
    frame_time: float = 0
    error: str | None = None
    thread: Thread | None = None

    def latest(self) -> bytes | None:
        return self.frame if monotonic() - self.frame_time < 5 else None

    def run(self):
        label = f'CAM {self.camera_id:02d}'
        while not self.stopped.is_set():
            capture = cv2.VideoCapture(self.index)
            try:
                if not capture.isOpened():
                    self.error = 'Camera unavailable'
                    self.stopped.wait(3)
                    continue
                window = DetectionWindow()
                while not self.stopped.is_set():
                    ok, image = capture.read()
                    if not ok:
                        self.error = 'Camera disconnected'
                        break
                    self.process(image, label, window)
                    self.stopped.wait(0.35)
            finally:
                capture.release()
            self.stopped.wait(2)

    def process(self, image, label, window):
        height, width = image.shape[:2]
        if max(width, height) > 1280:
            scale = 1280 / max(width, height)
            image = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))),
                               interpolation=cv2.INTER_AREA)
        else:
            image = image.copy()
        try:
            detections = analyze_image(image)
            events = window.confirm(detections, label)
            if events:
                record_detections(events, label, image)
            if self.error:
                self.error = None
            for item in detections:
                x, y, w, h = (item['box'][coordinate] for coordinate in ('x', 'y', 'w', 'h'))
                color = (0, 160, 240) if item['status'] == 'Unknown' else (255, 195, 79)
                cv2.rectangle(image, (x, y), (x + w, y + h), color, 2)
                cv2.putText(image, item['label'], (x, max(y - 5, 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)
        except Exception as exc:
            if self.error != 'Recognition unavailable':
                logger.warning('Recognition unavailable for %s: %s', label, exc)
            self.error = 'Recognition unavailable'
        ok, jpeg = cv2.imencode('.jpg', image)
        if ok:
            self.frame = jpeg.tobytes()
            self.frame_time = monotonic()


class MonitorRegistry:
    def __init__(self):
        self.workers: dict[int, CameraMonitor] = {}
        self.lock = Lock()

    def start_registered(self):
        with SessionLocal() as db:
            inputs = db.execute(select(CameraInput.camera_id, CameraInput.server_index)
                                .where(CameraInput.server_index.is_not(None))).all()
        for camera_id, index in inputs:
            self.start(camera_id, index)

    def start(self, camera_id: int, index: int):
        with self.lock:
            if camera_id in self.workers:
                return
            worker = CameraMonitor(camera_id, index)
            worker.thread = Thread(target=worker.run, name=f'sentinel-camera-{camera_id}', daemon=True)
            self.workers[camera_id] = worker
            worker.thread.start()

    def stop(self, camera_id: int):
        with self.lock:
            worker = self.workers.pop(camera_id, None)
        if worker:
            worker.stopped.set()
            if worker.thread:
                worker.thread.join(timeout=2)

    def stop_all(self):
        with self.lock:
            cameras = list(self.workers)
        for camera_id in cameras:
            self.stop(camera_id)

    def get(self, camera_id: int) -> CameraMonitor | None:
        with self.lock:
            return self.workers.get(camera_id)


monitors = MonitorRegistry()

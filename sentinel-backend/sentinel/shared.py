from pathlib import Path
import re
from fastapi import HTTPException

AVATAR_DIR = Path(__file__).resolve().parents[1] / 'enrolled_faces' / 'avatars'
PERSON_STATUSES = {'Known', 'Unknown', 'Family Member', 'Known But Restricted'}


def camera_number(label: str) -> int:
    if not re.fullmatch(r'CAM [0-9]{1,10}', label):
        raise HTTPException(422, 'Use a camera ID from the camera list.')
    number = int(label[4:])
    if not 1 <= number <= 2147483647:
        raise HTTPException(422, 'Use a camera ID from the camera list.')
    return number

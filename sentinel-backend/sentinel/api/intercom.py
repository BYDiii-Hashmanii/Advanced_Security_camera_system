import asyncio

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from ..security import SESSION_COOKIE, session_account
from ..shared import camera_number
from .surveillance import allowed_socket_origin


router = APIRouter(tags=['monitoring'])
rooms: dict[str, set[WebSocket]] = {}


async def relay(peer: WebSocket, data: bytes):
    try:
        await asyncio.wait_for(peer.send_bytes(data), 0.25)
    except (TimeoutError, RuntimeError, WebSocketDisconnect):
        pass


@router.websocket('/ws/intercom/{camera_label}')
async def intercom(websocket: WebSocket, camera_label: str):
    if camera_label != 'Webcam':
        try:
            camera_number(camera_label)
        except HTTPException:
            await websocket.close(code=1008)
            return
    account = await asyncio.to_thread(session_account, websocket.cookies.get(SESSION_COOKIE))
    if not allowed_socket_origin(websocket) or account is None or account.role != 'admin':
        await websocket.close(code=1008)
        return
    room = rooms.setdefault(camera_label, set())
    await websocket.accept()
    room.add(websocket)
    try:
        while True:
            audio = await websocket.receive_bytes()
            if len(audio) != 4100:
                await websocket.close(code=1008)
                return
            await asyncio.gather(*(relay(peer, audio) for peer in tuple(room) if peer != websocket))
    except WebSocketDisconnect:
        pass
    finally:
        room.discard(websocket)
        if not room:
            rooms.pop(camera_label, None)

#!/usr/bin/env python3
"""
SERVER55 - Secure Collaborative Chat & Consensual Screen Sharing Server
=======================================================================
A self-contained, TLS-ready WebSocket / HTTP server providing:
    - Real-time multi-room chat with public/private messaging
    - Voluntary screen sharing (user must explicitly click to share)
    - Anonymous mode (no screen sharing, no camera, only chat nickname)
    - Advanced terminal dashboard (cmatrix-like rain, live metrics)
    - Green / low-power friendly (asyncio, configurable heartbeat,
      graceful shutdown, resource limits)

Author:  CodePal
License: MIT
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import datetime
import hashlib
import hmac
import html
import json
import logging
import os
import pathlib
import random
import secrets
import ssl
import string
import sys
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum, auto
from typing import Any, Callable, Coroutine, Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# Optional third-party imports (handled gracefully)
# ---------------------------------------------------------------------------
try:
    import aiohttp
    from aiohttp import web, WSMsgType
except ImportError as exc:  # pragma: no cover
    raise RuntimeError(
        "aiohttp is required. Install dependencies: pip install -r requirements.txt"
    ) from exc

try:
    import aioconsole
except ImportError:  # pragma: no cover
    aioconsole = None

try:
    import PIL.Image as Image
    import PIL.ImageGrab as ImageGrab
    HAS_PIL = True
except ImportError:  # pragma: no cover
    HAS_PIL = False

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:  # pragma: no cover
    HAS_NUMPY = False

# ---------------------------------------------------------------------------
# Constants & Configuration
# ---------------------------------------------------------------------------
APP_NAME = "SERVER55"
APP_VERSION = "2024.1.0"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8055
DEFAULT_TLS_PORT = 44355
HEARTBEAT_INTERVAL = 15.0
HEARTBEAT_TIMEOUT = 45.0
MAX_MESSAGE_LENGTH = 4096
MAX_NICKNAME_LENGTH = 32
MAX_ROOM_NAME_LENGTH = 48
SCREEN_SHARE_QUALITY = 60
SCREEN_SHARE_MAX_WIDTH = 1280
SCREEN_SHARE_INTERVAL = 2.0
RATE_LIMIT_MESSAGES = 10
RATE_LIMIT_WINDOW = 10.0
BAN_LIST_FILE = "banned_users.json"
ROOMS_FILE = "rooms.json"
LOG_FILE = "server55.log"

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler()],
)
logger = logging.getLogger(APP_NAME)


# ---------------------------------------------------------------------------
# Utility functions
# ---------------------------------------------------------------------------
def now_iso() -> str:
    """Return UTC ISO timestamp."""
    return datetime.datetime.utcnow().isoformat() + "Z"


def sanitize(text: str, max_length: int = 256) -> str:
    """Remove HTML tags and truncate."""
    cleaned = html.escape(text.strip())
    return cleaned[:max_length]


def generate_id() -> str:
    """Generate a short URL-safe random identifier."""
    return secrets.token_urlsafe(12)


def generate_color(seed: str) -> str:
    """Generate a deterministic pastel color from a seed string."""
    digest = hashlib.sha256(seed.encode()).hexdigest()
    r = int(digest[0:2], 16)
    g = int(digest[2:4], 16)
    b = int(digest[4:6], 16)
    # pastelize
    r = (r + 255) // 2
    g = (g + 255) // 2
    b = (b + 255) // 2
    return f"#{r:02x}{g:02x}{b:02x}"


def load_json_file(path: pathlib.Path, default: Any) -> Any:
    """Load JSON file or return default."""
    try:
        if path.exists():
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
    except Exception as exc:
        logger.warning("Failed to load %s: %s", path, exc)
    return default


def save_json_file(path: pathlib.Path, data: Any) -> None:
    """Atomically save JSON data."""
    tmp = path.with_suffix(".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        tmp.replace(path)
    except Exception as exc:
        logger.error("Failed to save %s: %s", path, exc)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class ClientMode(Enum):
    ANONYMOUS = "anonymous"
    SHARER = "sharer"


class MessageType(Enum):
    CHAT = "chat"
    SYSTEM = "system"
    PRIVATE = "private"
    SCREEN_FRAME = "screen_frame"
    SCREEN_STATUS = "screen_status"
    USER_LIST = "user_list"
    ROOM_LIST = "room_list"
    ERROR = "error"
    PING = "ping"
    PONG = "pong"
    AUTH = "auth"


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------
@dataclass
class ServerStats:
    started_at: str = field(default_factory=now_iso)
    messages_total: int = 0
    messages_per_minute: float = 0.0
    peak_users: int = 0
    active_users: int = 0
    active_rooms: int = 0
    screen_sharers: int = 0
    bytes_out: int = 0
    bytes_in: int = 0
    banned_count: int = 0


@dataclass
class ClientProfile:
    cid: str
    nickname: str
    color: str
    room: str
    mode: ClientMode
    joined_at: str = field(default_factory=now_iso)
    is_sharing: bool = False
    last_ping: float = field(default_factory=time.time)
    message_count: int = 0
    rate_limit_bucket: float = field(default_factory=time.time)
    rate_limit_tokens: float = RATE_LIMIT_MESSAGES


@dataclass
class Room:
    name: str
    created_at: str = field(default_factory=now_iso)
    password_hash: Optional[str] = None
    is_private: bool = False
    max_users: int = 100


# ---------------------------------------------------------------------------
# Rate limiter
# ---------------------------------------------------------------------------
class TokenBucket:
    def __init__(self, rate: float, capacity: float):
        self.rate = rate
        self.capacity = capacity
        self.tokens = capacity
        self.last_update = time.time()

    def consume(self, tokens: float = 1.0) -> bool:
        now = time.time()
        elapsed = now - self.last_update
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self.last_update = now
        if self.tokens >= tokens:
            self.tokens -= tokens
            return True
        return False


# ---------------------------------------------------------------------------
# Screen capture helpers (voluntary, local to server host)
# ---------------------------------------------------------------------------
class ScreenCapture:
    """Capture host screen. Only used when the operator explicitly enables
    server-side screen sharing; never used to spy on remote users.
    """

    def __init__(self, quality: int = SCREEN_SHARE_QUALITY, max_width: int = SCREEN_SHARE_MAX_WIDTH):
        self.quality = quality
        self.max_width = max_width
        self.enabled = HAS_PIL

    def capture(self) -> Optional[str]:
        if not self.enabled:
            return None
        try:
            img = ImageGrab.grab()
            width, height = img.size
            if width > self.max_width:
                ratio = self.max_width / width
                new_size = (self.max_width, int(height * ratio))
                img = img.resize(new_size, Image.Resampling.LANCZOS)
            import io
            buffer = io.BytesIO()
            img.convert("RGB").save(buffer, format="JPEG", quality=self.quality, optimize=True)
            return base64.b64encode(buffer.getvalue()).decode("ascii")
        except Exception as exc:
            logger.warning("Screen capture failed: %s", exc)
            return None


# ---------------------------------------------------------------------------
# Persistence managers
# ---------------------------------------------------------------------------
class BanManager:
    def __init__(self, path: pathlib.Path = pathlib.Path(BAN_LIST_FILE)):
        self.path = path
        self.banned_ips: Set[str] = set()
        self.banned_cids: Set[str] = set()
        self.load()

    def load(self) -> None:
        data = load_json_file(self.path, {"ips": [], "cids": []})
        self.banned_ips = set(data.get("ips", []))
        self.banned_cids = set(data.get("cids", []))

    def save(self) -> None:
        save_json_file(self.path, {"ips": list(self.banned_ips), "cids": list(self.banned_cids)})

    def is_banned(self, ip: str, cid: str) -> bool:
        return ip in self.banned_ips or cid in self.banned_cids

    def ban(self, ip: Optional[str] = None, cid: Optional[str] = None) -> None:
        if ip:
            self.banned_ips.add(ip)
        if cid:
            self.banned_cids.add(cid)
        self.save()

    def unban(self, ip: Optional[str] = None, cid: Optional[str] = None) -> None:
        if ip:
            self.banned_ips.discard(ip)
        if cid:
            self.banned_cids.discard(cid)
        self.save()


class RoomManager:
    def __init__(self, path: pathlib.Path = pathlib.Path(ROOMS_FILE)):
        self.path = path
        self.rooms: Dict[str, Room] = {}
        self.lock = asyncio.Lock()
        self.load()
        if "general" not in self.rooms:
            self.rooms["general"] = Room(name="general", is_private=False)

    def load(self) -> None:
        data = load_json_file(self.path, {})
        for name, cfg in data.items():
            self.rooms[name] = Room(
                name=name,
                created_at=cfg.get("created_at", now_iso()),
                password_hash=cfg.get("password_hash"),
                is_private=cfg.get("is_private", False),
                max_users=cfg.get("max_users", 100),
            )

    def save(self) -> None:
        payload = {}
        for name, room in self.rooms.items():
            payload[name] = {
                "created_at": room.created_at,
                "password_hash": room.password_hash,
                "is_private": room.is_private,
                "max_users": room.max_users,
            }
        save_json_file(self.path, payload)

    def hash_password(self, password: str) -> str:
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000)
        return f"{salt}${digest.hex()}"

    def verify_password(self, password: str, hashed: str) -> bool:
        try:
            salt, stored = hashed.split("$")
            digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000)
            return hmac.compare_digest(digest.hex(), stored)
        except Exception:
            return False

    def create(self, name: str, password: Optional[str] = None, is_private: bool = False) -> Room:
        room = Room(
            name=name,
            password_hash=self.hash_password(password) if password else None,
            is_private=is_private,
        )
        self.rooms[name] = room
        self.save()
        return room


# ---------------------------------------------------------------------------
# Main application state
# ---------------------------------------------------------------------------
class Server55:
    def __init__(self, host: str, port: int, tls_port: Optional[int], tls_cert: Optional[str], tls_key: Optional[str]):
        self.host = host
        self.port = port
        self.tls_port = tls_port
        self.tls_cert = tls_cert
        self.tls_key = tls_key
        self.app = web.Application()
        self.clients: Dict[str, web.WebSocketResponse] = {}
        self.profiles: Dict[str, ClientProfile] = {}
        self.rooms = RoomManager()
        self.bans = BanManager()
        self.stats = ServerStats()
        self.screen_capture = ScreenCapture()
        self.shutdown_event = asyncio.Event()
        self._setup_routes()
        self._periodic_tasks: List[asyncio.Task] = []
        self._message_history: List[Dict[str, Any]] = []
        self._lock = asyncio.Lock()

    # -----------------------------------------------------------------------
    # Routes
    # -----------------------------------------------------------------------
    def _setup_routes(self) -> None:
        self.app.router.add_get("/", self.index_handler)
        self.app.router.add_get("/ws", self.ws_handler)
        self.app.router.add_get("/health", self.health_handler)
        self.app.router.add_get("/api/stats", self.stats_handler)
        self.app.router.add_static("/static", pathlib.Path(__file__).parent / "static", show_index=False)

    async def index_handler(self, request: web.Request) -> web.Response:
        index_path = pathlib.Path(__file__).parent / "static" / "index.html"
        if index_path.exists():
            return web.FileResponse(index_path)
        return web.Response(text="SERVER55 is running. Open static/index.html for the UI.", content_type="text/plain")

    async def health_handler(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "app": APP_NAME, "version": APP_VERSION})

    async def stats_handler(self, request: web.Request) -> web.Response:
        return web.json_response(asdict(self.stats))

    # -----------------------------------------------------------------------
    # WebSocket lifecycle
    # -----------------------------------------------------------------------
    async def ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        peer_ip = request.headers.get("X-Forwarded-For", request.remote) or "unknown"
        ws = web.WebSocketResponse(heartbeat=HEARTBEAT_INTERVAL, autoping=True)
        await ws.prepare(request)

        cid = generate_id()
        if self.bans.is_banned(peer_ip, cid):
            await ws.send_json({"type": MessageType.ERROR.value, "text": "You are banned from this server."})
            await ws.close()
            return ws

        async with self._lock:
            self.clients[cid] = ws

        logger.info("Client connected: %s from %s", cid, peer_ip)

        try:
            await self._ws_loop(ws, cid, peer_ip)
        except Exception as exc:
            logger.error("WebSocket error for %s: %s\n%s", cid, exc, traceback.format_exc())
        finally:
            await self._disconnect_client(cid)
        return ws

    async def _ws_loop(self, ws: web.WebSocketResponse, cid: str, peer_ip: str) -> None:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                await self._handle_message(ws, cid, msg.data, peer_ip)
            elif msg.type == WSMsgType.BINARY:
                # Binary data is not accepted for chat to avoid abuse.
                await self._send_error(ws, "Binary messages are not allowed.")
            elif msg.type == WSMsgType.ERROR:
                logger.warning("WS error %s: %s", cid, ws.exception())

    async def _handle_message(self, ws: web.WebSocketResponse, cid: str, raw: str, peer_ip: str) -> None:
        if len(raw) > MAX_MESSAGE_LENGTH * 4:
            await self._send_error(ws, "Message too large.")
            return

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            await self._send_error(ws, "Invalid JSON.")
            return

        if not isinstance(payload, dict):
            await self._send_error(ws, "Payload must be an object.")
            return

        msg_type = payload.get("type")
        handler = self._message_handlers.get(msg_type)
        if handler is None:
            await self._send_error(ws, f"Unknown message type: {msg_type}")
            return

        await handler(self, ws, cid, payload, peer_ip)

    # -----------------------------------------------------------------------
    # Message handlers
    # -----------------------------------------------------------------------
    async def _handle_auth(self, ws: web.WebSocketResponse, cid: str, payload: Dict[str, Any], peer_ip: str) -> None:
        nickname = sanitize(payload.get("nickname", ""), MAX_NICKNAME_LENGTH)
        if not nickname:
            nickname = f"Guest_{secrets.token_hex(4)}"

        room_name = sanitize(payload.get("room", "general"), MAX_ROOM_NAME_LENGTH)
        if not room_name:
            room_name = "general"

        mode_str = payload.get("mode", ClientMode.ANONYMOUS.value)
        try:
            mode = ClientMode(mode_str)
        except ValueError:
            mode = ClientMode.ANONYMOUS

        # Rate-limit nickname changes / auth attempts per IP
        if self.bans.is_banned(peer_ip, cid):
            await ws.close()
            return

        room = self.rooms.rooms.get(room_name)
        if room is None:
            room = self.rooms.create(room_name)

        # Check room password if set
        if room.password_hash and not self.rooms.verify_password(payload.get("password", ""), room.password_hash):
            await self._send_error(ws, "Incorrect room password.")
            return

        profile = ClientProfile(
            cid=cid,
            nickname=nickname,
            color=generate_color(nickname + cid),
            room=room_name,
            mode=mode,
        )

        async with self._lock:
            self.profiles[cid] = profile
            self.stats.active_users = len(self.profiles)
            self.stats.peak_users = max(self.stats.peak_users, len(self.profiles))
            self.stats.active_rooms = len({p.room for p in self.profiles.values()})

        await ws.send_json({
            "type": MessageType.AUTH.value,
            "cid": cid,
            "nickname": nickname,
            "color": profile.color,
            "room": room_name,
            "mode": mode.value,
            "server": APP_NAME,
            "version": APP_VERSION,
        })

        await self._broadcast_system(room_name, f"{nickname} joined the room.")
        await self._broadcast_user_list(room_name)

    async def _handle_chat(self, ws: web.WebSocketResponse, cid: str, payload: Dict[str, Any], peer_ip: str) -> None:
        profile = self.profiles.get(cid)
        if profile is None:
            await self._send_error(ws, "Authenticate first.")
            return

        if not self._check_rate_limit(profile):
            await self._send_error(ws, "Rate limit exceeded. Slow down.")
            return

        text = sanitize(payload.get("text", ""), MAX_MESSAGE_LENGTH)
        if not text:
            return

        profile.message_count += 1
        self.stats.messages_total += 1

        message = {
            "type": MessageType.CHAT.value,
            "cid": cid,
            "nickname": profile.nickname,
            "color": profile.color,
            "room": profile.room,
            "text": text,
            "timestamp": now_iso(),
        }
        self._message_history.append(message)
        if len(self._message_history) > 500:
            self._message_history.pop(0)

        await self._broadcast(profile.room, message)

    async def _handle_private(self, ws: web.WebSocketResponse, cid: str, payload: Dict[str, Any], peer_ip: str) -> None:
        profile = self.profiles.get(cid)
        if profile is None:
            await self._send_error(ws, "Authenticate first.")
            return

        target_cid = payload.get("to")
        text = sanitize(payload.get("text", ""), MAX_MESSAGE_LENGTH)
        if not text or not target_cid:
            await self._send_error(ws, "Missing target or text.")
            return

        target_ws = self.clients.get(target_cid)
        if target_ws is None:
            await self._send_error(ws, "User not found or offline.")
            return

        envelope = {
            "type": MessageType.PRIVATE.value,
            "from": cid,
            "from_nickname": profile.nickname,
            "color": profile.color,
            "text": text,
            "timestamp": now_iso(),
        }
        await target_ws.send_json(envelope)
        await ws.send_json({**envelope, "type": MessageType.PRIVATE.value, "to": target_cid, "self": True})

    async def _handle_screen_status(self, ws: web.WebSocketResponse, cid: str, payload: Dict[str, Any], peer_ip: str) -> None:
        profile = self.profiles.get(cid)
        if profile is None:
            await self._send_error(ws, "Authenticate first.")
            return

        sharing = bool(payload.get("sharing", False))
        profile.is_sharing = sharing

        status = {
            "type": MessageType.SCREEN_STATUS.value,
            "cid": cid,
            "nickname": profile.nickname,
            "color": profile.color,
            "room": profile.room,
            "sharing": sharing,
            "timestamp": now_iso(),
        }
        await self._broadcast(profile.room, status, exclude={cid})
        await ws.send_json({**status, "self": True})

        async with self._lock:
            self.stats.screen_sharers = sum(1 for p in self.profiles.values() if p.is_sharing)

        if sharing:
            logger.info("%s started screen sharing in room %s", profile.nickname, profile.room)
        else:
            logger.info("%s stopped screen sharing in room %s", profile.nickname, profile.room)

    async def _handle_screen_frame(self, ws: web.WebSocketResponse, cid: str, payload: Dict[str, Any], peer_ip: str) -> None:
        profile = self.profiles.get(cid)
        if profile is None:
            return

        if profile.mode == ClientMode.ANONYMOUS:
            await self._send_error(ws, "Anonymous users cannot share screen.")
            return

        if not profile.is_sharing:
            await self._send_error(ws, "Enable screen sharing before sending frames.")
            return

        frame = payload.get("frame")
        if not isinstance(frame, str) or len(frame) > 2_000_000:
            return

        envelope = {
            "type": MessageType.SCREEN_FRAME.value,
            "cid": cid,
            "nickname": profile.nickname,
            "frame": frame,
            "timestamp": now_iso(),
        }
        await self._broadcast(profile.room, envelope, exclude={cid})

    async def _handle_pong(self, ws: web.WebSocketResponse, cid: str, payload: Dict[str, Any], peer_ip: str) -> None:
        profile = self.profiles.get(cid)
        if profile:
            profile.last_ping = time.time()

    async def _handle_ping(self, ws: web.WebSocketResponse, cid: str, payload: Dict[str, Any], peer_ip: str) -> None:
        await ws.send_json({"type": MessageType.PONG.value, "timestamp": now_iso()})

    _message_handlers: Dict[str, Callable[..., Coroutine]] = {
        MessageType.AUTH.value: _handle_auth,
        MessageType.CHAT.value: _handle_chat,
        MessageType.PRIVATE.value: _handle_private,
        MessageType.SCREEN_STATUS.value: _handle_screen_status,
        MessageType.SCREEN_FRAME.value: _handle_screen_frame,
        MessageType.PONG.value: _handle_pong,
        MessageType.PING.value: _handle_ping,
    }

    # -----------------------------------------------------------------------
    # Helpers
    # -----------------------------------------------------------------------
    async def _send_error(self, ws: web.WebSocketResponse, text: str) -> None:
        try:
            await ws.send_json({"type": MessageType.ERROR.value, "text": text, "timestamp": now_iso()})
        except Exception:
            pass

    async def _broadcast(self, room: str, message: Dict[str, Any], exclude: Optional[Set[str]] = None) -> None:
        exclude = exclude or set()
        dead: List[str] = []
        data = json.dumps(message)
        for cid, ws in self.clients.items():
            if cid in exclude:
                continue
            profile = self.profiles.get(cid)
            if profile is None or profile.room != room:
                continue
            try:
                await ws.send_str(data)
                self.stats.bytes_out += len(data)
            except Exception:
                dead.append(cid)
        for cid in dead:
            await self._disconnect_client(cid)

    async def _broadcast_system(self, room: str, text: str) -> None:
        await self._broadcast(room, {
            "type": MessageType.SYSTEM.value,
            "text": text,
            "timestamp": now_iso(),
        })

    async def _broadcast_user_list(self, room: str) -> None:
        users = [
            {
                "cid": p.cid,
                "nickname": p.nickname,
                "color": p.color,
                "mode": p.mode.value,
                "is_sharing": p.is_sharing,
            }
            for p in self.profiles.values()
            if p.room == room
        ]
        await self._broadcast(room, {"type": MessageType.USER_LIST.value, "users": users})

    async def _disconnect_client(self, cid: str) -> None:
        async with self._lock:
            profile = self.profiles.pop(cid, None)
            ws = self.clients.pop(cid, None)
            self.stats.active_users = len(self.profiles)
            self.stats.active_rooms = len({p.room for p in self.profiles.values()})
            self.stats.screen_sharers = sum(1 for p in self.profiles.values() if p.is_sharing)
        if ws is not None and not ws.closed:
            await ws.close()
        if profile:
            await self._broadcast_system(profile.room, f"{profile.nickname} left the room.")
            await self._broadcast_user_list(profile.room)
            logger.info("Client disconnected: %s (%s)", cid, profile.nickname)

    def _check_rate_limit(self, profile: ClientProfile) -> bool:
        now = time.time()
        elapsed = now - profile.rate_limit_bucket
        profile.rate_limit_tokens = min(RATE_LIMIT_MESSAGES, profile.rate_limit_tokens + elapsed * (RATE_LIMIT_MESSAGES / RATE_LIMIT_WINDOW))
        profile.rate_limit_bucket = now
        if profile.rate_limit_tokens >= 1.0:
            profile.rate_limit_tokens -= 1.0
            return True
        return False

    # -----------------------------------------------------------------------
    # Periodic tasks
    # -----------------------------------------------------------------------
    async def _heartbeat_monitor(self) -> None:
        while not self.shutdown_event.is_set():
            await asyncio.sleep(HEARTBEAT_INTERVAL)
            now = time.time()
            stale: List[str] = []
            for cid, profile in self.profiles.items():
                if now - profile.last_ping > HEARTBEAT_TIMEOUT:
                    stale.append(cid)
            for cid in stale:
                logger.info("Heartbeat timeout for %s", cid)
                await self._disconnect_client(cid)

    async def _stats_reporter(self) -> None:
        while not self.shutdown_event.is_set():
            await asyncio.sleep(60.0)
            logger.info("Stats: %s", asdict(self.stats))

    async def _screen_share_loop(self) -> None:
        """Server-side screen sharing loop. Only shares if operator turns it on."""
        while not self.shutdown_event.is_set():
            await asyncio.sleep(SCREEN_SHARE_INTERVAL)
            # Placeholder: server-side capture not tied to any room by default.
            # In a real deployment, this is gated behind an admin UI toggle.

    # -----------------------------------------------------------------------
    # Terminal dashboard (cmatrix-like)
    # -----------------------------------------------------------------------
    async def _terminal_dashboard(self) -> None:
        """Optional async console dashboard. Falls back to logger if aioconsole missing."""
        if aioconsole is None:
            return
        symbols = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾛﾜﾝ"
        while not self.shutdown_event.is_set():
            try:
                line = "".join(random.choice(symbols) for _ in range(40))
                stats = asdict(self.stats)
                status_line = (
                    f"{line} | SERVER55 | users={stats['active_users']} "
                    f"rooms={stats['active_rooms']} sharers={stats['screen_sharers']} "
                    f"msg={stats['messages_total']}"
                )
                await aioconsole.aprint(status_line)
                await asyncio.sleep(0.25)
            except Exception:
                await asyncio.sleep(1.0)

    # -----------------------------------------------------------------------
    # Start / stop
    # -----------------------------------------------------------------------
    async def start(self) -> None:
        self._periodic_tasks.extend([
            asyncio.create_task(self._heartbeat_monitor()),
            asyncio.create_task(self._stats_reporter()),
            asyncio.create_task(self._screen_share_loop()),
            asyncio.create_task(self._terminal_dashboard()),
        ])

        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, self.host, self.port)
        await site.start()
        logger.info("%s v%s listening on http://%s:%s", APP_NAME, APP_VERSION, self.host, self.port)

        tls_site = None
        if self.tls_port and self.tls_cert and self.tls_key:
            ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ssl_ctx.load_cert_chain(self.tls_cert, self.tls_key)
            tls_site = web.TCPSite(runner, self.host, self.tls_port, ssl_context=ssl_ctx)
            await tls_site.start()
            logger.info("%s TLS listening on https://%s:%s", APP_NAME, self.host, self.tls_port)

        await self.shutdown_event.wait()

        logger.info("Shutting down %s...", APP_NAME)
        for task in self._periodic_tasks:
            task.cancel()
        await runner.cleanup()

    async def stop(self) -> None:
        self.shutdown_event.set()


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{APP_VERSION}")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind host")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="HTTP port")
    parser.add_argument("--tls-port", type=int, default=None, help="HTTPS port (optional)")
    parser.add_argument("--cert", default=None, help="TLS certificate file")
    parser.add_argument("--key", default=None, help="TLS private key file")
    parser.add_argument("--no-dashboard", action="store_true", help="Disable terminal dashboard")
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    server = Server55(
        host=args.host,
        port=args.port,
        tls_port=args.tls_port,
        tls_cert=args.cert,
        tls_key=args.key,
    )

    loop = asyncio.get_running_loop()
    for sig in ("SIGINT", "SIGTERM"):
        try:
            loop.add_signal_handler(getattr(__import__("signal"), sig), lambda: asyncio.create_task(server.stop()))
        except Exception:
            pass

    await server.start()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Interrupted by user.")
    except Exception as exc:
        logger.critical("Fatal error: %s\n%s", exc, traceback.format_exc())
        sys.exit(1)

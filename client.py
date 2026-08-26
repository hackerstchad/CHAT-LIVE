#!/usr/bin/env python3
"""
SERVER55 - Client de chat et partage d'écran volontaire
Partage d'écran contrôlé explicitement par l'utilisateur.
"""

import asyncio
import base64
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext, simpledialog, messagebox, font as tkfont
from pathlib import Path

import aiohttp

# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8055
RECONNECT_DELAY = 3
SCREEN_SHARE_QUALITY = 30
SCREEN_SHARE_INTERVAL = 0.8

THEME_BG = "#0d1117"
THEME_FG = "#c9d1d9"
THEME_ACCENT = "#2ea043"
THEME_ACCENT_HOVER = "#3fb950"
THEME_PANEL = "#161b22"
THEME_BORDER = "#30363d"
THEME_INPUT = "#21262d"
THEME_ERROR = "#f85149"
THEME_WARN = "#d29922"

# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

def resource_path(rel: str) -> Path:
    """Chemin absolu relatif au répertoire du script."""
    try:
        base = Path(__file__).resolve().parent
    except Exception:
        base = Path.cwd()
    return base / rel


def timestamp() -> str:
    return time.strftime("%H:%M:%S")


def truncate(text: str, length: int = 120) -> str:
    if len(text) <= length:
        return text
    return text[:length - 3] + "..."


# -----------------------------------------------------------------------------
# Capture d'écran volontaire
# -----------------------------------------------------------------------------

class ScreenSharer:
    """
    Capture l'écran uniquement lorsque l'utilisateur active explicitement
    le partage. Aucune capture n'est effectuée en arrière-plan sans consentement.
    """

    def __init__(self, enabled: bool = False):
        self.enabled = enabled
        self.last_frame: bytes = b""
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._callback = None
        self._pil_available = False
        self._mss_available = False
        try:
            from PIL import Image
            self.Image = Image
            self._pil_available = True
        except Exception:
            self.Image = None
        try:
            import mss
            self.mss = mss
            self._mss_available = True
        except Exception:
            self.mss = None

    def set_callback(self, callback):
        self._callback = callback

    def start(self):
        if not self.enabled:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)

    def _capture(self) -> bytes:
        if not self._pil_available:
            return b""
        try:
            if self._mss_available:
                with self.mss.mss() as sct:
                    monitor = sct.monitors[0]
                    img = sct.grab(monitor)
                    frame = self.Image.frombytes("RGB", img.size, img.bgra, "raw", "BGRX")
            else:
                frame = self.ImageGrab.grab()
            frame.thumbnail((640, 360))
            from io import BytesIO
            buf = BytesIO()
            frame.save(buf, format="JPEG", quality=SCREEN_SHARE_QUALITY, optimize=True)
            return buf.getvalue()
        except Exception as exc:
            print("[capture] erreur:", exc)
            return b""

    def _worker(self):
        while not self._stop.is_set():
            if not self.enabled:
                time.sleep(0.5)
                continue
            data = self._capture()
            if data:
                with self.lock:
                    self.last_frame = data
                if self._callback:
                    try:
                        self._callback(base64.b64encode(data).decode("utf-8"))
                    except Exception:
                        pass
            time.sleep(SCREEN_SHARE_INTERVAL)


# -----------------------------------------------------------------------------
# Client WebSocket
# -----------------------------------------------------------------------------

class ChatClient:
    def __init__(self, host: str, port: int, username: str, room: str):
        self.host = host
        self.port = port
        self.username = username
        self.room = room
        self.ws = None
        self.session: aiohttp.ClientSession | None = None
        self.connected = False
        self._reconnect = True
        self._loop: asyncio.AbstractEventLoop | None = None
        self.on_message = None
        self.on_status = None
        self.on_participants = None
        self.on_screen = None
        self.on_system = None

    async def _connect(self):
        uri = f"http://{self.host}:{self.port}/ws/{self.room}"
        if self.session is None:
            self.session = aiohttp.ClientSession()
        try:
            self.ws = await self.session.ws_connect(uri)
            await self.ws.send_json({"type": "join", "username": self.username})
            self.connected = True
            self._emit_status("connecté")
            async for msg in self.ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    self._handle(msg.json())
                elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    break
        except Exception as exc:
            self._emit_status(f"déconnecté ({exc})")
        finally:
            self.connected = False
            self._emit_status("déconnecté")
            if self.ws:
                await self.ws.close()

    def _handle(self, data: dict):
        kind = data.get("type")
        if kind == "chat":
            if self.on_message:
                self.on_message(data)
        elif kind == "system":
            if self.on_system:
                self.on_system(data)
        elif kind == "status":
            if self.on_status:
                self.on_status(data.get("message", ""))
        elif kind == "participants":
            if self.on_participants:
                self.on_participants(data.get("list", []))
        elif kind == "screen":
            if self.on_screen:
                self.on_screen(data)

    def _emit_status(self, message: str):
        if self.on_status:
            try:
                self.on_status(message)
            except Exception:
                pass

    async def send_chat(self, text: str):
        if self.ws and self.connected:
            await self.ws.send_json({"type": "chat", "text": text})

    async def send_screen(self, b64_image: str):
        if self.ws and self.connected:
            await self.ws.send_json({"type": "screen", "image": b64_image})

    async def send_typing(self, is_typing: bool):
        if self.ws and self.connected:
            await self.ws.send_json({"type": "typing", "typing": is_typing})

    async def run(self):
        self._loop = asyncio.get_running_loop()
        while self._reconnect:
            await self._connect()
            if self._reconnect:
                self._emit_status(f"reconnexion dans {RECONNECT_DELAY}s...")
                await asyncio.sleep(RECONNECT_DELAY)

    def stop(self):
        self._reconnect = False
        if self._loop:
            asyncio.run_coroutine_threadsafe(self._disconnect(), self._loop)

    async def _disconnect(self):
        if self.ws:
            await self.ws.close()
        if self.session:
            await self.session.close()


# -----------------------------------------------------------------------------
# Interface graphique
# -----------------------------------------------------------------------------

class Server55UI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("SERVER55 - Client")
        self.root.configure(bg=THEME_BG)
        self.root.geometry("1400x900")
        self.root.minsize(1100, 700)

        self.username = "Anonyme"
        self.room = "general"
        self.host = DEFAULT_HOST
        self.port = DEFAULT_PORT
        self.client: ChatClient | None = None
        self.screen_sharer = ScreenSharer(enabled=False)
        self.screen_sharer.set_callback(self._on_local_screen)
        self.message_queue: queue.Queue = queue.Queue()
        self.participants: list[str] = []
        self.screen_frames: dict[str, tk.Label] = {}
        self.typing_labels: dict[str, tk.Label] = {}
        self._setup_styles()
        self._build_ui()
        self._ask_credentials()
        self._start_client()
        self._poll_queue()

    def _setup_styles(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TFrame", background=THEME_BG)
        style.configure("TLabel", background=THEME_BG, foreground=THEME_FG, font=("Segoe UI", 10))
        style.configure("TButton", background=THEME_ACCENT, foreground="white", font=("Segoe UI", 10, "bold"))
        style.map("TButton", background=[("active", THEME_ACCENT_HOVER)])
        style.configure("TEntry", fieldbackground=THEME_INPUT, foreground=THEME_FG, insertcolor=THEME_FG)
        style.configure("TNotebook", background=THEME_BG, tabmargins=[2, 5, 2, 0])
        style.configure("TNotebook.Tab", background=THEME_PANEL, foreground=THEME_FG, padding=[10, 4])
        style.map("TNotebook.Tab", background=[("selected", THEME_ACCENT)])

    def _build_ui(self):
        # Barre supérieure
        self.top_frame = tk.Frame(self.root, bg=THEME_PANEL, height=50)
        self.top_frame.pack(side=tk.TOP, fill=tk.X, padx=0, pady=0)
        self.title_label = tk.Label(
            self.top_frame,
            text="SERVER55",
            bg=THEME_PANEL,
            fg=THEME_ACCENT,
            font=("Segoe UI", 16, "bold"),
        )
        self.title_label.pack(side=tk.LEFT, padx=15, pady=8)
        self.status_label = tk.Label(
            self.top_frame,
            text="Connexion...",
            bg=THEME_PANEL,
            fg=THEME_WARN,
            font=("Segoe UI", 10),
        )
        self.status_label.pack(side=tk.LEFT, padx=10, pady=12)
        self.screen_btn = tk.Button(
            self.top_frame,
            text="▢ Partager mon écran",
            bg=THEME_INPUT,
            fg=THEME_FG,
            activebackground=THEME_ACCENT,
            activeforeground="white",
            relief=tk.FLAT,
            font=("Segoe UI", 10, "bold"),
            command=self._toggle_screen_share,
        )
        self.screen_btn.pack(side=tk.RIGHT, padx=15, pady=8)

        # Panneau principal
        self.main_frame = tk.Frame(self.root, bg=THEME_BG)
        self.main_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=10, pady=10)

        # Zone de chat
        self.chat_frame = tk.Frame(self.main_frame, bg=THEME_BG)
        self.chat_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.chat_area = scrolledtext.ScrolledText(
            self.chat_frame,
            wrap=tk.WORD,
            bg=THEME_PANEL,
            fg=THEME_FG,
            insertbackground=THEME_FG,
            font=("Consolas", 11),
            state=tk.DISABLED,
            relief=tk.FLAT,
            padx=10,
            pady=10,
        )
        self.chat_area.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.chat_area.tag_config("system", foreground=THEME_WARN)
        self.chat_area.tag_config("self", foreground=THEME_ACCENT)
        self.chat_area.tag_config("other", foreground=THEME_FG)
        self.chat_area.tag_config("private", foreground="#a371f7")
        self.chat_area.tag_config("time", foreground="#8b949e")

        # Saisie
        self.input_frame = tk.Frame(self.chat_frame, bg=THEME_BG)
        self.input_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=5, pady=5)
        self.msg_entry = tk.Entry(
            self.input_frame,
            bg=THEME_INPUT,
            fg=THEME_FG,
            insertbackground=THEME_FG,
            relief=tk.FLAT,
            font=("Segoe UI", 11),
        )
        self.msg_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5, pady=5, ipady=6)
        self.msg_entry.bind("<Return>", self._send_message)
        self.msg_entry.bind("<KeyRelease>", self._on_typing)
        self.send_btn = tk.Button(
            self.input_frame,
            text="Envoyer",
            bg=THEME_ACCENT,
            fg="white",
            activebackground=THEME_ACCENT_HOVER,
            relief=tk.FLAT,
            font=("Segoe UI", 10, "bold"),
            command=lambda: self._send_message(None),
        )
        self.send_btn.pack(side=tk.RIGHT, padx=5, pady=5)

        # Panneau latéral
        self.side_frame = tk.Frame(self.main_frame, bg=THEME_PANEL, width=360)
        self.side_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=5, pady=5)
        self.side_frame.pack_propagate(False)

        tk.Label(
            self.side_frame,
            text="Participants",
            bg=THEME_PANEL,
            fg=THEME_ACCENT,
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor=tk.NW, padx=10, pady=10)
        self.participants_list = tk.Listbox(
            self.side_frame,
            bg=THEME_INPUT,
            fg=THEME_FG,
            selectbackground=THEME_ACCENT,
            relief=tk.FLAT,
            font=("Segoe UI", 10),
            height=8,
        )
        self.participants_list.pack(fill=tk.X, padx=10, pady=5)

        tk.Label(
            self.side_frame,
            text="Écrans partagés (volontaire)",
            bg=THEME_PANEL,
            fg=THEME_ACCENT,
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor=tk.NW, padx=10, pady=(15, 5))
        self.screens_canvas = tk.Canvas(self.side_frame, bg=THEME_PANEL, highlightthickness=0)
        self.screens_scroll = ttk.Scrollbar(self.side_frame, orient=tk.VERTICAL, command=self.screens_canvas.yview)
        self.screens_canvas.configure(yscrollcommand=self.screens_scroll.set)
        self.screens_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.screens_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.screens_inner = tk.Frame(self.screens_canvas, bg=THEME_PANEL)
        self.screens_canvas.create_window((0, 0), window=self.screens_inner, anchor=tk.NW)
        self.screens_inner.bind("<Configure>", lambda e: self.screens_canvas.configure(scrollregion=self.screens_canvas.bbox("all")))

        # Commandes rapides
        tk.Label(
            self.side_frame,
            text="Commandes : /help /msg pseudo texte /nick nouveau",
            bg=THEME_PANEL,
            fg="#8b949e",
            font=("Segoe UI", 9),
        ).pack(side=tk.BOTTOM, anchor=tk.SW, padx=10, pady=10)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _ask_credentials(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("SERVER55 - Connexion")
        dialog.configure(bg=THEME_BG)
        dialog.geometry("400x260")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        tk.Label(dialog, text="SERVER55", bg=THEME_BG, fg=THEME_ACCENT, font=("Segoe UI", 18, "bold")).pack(pady=10)
        tk.Label(dialog, text="Pseudo", bg=THEME_BG, fg=THEME_FG, font=("Segoe UI", 10)).pack(anchor=tk.W, padx=30)
        name_entry = tk.Entry(dialog, bg=THEME_INPUT, fg=THEME_FG, insertbackground=THEME_FG, relief=tk.FLAT, font=("Segoe UI", 11))
        name_entry.insert(0, "Anonyme")
        name_entry.pack(fill=tk.X, padx=30, pady=5, ipady=4)
        tk.Label(dialog, text="Salon", bg=THEME_BG, fg=THEME_FG, font=("Segoe UI", 10)).pack(anchor=tk.W, padx=30)
        room_entry = tk.Entry(dialog, bg=THEME_INPUT, fg=THEME_FG, insertbackground=THEME_FG, relief=tk.FLAT, font=("Segoe UI", 11))
        room_entry.insert(0, "general")
        room_entry.pack(fill=tk.X, padx=30, pady=5, ipady=4)
        tk.Label(dialog, text="Serveur (host:port)", bg=THEME_BG, fg=THEME_FG, font=("Segoe UI", 10)).pack(anchor=tk.W, padx=30)
        host_entry = tk.Entry(dialog, bg=THEME_INPUT, fg=THEME_FG, insertbackground=THEME_FG, relief=tk.FLAT, font=("Segoe UI", 11))
        host_entry.insert(0, f"{DEFAULT_HOST}:{DEFAULT_PORT}")
        host_entry.pack(fill=tk.X, padx=30, pady=5, ipady=4)

        def save():
            self.username = name_entry.get().strip() or "Anonyme"
            self.room = room_entry.get().strip() or "general"
            hp = host_entry.get().strip()
            if ":" in hp:
                h, p = hp.split(":", 1)
                self.host = h or DEFAULT_HOST
                try:
                    self.port = int(p)
                except ValueError:
                    self.port = DEFAULT_PORT
            else:
                self.host = hp or DEFAULT_HOST
                self.port = DEFAULT_PORT
            dialog.destroy()

        tk.Button(dialog, text="Rejoindre", bg=THEME_ACCENT, fg="white", activebackground=THEME_ACCENT_HOVER, relief=tk.FLAT, font=("Segoe UI", 11, "bold"), command=save).pack(pady=15)
        self.root.wait_window(dialog)

    def _start_client(self):
        self.client = ChatClient(self.host, self.port, self.username, self.room)
        self.client.on_message = lambda d: self.message_queue.put(("chat", d))
        self.client.on_system = lambda d: self.message_queue.put(("system", d))
        self.client.on_status = lambda m: self.message_queue.put(("status", m))
        self.client.on_participants = lambda p: self.message_queue.put(("participants", p))
        self.client.on_screen = lambda d: self.message_queue.put(("screen", d))
        self._client_thread = threading.Thread(target=self._run_client_loop, daemon=True)
        self._client_thread.start()

    def _run_client_loop(self):
        asyncio.run(self.client.run())

    def _poll_queue(self):
        while not self.message_queue.empty():
            kind, payload = self.message_queue.get()
            try:
                if kind == "chat":
                    self._render_chat(payload)
                elif kind == "system":
                    self._render_system(payload)
                elif kind == "status":
                    self._set_status(payload)
                elif kind == "participants":
                    self._update_participants(payload)
                elif kind == "screen":
                    self._update_screen(payload)
            except Exception as exc:
                print("[ui] erreur traitement file:", exc)
        self.root.after(100, self._poll_queue)

    def _set_status(self, message: str):
        self.status_label.config(text=message)
        color = THEME_ACCENT if "connecté" in message.lower() else THEME_WARN
        if "déconnecté" in message.lower():
            color = THEME_ERROR
        self.status_label.config(fg=color)

    def _render_chat(self, data: dict):
        self.chat_area.config(state=tk.NORMAL)
        ts = timestamp()
        user = data.get("username", "?")
        text = data.get("text", "")
        self.chat_area.insert(tk.END, f"[{ts}] ", "time")
        tag = "self" if user == self.username else "other"
        self.chat_area.insert(tk.END, f"{user}: ", tag)
        self.chat_area.insert(tk.END, f"{text}\n", tag)
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)

    def _render_system(self, data: dict):
        self.chat_area.config(state=tk.NORMAL)
        ts = timestamp()
        text = data.get("message", "")
        self.chat_area.insert(tk.END, f"[{ts}] ", "time")
        self.chat_area.insert(tk.END, f"[SERVER55] {text}\n", "system")
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)

    def _update_participants(self, participants: list):
        self.participants = participants
        self.participants_list.delete(0, tk.END)
        for p in participants:
            self.participants_list.insert(tk.END, p)

    def _update_screen(self, data: dict):
        user = data.get("username", "?")
        b64 = data.get("image", "")
        if not b64:
            return
        try:
            raw = base64.b64decode(b64)
            from PIL import Image, ImageTk
            from io import BytesIO
            img = Image.open(BytesIO(raw))
            img.thumbnail((320, 180))
            photo = ImageTk.PhotoImage(img)
            frame = self.screen_frames.get(user)
            if frame is None:
                frame = tk.Frame(self.screens_inner, bg=THEME_PANEL, padx=5, pady=5)
                frame.pack(fill=tk.X, pady=5)
                lbl_name = tk.Label(frame, text=user, bg=THEME_PANEL, fg=THEME_ACCENT, font=("Segoe UI", 9, "bold"))
                lbl_name.pack(anchor=tk.W)
                lbl_img = tk.Label(frame, bg=THEME_PANEL)
                lbl_img.pack()
                self.screen_frames[user] = lbl_img
            frame = self.screen_frames[user]
            frame.config(image=photo)
            frame.image = photo
        except Exception as exc:
            print("[ui] erreur affichage écran:", exc)

    def _send_message(self, event):
        text = self.msg_entry.get().strip()
        if not text or self.client is None:
            return
        if text.startswith("/"):
            self._handle_command(text)
        else:
            asyncio.run_coroutine_threadsafe(self.client.send_chat(text), self._client_loop())
        self.msg_entry.delete(0, tk.END)

    def _client_loop(self):
        return self.client._loop if self.client else asyncio.new_event_loop()

    def _handle_command(self, text: str):
        parts = text.split(None, 2)
        cmd = parts[0].lower()
        if cmd == "/help":
            self._render_system({"message": "Commandes: /msg pseudo texte, /nick nouveau, /list, /quit"})
        elif cmd == "/list":
            self._render_system({"message": "Participants: " + ", ".join(self.participants)})
        elif cmd == "/nick" and len(parts) == 2:
            old = self.username
            self.username = parts[1]
            self._render_system({"message": f"Pseudo changé de {old} en {self.username}"})
        elif cmd == "/msg" and len(parts) == 3:
            target, message = parts[1], parts[2]
            self.chat_area.config(state=tk.NORMAL)
            self.chat_area.insert(tk.END, f"[{timestamp()}] ", "time")
            self.chat_area.insert(tk.END, f"[privé à {target}] {message}\n", "private")
            self.chat_area.see(tk.END)
            self.chat_area.config(state=tk.DISABLED)
            asyncio.run_coroutine_threadsafe(self.client.send_chat(f"/msg {target} {message}"), self._client_loop())
        else:
            asyncio.run_coroutine_threadsafe(self.client.send_chat(text), self._client_loop())

    def _on_typing(self, event):
        if self.client and self.client.connected:
            asyncio.run_coroutine_threadsafe(self.client.send_typing(True), self._client_loop())
            self.root.after_cancel(self._typing_job) if hasattr(self, "_typing_job") else None
            self._typing_job = self.root.after(1500, self._stop_typing)

    def _stop_typing(self):
        if self.client and self.client.connected:
            asyncio.run_coroutine_threadsafe(self.client.send_typing(False), self._client_loop())

    def _toggle_screen_share(self):
        if self.screen_sharer.enabled:
            self.screen_sharer.enabled = False
            self.screen_sharer.stop()
            self.screen_btn.config(text="▢ Partager mon écran", bg=THEME_INPUT, fg=THEME_FG)
            self._render_system({"message": "Partage d'écran désactivé."})
        else:
            answer = messagebox.askyesno(
                "SERVER55 - Consentement",
                "Voulez-vous activer le partage volontaire de votre écran ?\n"
                "Vous pourrez l'arrêter à tout moment en cliquant à nouveau sur le bouton.",
            )
            if not answer:
                return
            self.screen_sharer.enabled = True
            self.screen_sharer.start()
            self.screen_btn.config(text="⏹ Arrêter le partage", bg=THEME_ERROR, fg="white")
            self._render_system({"message": "Partage d'écran activé (volontaire)."})

    def _on_local_screen(self, b64_image: str):
        if self.client and self.client.connected:
            asyncio.run_coroutine_threadsafe(self.client.send_screen(b64_image), self._client_loop())

    def _on_close(self):
        self.screen_sharer.stop()
        if self.client:
            self.client.stop()
        self.root.destroy()


# -----------------------------------------------------------------------------
# Point d'entrée
# -----------------------------------------------------------------------------

def main():
    root = tk.Tk()
    app = Server55UI(root)
    root.mainloop()


if __name__ == "__main__":
    main()

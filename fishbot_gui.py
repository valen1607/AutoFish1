"""
Fishing Bot GUI  (อ่านภาพหน้าจอ -> กด Spacebar -> คุมแถบมินิเกมให้ครอบปลา)
ติดตั้ง:  pip install customtkinter mss opencv-python numpy pydirectinput keyboard pillow dxcam
(dxcam ไม่บังคับ ใช้เมื่อเกม Full Screen แล้วภาพดำ)

ปุ่มลัด:  F8 = แคปหน้าจอ   F9 = เริ่ม/หยุด   F10 = หยุดฉุกเฉิน
"""
import json
import os
import random
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog
from datetime import datetime

import customtkinter as ctk
import cv2
import keyboard
import mss
import numpy as np
import pydirectinput
from PIL import Image, ImageTk

try:
    import dxcam
except ImportError:
    dxcam = None

# ตอนเป็น .exe ให้เก็บไฟล์ (bite.png, config.json) ไว้ข้างๆ ตัว exe
if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE, "config.json")
TEMPLATE_FILE = os.path.join(BASE, "bite.png")
SHOT_FILE = os.path.join(BASE, "capture.png")
DEBUG_FILE = os.path.join(BASE, "debug_bar.png")
BAR_SRC_FILE = os.path.join(BASE, "bar_source.png")

DEFAULTS = {
    "backend": "mss",
    "use_cast": True,
    "cast_key": "n",
    "reel_key": "space",
    "threshold": 0.85,
    "timeout": 30,
    "react_min": 0.0,
    "react_max": 0.05,
    "wait_min": 2.0,
    "wait_max": 4.0,
    # มินิเกม
    "input_mode": "scancode",
    "bar_region": None,      # [x, y, w, h] ของแถบแนวตั้ง (พิกัดบนหน้าจอหลัก)
    "bar_src": None,         # [กว้าง, สูง] ของภาพที่ใช้ครอปแถบ
    "bite_roi": None,        # [x, y, w, h] ตำแหน่งข้อความ "กดเพื่อเริ่มดึง"
    "bite_src": None,        # [กว้าง, สูง] ของภาพที่ใช้ครอปข้อความ
    "hold_dir": "up",        # up = กดค้างแล้วกรอบเขียวขึ้น / down = กดค้างแล้วกรอบลง
    "kd": 0.15,              # ตัวช่วยเบรก (ยิ่งมากยิ่งเบรกเร็ว)
    "lead": 0.04,            # ทำนายตำแหน่งปลาล่วงหน้า (วินาที) ชดเชยดีเลย์ภาพ/เกม
    "game_timeout": 60,
}

ACCENT = "#22c1c3"
BG_CARD = "#1b1f27"

pydirectinput.PAUSE = 0.0


# ---------------------------------------------------------------- ส่งปุ่มเข้าเกม
# scancode = SendInput แบบ scancode (เข้ากับเกมส่วนใหญ่ รวมถึงเกมที่อ่าน DirectInput)
# vk       = SendInput แบบ virtual-key
# pydirectinput / keyboard = ไลบรารีเดิม (ใช้เป็นตัวสำรอง)
SCAN = {"space": 0x39, "enter": 0x1C, "tab": 0x0F, "esc": 0x01,
        "shift": 0x2A, "ctrl": 0x1D, "alt": 0x38, "backspace": 0x0E}
for _i, _c in enumerate("qwertyuiop"):
    SCAN[_c] = 0x10 + _i
for _i, _c in enumerate("asdfghjkl"):
    SCAN[_c] = 0x1E + _i
for _i, _c in enumerate("zxcvbnm"):
    SCAN[_c] = 0x2C + _i
for _i, _c in enumerate("1234567890"):
    SCAN[_c] = 0x02 + _i
for _i in range(10):
    SCAN[f"f{_i + 1}"] = 0x3B + _i
VKEY = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
        "shift": 0x10, "ctrl": 0x11, "alt": 0x12, "backspace": 0x08}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    VKEY[_c] = ord(_c.upper())
for _i in range(10):
    VKEY[f"f{_i + 1}"] = 0x70 + _i

INPUT_MODE = "scancode"


def set_input_mode(mode):
    global INPUT_MODE
    INPUT_MODE = mode


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _ULONG_PTR = ctypes.c_size_t

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", _ULONG_PTR)]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                    ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    def _send(vk, scan, flags):
        inp = _INPUT(1, _INPUTUNION(ki=_KEYBDINPUT(vk, scan, flags, 0, 0)))
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def _raw(key, up):
    key = key.lower()
    if INPUT_MODE == "vk":
        _send(VKEY.get(key, 0), SCAN.get(key, 0), 0x0002 if up else 0)
    else:  # scancode
        _send(0, SCAN[key], 0x0008 | (0x0002 if up else 0))


def key_down(key):
    k = key.lower()
    if INPUT_MODE == "pydirectinput":
        pydirectinput.keyDown(k)
    elif INPUT_MODE == "keyboard":
        keyboard.press(k)
    else:
        if k not in SCAN:
            raise ValueError(f"ไม่รู้จักปุ่ม '{key}' (ใช้ได้: a-z, 0-9, space, enter, tab, esc, shift, ctrl, alt, f1-f10)")
        _raw(k, False)


def key_up(key):
    k = key.lower()
    if INPUT_MODE == "pydirectinput":
        pydirectinput.keyUp(k)
    elif INPUT_MODE == "keyboard":
        keyboard.release(k)
    else:
        if k in SCAN:
            _raw(k, True)


def tap(key, hold=0.09):
    """กดปุ่มแล้วค้างสั้นๆ (เกมส่วนใหญ่ไม่รับการกดที่เร็วเกินไป)"""
    key_down(key)
    time.sleep(hold + random.uniform(0, 0.04))
    key_up(key)


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def make_tpl(tpl_gray):
    """เตรียมแม่แบบ 'เส้นตัวอักษรสว่าง' จากภาพต้นแบบ (ไม่สนพื้นหลังโปร่งใส)"""
    thr = max(120.0, 0.93 * float(np.percentile(tpl_gray, 97)))
    m = (tpl_gray >= thr).astype(np.float32)
    if m.sum() < 12:                       # ข้อความไม่ขาวพอ -> เอา 15% ที่สว่างสุด
        thr = float(np.percentile(tpl_gray, 85))
        m = (tpl_gray >= thr).astype(np.float32)
    k = np.ones((3, 3), np.uint8)
    return {"m": m, "d": cv2.dilate(m, k), "n": float(m.sum()), "thr": thr,
            "ones": np.ones(m.shape, np.float32)}


def match_score(gray, tpl, T):
    """คืน (คะแนนความเหมือน 0-1, ตำแหน่งมุมซ้ายบน)
    ใช้ 2 วิธีแล้วเอาค่าสูงกว่า:
      1) เทียบภาพเทาตรงๆ
      2) เทียบเฉพาะ 'เส้นตัวอักษรสว่าง' (recall×precision) ทนพื้นหลังที่เปลี่ยนไป"""
    r1 = np.nan_to_num(cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED))
    _, m1, _, l1 = cv2.minMaxLoc(r1)

    f = (gray >= T["thr"]).astype(np.float32)
    fd = cv2.dilate(f, np.ones((3, 3), np.uint8))
    rec = cv2.matchTemplate(fd, T["m"], cv2.TM_CCORR) / max(T["n"], 1.0)
    ov = cv2.matchTemplate(f, T["d"], cv2.TM_CCORR)
    win = cv2.matchTemplate(f, T["ones"], cv2.TM_CCORR) + 1.0
    prec = ov / win
    sc2 = np.sqrt(np.clip(rec, 0, 1)) * np.clip(prec, 0, 1)   # เน้น precision กันตัวอักษรอื่นๆ บนจอ
    _, m2, _, l2 = cv2.minMaxLoc(sc2)
    return (float(m1), l1) if m1 >= m2 else (float(m2), l2)


# ---------------------------------------------------------------- capture
class Grabber:
    """จับภาพหน้าจอ ใช้ mss หรือ dxcam  (คืนภาพ BGR หรือ GRAY)"""

    def __init__(self, backend="mss", gray=True):
        self.gray = gray
        self.backend = backend
        if backend == "dxcam" and dxcam is not None:
            self.cam = dxcam.create(output_color="GRAY" if gray else "BGR")
            self.cam.start(target_fps=60)
            self.sct = None
        else:
            self.backend = "mss"
            self.cam = None
            self.sct = mss.mss()

    def grab(self, region=None):
        """region = (x, y, w, h) ถ้าไม่ใส่จะเอาทั้งจอ"""
        if self.cam is not None:
            frame = None
            for _ in range(20):
                frame = self.cam.get_latest_frame()
                if frame is not None:
                    break
                time.sleep(0.03)
            if frame is None:
                return None
            if region:
                x, y, w, h = region
                frame = frame[y:y + h, x:x + w]
            return frame
        mon = self.sct.monitors[1]
        if region:
            x, y, w, h = region
            box = {"left": mon["left"] + x, "top": mon["top"] + y, "width": w, "height": h}
        else:
            box = mon
        img = np.array(self.sct.grab(box))
        code = cv2.COLOR_BGRA2GRAY if self.gray else cv2.COLOR_BGRA2BGR
        return cv2.cvtColor(img, code)

    def close(self):
        try:
            if self.cam is not None:
                self.cam.stop()
                del self.cam
            if self.sct is not None:
                self.sct.close()
        except Exception:
            pass


# ---------------------------------------------------------------- bar detection
def _longest_run(mask1d, min_len):
    """หาช่วง True ที่ยาวที่สุดในอาร์เรย์ 1 มิติ คืน (start, end) หรือ None"""
    m = np.concatenate(([0], mask1d.astype(np.int8), [0]))
    d = np.diff(m)
    starts = np.where(d == 1)[0]
    ends = np.where(d == -1)[0] - 1
    best = None
    for s, e in zip(starts, ends):
        if e - s + 1 >= min_len and (best is None or e - s > best[1] - best[0]):
            best = (int(s), int(e))
    return best


def detect_bar(bgr):
    """
    หาตำแหน่งในแถบมินิเกม (ภาพ BGR ที่ครอปมาเฉพาะแถบ)
    คืน (box_top, box_bottom, fish_y)  fish_y เป็น None ได้ถ้าไม่เจอปลา
    คืน None ถ้าไม่เจอกรอบเขียว
    """
    if bgr is None or bgr.ndim != 3 or bgr.shape[0] < 20:
        return None
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    # OpenCV hue: เขียว ~40-95, ฟ้า/น้ำเงิน ~95-130
    green = (h >= 40) & (h <= 95) & (s >= 70) & (v >= 40)
    bright = green & (v >= 165)          # ไอคอนปลา (เขียวสว่าง)
    # กรอบ: เขียวตอนครอบปลา / ฟ้าตอนไม่โดนปลา
    frame = (h >= 40) & (h <= 130) & (s >= 70) & (v >= 60) & ~bright
    W = bgr.shape[1]

    # กรอบ = แถวที่มีสีเขียวหรือฟ้ากว้างพอ  (แถบ progress ด้านขวาแคบเกินไปจึงไม่ติด
    # ปิดช่องว่างตรงที่ไอคอนปลาบังอยู่)
    rows = (frame.sum(axis=1) >= 0.35 * W).astype(np.uint8).reshape(-1, 1)
    rows = cv2.morphologyEx(rows, cv2.MORPH_CLOSE, np.ones((25, 1), np.uint8))
    run = _longest_run(rows.reshape(-1), 15)
    if run is None:
        return None
    top, bot = run

    # ปลา = ก้อนสีเขียวสว่างที่ใหญ่สุด (เปิดภาพเพื่อตัดเส้นขอบกรอบบางๆ ทิ้ง)
    b = bright.astype(np.uint8) * 255
    b = cv2.morphologyEx(b, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, _, stats, cents = cv2.connectedComponentsWithStats(b)
    fish = None
    best_area = 12
    for i in range(1, n):
        area = stats[i, cv2.CC_STAT_AREA]
        if area >= best_area:
            best_area = area
            fish = float(cents[i][1])
    return top, bot, fish


# ---------------------------------------------------------------- crop window
class CropWindow(ctk.CTkToplevel):
    """mode = 'template' -> บันทึก bite.png ,  mode = 'bar' -> บันทึกพิกัดแถบมินิเกม"""

    def __init__(self, master, image_path, on_saved, mode="template"):
        super().__init__(master)
        self.mode = mode
        self.title("ครอปภาพต้นแบบ – ลากเมาส์คลุมเฉพาะข้อความ/ไอคอน" if mode == "template"
                   else "ลากคลุมเฉพาะ 'แถบแนวตั้ง' ของมินิเกม (กรอบเขียว + ปลา)")
        self.configure(fg_color="#11141a")
        self.on_saved = on_saved
        self.src = Image.open(image_path).convert("RGB")
        sw, sh = self.winfo_screenwidth() - 120, self.winfo_screenheight() - 220
        self.scale = min(sw / self.src.width, sh / self.src.height, 1.0)
        w, h = int(self.src.width * self.scale), int(self.src.height * self.scale)
        self.tkimg = ImageTk.PhotoImage(self.src.resize((w, h)))

        self.canvas = tk.Canvas(self, width=w, height=h, highlightthickness=0,
                                cursor="crosshair", bg="#000")
        self.canvas.pack(padx=12, pady=(12, 6))
        self.canvas.create_image(0, 0, anchor="nw", image=self.tkimg)
        self.rect = None
        self.start = None
        self.box = None
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(pady=(0, 12))
        self.info = ctk.CTkLabel(bar, text="ลากเมาส์เลือกพื้นที่")
        self.info.pack(side="left", padx=10)
        ctk.CTkButton(bar, text="บันทึกเป็น bite.png" if mode == "template" else "บันทึกแถบมินิเกม",
                      fg_color=ACCENT, text_color="#06262a", hover_color="#1aa0a2",
                      command=self.save).pack(side="left", padx=6)
        ctk.CTkButton(bar, text="ยกเลิก", fg_color="#3a3f4b", hover_color="#4a5060",
                      command=self.destroy).pack(side="left", padx=6)
        self.after(150, self.focus_force)

    def press(self, e):
        self.start = (e.x, e.y)
        if self.rect:
            self.canvas.delete(self.rect)
        self.rect = self.canvas.create_rectangle(e.x, e.y, e.x, e.y,
                                                 outline=ACCENT, width=2)

    def drag(self, e):
        if self.rect:
            self.canvas.coords(self.rect, self.start[0], self.start[1], e.x, e.y)

    def release(self, e):
        x1, y1 = self.start
        x2, y2 = e.x, e.y
        self.box = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        w = int((self.box[2] - self.box[0]) / self.scale)
        h = int((self.box[3] - self.box[1]) / self.scale)
        self.info.configure(text=f"ขนาดที่เลือก {w}x{h} px")

    def save(self):
        if not self.box or self.box[2] - self.box[0] < 4 or self.box[3] - self.box[1] < 4:
            self.info.configure(text="ยังไม่ได้เลือกพื้นที่")
            return
        s = self.scale
        x1, y1, x2, y2 = (int(v / s) for v in self.box)
        region = [x1, y1, x2 - x1, y2 - y1]
        size = [self.src.width, self.src.height]
        if self.mode == "template":
            self.src.crop((x1, y1, x2, y2)).save(TEMPLATE_FILE)
        else:
            self.src.save(BAR_SRC_FILE)   # เก็บภาพต้นทางไว้ให้ปุ่มทดสอบใช้
        self.on_saved(region, size)
        self.destroy()


# ---------------------------------------------------------------- main app
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title("Fishing Bot")
        self.geometry("760x880")
        self.minsize(720, 840)
        self.configure(fg_color="#11141a")

        self.cfg = dict(DEFAULTS)
        self.load_config()
        self.running = False
        self.stop_event = threading.Event()
        self.thread = None
        self.catches = 0
        self.timeouts = 0
        self.started_at = None

        self.build_ui()
        self.refresh_template_status()
        self.refresh_bar_status()
        self.after(500, self.tick)

        keyboard.add_hotkey("f9", lambda: self.after(0, self.toggle))
        keyboard.add_hotkey("f10", lambda: self.after(0, self.stop))
        keyboard.add_hotkey("f8", lambda: self.after(0, self.take_shot))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        set_input_mode(self.cfg["input_mode"])
        self.log("พร้อมใช้งาน  |  F8 แคปหน้าจอ  •  F9 เริ่ม/หยุด  •  F10 หยุดฉุกเฉิน")
        if sys.platform == "win32" and not is_admin():
            self.log("⚠ โปรแกรมไม่ได้รันแบบ Administrator เกมอาจไม่รับปุ่ม (เปิดโปรแกรมด้วย Run as administrator)")

    # ---------------- ui
    def card(self, parent, title):
        f = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=14)
        ctk.CTkLabel(f, text=title, font=ctk.CTkFont(size=14, weight="bold"),
                     text_color=ACCENT).pack(anchor="w", padx=16, pady=(12, 4))
        return f

    def build_ui(self):
        # header
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(16, 8))
        ctk.CTkLabel(head, text="🎣  Fishing Bot",
                     font=ctk.CTkFont(size=26, weight="bold")).pack(side="left")
        self.status = ctk.CTkLabel(head, text="●  หยุดอยู่", text_color="#8a93a5",
                                   font=ctk.CTkFont(size=14, weight="bold"))
        self.status.pack(side="right")

        # stats
        stats = ctk.CTkFrame(self, fg_color="transparent")
        stats.pack(fill="x", padx=20)
        self.stat_labels = {}
        for i, (key, name) in enumerate([("catch", "ตกได้"), ("timeout", "หมดเวลา"),
                                         ("time", "เวลารัน")]):
            c = ctk.CTkFrame(stats, fg_color=BG_CARD, corner_radius=14)
            c.grid(row=0, column=i, padx=(0 if i == 0 else 8, 0), sticky="ew")
            stats.grid_columnconfigure(i, weight=1)
            v = ctk.CTkLabel(c, text="0", font=ctk.CTkFont(size=28, weight="bold"))
            v.pack(pady=(10, 0))
            ctk.CTkLabel(c, text=name, text_color="#8a93a5").pack(pady=(0, 10))
            self.stat_labels[key] = v

        # main body
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=10)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)

        # settings: keys
        c1 = self.card(body, "ปุ่มควบคุม")
        c1.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 8))
        self.use_cast = ctk.CTkSwitch(c1, text="เหวี่ยงเบ็ดอัตโนมัติ", progress_color=ACCENT)
        self.use_cast.pack(anchor="w", padx=16, pady=4)
        if self.cfg["use_cast"]:
            self.use_cast.select()
        self.cast_key = self.entry_row(c1, "ปุ่มเหวี่ยงเบ็ด", self.cfg["cast_key"])
        self.reel_key = self.entry_row(c1, "ปุ่มดึงเบ็ด", self.cfg["reel_key"])
        ctk.CTkLabel(c1, text="วิธีจับภาพ").pack(anchor="w", padx=16, pady=(6, 0))
        self.backend = ctk.CTkSegmentedButton(c1, values=["mss", "dxcam"],
                                              selected_color=ACCENT,
                                              selected_hover_color="#1aa0a2",
                                              unselected_color="#2a2f3a")
        self.backend.set(self.cfg["backend"])
        self.backend.pack(fill="x", padx=16, pady=(2, 6))
        ctk.CTkLabel(c1, text="วิธีส่งปุ่มเข้าเกม").pack(anchor="w", padx=16)
        self.input_mode = ctk.CTkOptionMenu(
            c1, values=["scancode", "vk", "pydirectinput", "keyboard"],
            fg_color="#2a2f3a", button_color=ACCENT, button_hover_color="#1aa0a2",
            command=set_input_mode)
        self.input_mode.set(self.cfg["input_mode"])
        self.input_mode.pack(fill="x", padx=16, pady=(2, 6))
        ctk.CTkButton(c1, text="⌨ ทดสอบกดปุ่ม (รอ 3 วิ)", fg_color="#2a2f3a",
                      hover_color="#3a4150", command=self.test_key
                      ).pack(fill="x", padx=16, pady=(0, 14))

        # settings: timing
        c2 = self.card(body, "ความแม่นและเวลา")
        c2.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 8))
        self.thr_label = ctk.CTkLabel(c2, text=f"ความเหมือนของภาพ  {self.cfg['threshold']:.2f}")
        self.thr_label.pack(anchor="w", padx=16)
        self.thr = ctk.CTkSlider(c2, from_=0.5, to=0.95, number_of_steps=45,
                                 progress_color=ACCENT, button_color=ACCENT,
                                 command=lambda v: self.thr_label.configure(
                                     text=f"ความเหมือนของภาพ  {v:.2f}"))
        self.thr.set(self.cfg["threshold"])
        self.thr.pack(fill="x", padx=16, pady=(2, 6))
        self.timeout = self.entry_row(c2, "รอปลากินสูงสุด (วินาที)", self.cfg["timeout"])
        self.react = self.pair_row(c2, "หน่วงก่อนกด (วิ)", self.cfg["react_min"], self.cfg["react_max"])
        self.wait = self.pair_row(c2, "พักหลังตก (วิ)", self.cfg["wait_min"], self.cfg["wait_max"])

        # template
        c3 = self.card(body, "ภาพต้นแบบ (ข้อความ \"กด Spacebar\")")
        c3.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(0, 8))
        row = ctk.CTkFrame(c3, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 6))
        self.tpl_status = ctk.CTkLabel(row, text="", anchor="w")
        self.tpl_status.pack(side="left")
        self.tpl_preview = ctk.CTkLabel(row, text="")
        self.tpl_preview.pack(side="right")
        btns = ctk.CTkFrame(c3, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=(0, 10))
        ctk.CTkButton(btns, text="📸 แคปหน้าจอ (F8)", width=150, fg_color="#2a2f3a",
                      hover_color="#3a4150", command=self.take_shot).pack(side="left")
        ctk.CTkButton(btns, text="✂️ ครอปจากภาพแคป", width=140, fg_color="#2a2f3a",
                      hover_color="#3a4150", command=self.open_crop).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="📁 เลือกไฟล์ภาพ", width=130, fg_color=ACCENT,
                      text_color="#06262a", hover_color="#1aa0a2",
                      command=lambda: self.pick_image("template")).pack(side="left")
        ctk.CTkButton(btns, text="🧪 ทดสอบข้อความ", width=130, fg_color="#2a2f3a",
                      hover_color="#3a4150", command=self.test_bite).pack(side="left", padx=8)

        # minigame
        c4 = self.card(body, "มินิเกมดึงปลา (คุมกรอบเขียวให้ครอบปลา)")
        c4.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(0, 8))
        r1 = ctk.CTkFrame(c4, fg_color="transparent")
        r1.pack(fill="x", padx=16, pady=(0, 4))
        self.bar_status = ctk.CTkLabel(r1, text="", anchor="w")
        self.bar_status.pack(side="left")
        r2 = ctk.CTkFrame(c4, fg_color="transparent")
        r2.pack(fill="x", padx=16, pady=(0, 4))
        ctk.CTkButton(r2, text="🎯 ครอปจากภาพแคป", width=140, fg_color="#2a2f3a",
                      hover_color="#3a4150", command=self.open_bar_crop).pack(side="left")
        ctk.CTkButton(r2, text="📁 เลือกไฟล์ภาพ", width=130, fg_color=ACCENT,
                      text_color="#06262a", hover_color="#1aa0a2",
                      command=lambda: self.pick_image("bar")).pack(side="left", padx=8)
        ctk.CTkButton(r2, text="🧪 ทดสอบตรวจจับ", width=130, fg_color="#2a2f3a",
                      hover_color="#3a4150", command=self.test_bar).pack(side="left")
        r3 = ctk.CTkFrame(c4, fg_color="transparent")
        r3.pack(fill="x", padx=16, pady=(2, 12))
        ctk.CTkLabel(r3, text="กดค้างแล้วกรอบเขียว").pack(side="left")
        self.hold_dir = ctk.CTkSegmentedButton(r3, values=["ขึ้น", "ลง"], width=120,
                                               selected_color=ACCENT,
                                               selected_hover_color="#1aa0a2",
                                               unselected_color="#2a2f3a")
        self.hold_dir.set("ขึ้น" if self.cfg["hold_dir"] == "up" else "ลง")
        self.hold_dir.pack(side="left", padx=8)
        ctk.CTkLabel(r3, text="ตัวเบรก").pack(side="left", padx=(12, 4))
        self.kd = ctk.CTkEntry(r3, width=60, justify="center")
        self.kd.insert(0, str(self.cfg["kd"]))
        self.kd.pack(side="left")
        ctk.CTkLabel(r3, text="ทำนายล่วงหน้า (วิ)").pack(side="left", padx=(12, 4))
        self.lead = ctk.CTkEntry(r3, width=50, justify="center")
        self.lead.insert(0, str(self.cfg["lead"]))
        self.lead.pack(side="left")
        ctk.CTkLabel(r3, text="จบเกมสูงสุด (วิ)").pack(side="left", padx=(12, 4))
        self.game_timeout = ctk.CTkEntry(r3, width=60, justify="center")
        self.game_timeout.insert(0, str(self.cfg["game_timeout"]))
        self.game_timeout.pack(side="left")

        # log
        self.logbox = ctk.CTkTextbox(self, height=110, fg_color=BG_CARD, corner_radius=14,
                                     font=ctk.CTkFont(family="Consolas", size=12))
        self.logbox.pack(fill="x", padx=20, pady=(0, 8))
        self.logbox.configure(state="disabled")

        # start button
        self.btn = ctk.CTkButton(self, text="▶  เริ่มตกปลา (F9)", height=48, corner_radius=14,
                                 font=ctk.CTkFont(size=16, weight="bold"),
                                 fg_color=ACCENT, text_color="#06262a",
                                 hover_color="#1aa0a2", command=self.toggle)
        self.btn.pack(fill="x", padx=20, pady=(0, 16))

    def entry_row(self, parent, label, value):
        f = ctk.CTkFrame(parent, fg_color="transparent")
        f.pack(fill="x", padx=16, pady=3)
        ctk.CTkLabel(f, text=label).pack(side="left")
        e = ctk.CTkEntry(f, width=90, justify="center")
        e.insert(0, str(value))
        e.pack(side="right")
        return e

    def pair_row(self, parent, label, a, b):
        f = ctk.CTkFrame(parent, fg_color="transparent")
        f.pack(fill="x", padx=16, pady=3)
        ctk.CTkLabel(f, text=label).pack(side="left")
        e2 = ctk.CTkEntry(f, width=50, justify="center")
        e2.insert(0, str(b))
        e2.pack(side="right")
        ctk.CTkLabel(f, text="–").pack(side="right", padx=3)
        e1 = ctk.CTkEntry(f, width=50, justify="center")
        e1.insert(0, str(a))
        e1.pack(side="right")
        return (e1, e2)

    # ---------------- helpers
    def log(self, msg):
        line = f"[{datetime.now():%H:%M:%S}] {msg}\n"

        def _write():
            self.logbox.configure(state="normal")
            self.logbox.insert("end", line)
            self.logbox.see("end")
            self.logbox.configure(state="disabled")

        self.after(0, _write)

    def load_config(self):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                self.cfg.update(json.load(f))
        except Exception:
            pass

    def save_config(self):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, indent=2)

    def read_settings(self):
        """อ่านค่าจาก UI แล้วเซฟ คืน False ถ้าค่าผิด"""
        try:
            cfg = {
                "backend": self.backend.get(),
                "input_mode": self.input_mode.get(),
                "use_cast": bool(self.use_cast.get()),
                "cast_key": self.cast_key.get().strip(),
                "reel_key": self.reel_key.get().strip() or "space",
                "threshold": round(float(self.thr.get()), 2),
                "timeout": float(self.timeout.get()),
                "react_min": float(self.react[0].get()),
                "react_max": float(self.react[1].get()),
                "wait_min": float(self.wait[0].get()),
                "wait_max": float(self.wait[1].get()),
                "bar_region": self.cfg.get("bar_region"),
                "bar_src": self.cfg.get("bar_src"),
                "bite_roi": self.cfg.get("bite_roi"),
                "bite_src": self.cfg.get("bite_src"),
                "hold_dir": "up" if self.hold_dir.get() == "ขึ้น" else "down",
                "kd": float(self.kd.get()),
                "lead": float(self.lead.get()),
                "game_timeout": float(self.game_timeout.get()),
            }
        except ValueError:
            self.log("⚠ ค่าตัวเลขในช่องตั้งค่าไม่ถูกต้อง")
            return False
        if cfg["react_min"] > cfg["react_max"] or cfg["wait_min"] > cfg["wait_max"]:
            self.log("⚠ ค่าต่ำสุดต้องไม่มากกว่าค่าสูงสุด")
            return False
        self.cfg = cfg
        set_input_mode(cfg["input_mode"])
        self.save_config()
        return True

    def refresh_template_status(self):
        if os.path.exists(TEMPLATE_FILE):
            img = Image.open(TEMPLATE_FILE)
            self.tpl_status.configure(text=f"✅ มี bite.png แล้ว ({img.width}x{img.height})",
                                      text_color="#4ade80")
            prev = img.copy()
            prev.thumbnail((220, 50))
            self.prev_img = ctk.CTkImage(prev, size=prev.size)
            self.tpl_preview.configure(image=self.prev_img)
        else:
            self.tpl_status.configure(text="❌ ยังไม่มี bite.png", text_color="#f87171")
            self.tpl_preview.configure(image=None)

    def refresh_bar_status(self):
        r = self.cfg.get("bar_region")
        if r:
            self.bar_status.configure(text=f"✅ ตั้งค่าแถบแล้ว  x={r[0]} y={r[1]} {r[2]}x{r[3]}",
                                      text_color="#4ade80")
        else:
            self.bar_status.configure(text="❌ ยังไม่ได้ครอปแถบมินิเกม", text_color="#f87171")

    # ---------------- screenshot / crop
    def take_shot(self):
        if self.running:
            self.log("หยุดบอทก่อนแล้วค่อยแคปหน้าจอ")
            return

        def work():
            try:
                g = Grabber(self.backend.get(), gray=False)
                frame = g.grab()
                g.close()
                if frame is None:
                    self.log("⚠ แคปไม่ได้ ลองเปลี่ยนวิธีจับภาพเป็น dxcam")
                    return
                cv2.imwrite(SHOT_FILE, frame)
                dark = frame.mean() < 3
                self.log("📸 บันทึก capture.png แล้ว" + ("  (ภาพดำ! ลองสลับ mss/dxcam)" if dark else ""))
            except Exception as ex:
                self.log(f"⚠ แคปผิดพลาด: {ex}")

        threading.Thread(target=work, daemon=True).start()

    def open_crop(self):
        if not os.path.exists(SHOT_FILE):
            self.log("ยังไม่มี capture.png  กด F8 ในเกมตอนข้อความขึ้นก่อน")
            return
        CropWindow(self, SHOT_FILE, self.after_crop)

    def screen_size(self):
        try:
            with mss.mss() as sct:
                m = sct.monitors[1]
                return [m["width"], m["height"]]
        except Exception:
            return None

    def warn_size(self, size, what):
        scr = self.screen_size()
        if scr and list(size) != list(scr):
            self.log(f"⚠ ภาพ{what}ขนาด {size[0]}x{size[1]} ไม่ตรงกับหน้าจอ {scr[0]}x{scr[1]} "
                     f"ตำแหน่งอาจเพี้ยน ควรใช้ภาพที่แคปจากความละเอียดเดียวกับที่เล่น")

    def pick_image(self, mode):
        """เลือกไฟล์ภาพจากเครื่อง (สกรีนช็อตเดิม) แล้วเปิดหน้าครอป"""
        path = filedialog.askopenfilename(
            title="เลือกภาพสกรีนช็อต",
            filetypes=[("ไฟล์ภาพ", "*.png *.jpg *.jpeg *.bmp *.webp"), ("ทุกไฟล์", "*.*")])
        if not path:
            return
        try:
            with Image.open(path) as im:
                im.verify()
        except Exception:
            self.log("⚠ เปิดไฟล์ภาพนี้ไม่ได้")
            return
        if mode == "template":
            CropWindow(self, path, self.after_crop, mode="template")
        else:
            CropWindow(self, path, self.after_bar_crop, mode="bar")

    def after_crop(self, region, size):
        self.cfg["bite_roi"] = region
        self.cfg["bite_src"] = size
        self.save_config()
        self.refresh_template_status()
        self.log("✂️ บันทึก bite.png แล้ว")
        self.warn_size(size, "ข้อความ")

    def open_bar_crop(self):
        if not os.path.exists(SHOT_FILE):
            self.log("ยังไม่มี capture.png  กด F8 ในเกมตอนแถบมินิเกมขึ้นก่อน")
            return
        CropWindow(self, SHOT_FILE, self.after_bar_crop, mode="bar")

    def after_bar_crop(self, region, size):
        self.cfg["bar_region"] = region
        self.cfg["bar_src"] = size
        self.save_config()
        self.warn_size(size, "แถบ")
        self.refresh_bar_status()
        self.log(f"🎯 บันทึกแถบมินิเกมแล้ว {region}")

    def test_bar(self):
        """ทดสอบตรวจจับกรอบเขียว/ปลา จาก capture.png ที่แคปไว้"""
        r = self.cfg.get("bar_region")
        src = BAR_SRC_FILE if os.path.exists(BAR_SRC_FILE) else SHOT_FILE
        if not r or not os.path.exists(src):
            self.log("ต้องครอปแถบมินิเกมก่อน (จากภาพแคปหรือเลือกไฟล์ภาพ)")
            return
        img = cv2.imread(src)
        x, y, w, h = r
        crop = img[y:y + h, x:x + w]
        d = detect_bar(crop)
        vis = crop.copy()
        if d is None:
            self.log("🧪 ไม่เจอกรอบเขียวในภาพ (ครอปให้ชิดแถบมากขึ้น หรือแคปตอนแถบขึ้นอยู่)")
        else:
            top, bot, fish = d
            cv2.rectangle(vis, (0, top), (w - 1, bot), (0, 0, 255), 1)
            if fish is not None:
                cv2.line(vis, (0, int(fish)), (w - 1, int(fish)), (255, 0, 255), 1)
            fs = f"{fish:.0f}" if fish is not None else "ไม่เจอ"
            self.log(f"🧪 กรอบ {top}-{bot}  ปลา y={fs}  → ดูรูป debug_bar.png")
        vis = cv2.resize(vis, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
        cv2.imwrite(DEBUG_FILE, vis)

    def test_bite(self):
        """วัดคะแนนความเหมือนตอนข้อความ 'กดเพื่อเริ่มดึง' ขึ้นอยู่จริง แล้วตั้ง threshold ให้อัตโนมัติ"""
        if self.running:
            self.log("หยุดบอทก่อนแล้วค่อยทดสอบ")
            return
        if not os.path.exists(TEMPLATE_FILE):
            self.log("⚠ ยังไม่มี bite.png  ครอปข้อความก่อน")
            return
        backend = self.backend.get()
        self.log("🧪 ทดสอบข้อความ: สลับไปเกม แล้วทำให้ข้อความ 'กดเพื่อเริ่มดึง' ขึ้นค้างไว้ ภายใน 4 วิ")

        def work():
            g = None
            try:
                tpl = cv2.imread(TEMPLATE_FILE, 0)
                tb = make_tpl(tpl)
                time.sleep(4)
                g = Grabber(backend, gray=False)
                best, n = 0.0, 0
                end = time.time() + 2.5
                while time.time() < end:
                    f = g.grab()
                    if f is None:
                        continue
                    gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f
                    if gray.shape[0] < tpl.shape[0] or gray.shape[1] < tpl.shape[1]:
                        self.log(f"⚠ ภาพหน้าจอ {gray.shape[1]}x{gray.shape[0]} เล็กกว่าภาพต้นแบบ")
                        return
                    best = max(best, match_score(gray, tpl, tb)[0])
                    n += 1
                    time.sleep(0.03)
                if n == 0:
                    self.log("⚠ จับภาพหน้าจอไม่ได้ ลองสลับ mss/dxcam")
                    return
                if best < 0.6:
                    self.log(f"🧪 คะแนนสูงสุด {best:.2f} ต่ำเกินไป  ข้อความอาจยังไม่ขึ้น หรือภาพต้นแบบไม่ตรง "
                             f"(ลองครอปใหม่ให้ชิดข้อความ / เช็กว่าความละเอียดเกมตรงกับภาพ)")
                    return
                thr = round(min(0.95, max(0.5, best - 0.08)), 2)
                self.log(f"🧪 คะแนนตอนข้อความขึ้น {best:.2f}  → ตั้งความเหมือนของภาพเป็น {thr:.2f} ให้แล้ว")

                def apply():
                    self.thr.set(thr)
                    self.thr_label.configure(text=f"ความเหมือนของภาพ  {thr:.2f}")
                self.after(0, apply)
            except Exception as ex:
                self.log(f"⚠ ทดสอบผิดพลาด: {ex}")
            finally:
                if g:
                    g.close()

        threading.Thread(target=work, daemon=True).start()

    def test_key(self):
        """ทดสอบส่งปุ่ม: สลับไปที่เกม (หรือ Notepad) ภายใน 3 วินาที"""
        if self.running:
            self.log("หยุดบอทก่อนแล้วค่อยทดสอบ")
            return
        mode = self.input_mode.get()
        key = self.reel_key.get().strip() or "space"
        set_input_mode(mode)
        self.log(f"⌨ ทดสอบ: สลับไปหน้าเกมภายใน 3 วิ  จะกด {key} 3 ครั้ง (วิธี {mode})")

        def work():
            try:
                time.sleep(3)
                for i in range(3):
                    key_down(key)
                    time.sleep(0.3)
                    key_up(key)
                    self.log(f"   กด {key} ครั้งที่ {i + 1}")
                    time.sleep(0.5)
                self.log("⌨ ทดสอบเสร็จ  ถ้าเกมไม่ตอบสนอง ให้ลองเปลี่ยน 'วิธีส่งปุ่มเข้าเกม'")
            except Exception as ex:
                self.log(f"⚠ ส่งปุ่มไม่สำเร็จ: {ex}")

        threading.Thread(target=work, daemon=True).start()

    # ---------------- control
    def toggle(self):
        self.stop() if self.running else self.start()

    def start(self):
        if self.running:
            return
        if not os.path.exists(TEMPLATE_FILE):
            self.log("⚠ ยังไม่มี bite.png  ทำขั้นแคปและครอปก่อน")
            return
        if not self.read_settings():
            return
        if not self.cfg.get("bar_region"):
            self.log("⚠ ยังไม่ได้ครอปแถบมินิเกม  ทำขั้นแคปและครอปแถบก่อน")
            return
        self.stop_event.clear()
        self.running = True
        self.catches = self.timeouts = 0
        self.started_at = time.time()
        self.btn.configure(text="■  หยุด (F9 / F10)", fg_color="#ef4444",
                           hover_color="#dc2626", text_color="white")
        self.status.configure(text="●  กำลังทำงาน", text_color="#4ade80")
        self.thread = threading.Thread(target=self.worker, daemon=True)
        self.thread.start()

    def stop(self):
        if not self.running:
            return
        self.stop_event.set()
        self.running = False
        self.btn.configure(text="▶  เริ่มตกปลา (F9)", fg_color=ACCENT,
                           hover_color="#1aa0a2", text_color="#06262a")
        self.status.configure(text="●  หยุดอยู่", text_color="#8a93a5")
        self.log("หยุดบอท")

    def sleep(self, secs):
        """sleep ที่ถูกขัดจังหวะได้ทันทีเมื่อกดหยุด"""
        return not self.stop_event.wait(secs)

    # ---------------- minigame
    def play_minigame(self, grab, cfg, held=False):
        """คุมแถบมินิเกมแบบ realtime: กดค้าง/ปล่อย Spacebar ให้กรอบครอบปลา
        held=True ถ้าเริ่มมาด้วยการกดค้างปุ่มอยู่แล้ว  คืน True ถ้าเล่นจนจบ"""
        region = cfg["bar_region"]
        key = cfg["reel_key"]
        up = cfg["hold_dir"] == "up"
        kd = cfg["kd"]
        lead = cfg.get("lead", 0.04)
        seen = False
        lost_since = None
        prev_t = None
        prev_fish = None
        prev_center = None
        vf = 0.0     # ความเร็วปลา (px/วินาที)
        vb = 0.0     # ความเร็วกรอบ
        last_fish = None
        pc = time.perf_counter
        t0 = pc()
        last_log = t0
        frames = 0

        def set_hold(want):
            nonlocal held
            if want and not held:
                key_down(key)
                held = True
            elif not want and held:
                key_up(key)
                held = False

        try:
            while not self.stop_event.is_set():
                now = pc()
                if now - t0 > cfg["game_timeout"]:
                    self.log("⏱ มินิเกมนานเกินกำหนด")
                    return seen
                frame = grab.grab(region)
                d = detect_bar(frame)
                frames += 1
                if d is None:
                    # ตอนเพิ่งกดเริ่ม แถบยังไม่ขึ้น ให้ค้างปุ่มไว้ก่อน (กันกดสั้นเกินจนเกมไม่รับ)
                    if not seen and now - t0 < 0.15:
                        continue
                    set_hold(False)
                    prev_t = None
                    if not seen:
                        if now - t0 > 5:
                            self.log("⚠ ไม่เจอแถบมินิเกม (เช็กการครอปแถบ/กดทดสอบตรวจจับ)")
                            return False
                    else:
                        lost_since = lost_since or now
                        if now - lost_since > 1.2:
                            return True
                    continue

                if not seen:
                    self.log("🎮 เริ่มมินิเกม")
                seen = True
                lost_since = None
                top, bot, fish = d
                if fish is None:
                    fish = last_fish
                if fish is None:
                    continue
                last_fish = fish
                center = (top + bot) / 2.0

                # ประมาณความเร็วปลา/กรอบ (กรองสัญญาณรบกวนด้วย EMA)
                if prev_t is not None:
                    dt = now - prev_t
                    if dt >= 0.003:
                        vf = 0.6 * vf + 0.4 * ((fish - prev_fish) / dt)
                        vb = 0.6 * vb + 0.4 * ((center - prev_center) / dt)
                        prev_t, prev_fish, prev_center = now, fish, center
                else:
                    prev_t, prev_fish, prev_center = now, fish, center

                # ทำนายว่าปลาจะอยู่ตรงไหนในอีก `lead` วินาที แล้วเล็งไปที่นั่น
                target = fish + vf * lead
                err = center - target                 # บวก = กรอบอยู่ต่ำกว่าเป้า
                u = err + kd * (vb - vf)              # เบรกตามความเร็วสัมพัทธ์
                want = (u > 0) if up else (u < 0)
                set_hold(want)

                if now - last_log > 2:
                    fps = frames / (now - last_log)
                    last_log = now
                    frames = 0
                    self.log(f"   กรอบ {top}-{bot}  ปลา {fish:.0f}  {'กด' if held else 'ปล่อย'}  ({fps:.0f} เฟรม/วิ)")
        finally:
            try:
                key_up(key)
            except Exception:
                pass
        return seen

    # ---------------- bot thread
    def worker(self):
        cfg = self.cfg
        tpl = cv2.imread(TEMPLATE_FILE, 0)
        if tpl is None:
            self.log("⚠ อ่าน bite.png ไม่ได้")
            self.after(0, self.stop)
            return
        tpl_bin = make_tpl(tpl)

        # สแกนเฉพาะรอบๆ ตำแหน่งข้อความที่ครอปไว้ -> เร็วกว่าสแกนทั้งจอมาก
        roi = None
        br, bs = cfg.get("bite_roi"), cfg.get("bite_src")
        scr = self.screen_size()
        if br and bs and scr and list(bs) == list(scr):
            pad = 60
            x, y = max(0, br[0] - pad), max(0, br[1] - pad)
            w = min(scr[0] - x, br[2] + 2 * pad)
            h = min(scr[1] - y, br[3] + 2 * pad)
            if w >= tpl.shape[1] and h >= tpl.shape[0]:
                roi = (x, y, w, h)
        elif br and bs and scr:
            self.log(f"⚠ ภาพที่ครอปขนาด {bs[0]}x{bs[1]} ไม่ตรงหน้าจอ {scr[0]}x{scr[1]} จึงสแกนทั้งจอ")
        if roi is None and not br:
            # ยังไม่เคยบันทึกตำแหน่ง: ลองหาจาก capture.png ที่ใช้ครอป
            try:
                shot = cv2.imread(SHOT_FILE, 0)
                if (shot is not None and scr and [shot.shape[1], shot.shape[0]] == list(scr)
                        and shot.shape[0] >= tpl.shape[0] and shot.shape[1] >= tpl.shape[1]):
                    r = cv2.matchTemplate(shot, tpl, cv2.TM_CCOEFF_NORMED)
                    _, mx, _, loc = cv2.minMaxLoc(r)
                    if mx > 0.95:
                        pad = 60
                        x, y = max(0, loc[0] - pad), max(0, loc[1] - pad)
                        roi = (x, y, min(scr[0] - x, tpl.shape[1] + 2 * pad),
                               min(scr[1] - y, tpl.shape[0] + 2 * pad))
            except Exception:
                pass
        try:
            grab = Grabber(cfg["backend"], gray=False)
        except Exception as ex:
            self.log(f"⚠ เปิดตัวจับภาพไม่ได้: {ex}")
            self.after(0, self.stop)
            return

        self.log(f"เริ่มใน 5 วินาที  สลับกลับไปที่เกม  (จับภาพด้วย {grab.backend}"
                 + (", สแกนเฉพาะจุดข้อความ ⚡)" if roi else ", สแกนทั้งจอ จะจำตำแหน่งเองเมื่อเจอข้อความครั้งแรก)"))
        if not self.sleep(5):
            grab.close()
            return

        try:
            while not self.stop_event.is_set():
                if cfg["use_cast"] and cfg["cast_key"]:
                    tap(cfg["cast_key"])
                    self.log("เหวี่ยงเบ็ด")

                t0 = time.time()
                hit = False
                best = 0.0
                last_log = t0
                while time.time() - t0 < cfg["timeout"] and not self.stop_event.is_set():
                    frame = grab.grab(roi)
                    if frame is not None:
                        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
                        if gray.shape[0] >= tpl.shape[0] and gray.shape[1] >= tpl.shape[1]:
                            sc, loc = match_score(gray, tpl, tpl_bin)
                            best = max(best, sc)
                            if sc >= cfg["threshold"]:
                                hit = True
                                if roi is None and scr:
                                    # เรียนรู้ตำแหน่งข้อความ ครั้งต่อไปสแกนเฉพาะจุดนี้
                                    pad = 60
                                    x, y = max(0, loc[0] - pad), max(0, loc[1] - pad)
                                    roi = (x, y, min(scr[0] - x, tpl.shape[1] + 2 * pad),
                                           min(scr[1] - y, tpl.shape[0] + 2 * pad))
                                    cfg["bite_roi"] = [loc[0], loc[1], tpl.shape[1], tpl.shape[0]]
                                    cfg["bite_src"] = scr
                                    self.save_config()
                                    self.log("⚡ จำตำแหน่งข้อความแล้ว  รอบต่อไปสแกนเฉพาะจุด")
                                break
                    if time.time() - last_log > 3:
                        last_log = time.time()
                        self.log(f"   รอปลากิน... คะแนนสูงสุดตอนนี้ {best:.2f} (ต้อง ≥ {cfg['threshold']:.2f})")
                        best = 0.0
                    time.sleep(0.005 if roi else 0.03)

                if self.stop_event.is_set():
                    break
                if hit:
                    wait = random.uniform(cfg["react_min"], cfg["react_max"])
                    if wait > 0 and not self.sleep(wait):
                        break
                    # กดค้างต่อเนื่องเข้ามินิเกมเลย (ไม่ปล่อย) เพื่อไม่ให้เสียเวลา
                    key_down(cfg["reel_key"])
                    self.log(f"✅ ปลากินเบ็ด  กด {cfg['reel_key']}")
                    if self.play_minigame(grab, cfg, held=True):
                        self.catches += 1
                        self.log(f"🐟 จบมินิเกม  (รวม {self.catches})")
                else:
                    self.timeouts += 1
                    self.log("⏱ หมดเวลา ไม่เจอข้อความ")
                if not self.sleep(random.uniform(cfg["wait_min"], cfg["wait_max"])):
                    break
        except Exception as ex:
            self.log(f"⚠ ผิดพลาด: {ex}")
            self.after(0, self.stop)
        finally:
            try:
                key_up(cfg["reel_key"])
            except Exception:
                pass
            grab.close()

    # ---------------- periodic ui update
    def tick(self):
        self.stat_labels["catch"].configure(text=str(self.catches))
        self.stat_labels["timeout"].configure(text=str(self.timeouts))
        if self.running and self.started_at:
            s = int(time.time() - self.started_at)
            self.stat_labels["time"].configure(text=f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}")
        self.after(500, self.tick)

    def on_close(self):
        self.stop_event.set()
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        self.destroy()


if __name__ == "__main__":
    App().mainloop()

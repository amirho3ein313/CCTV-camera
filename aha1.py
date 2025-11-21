"""
smart_dashcam_pro_v4_buzzer.py
AirDash Professional V4 - Full UI (Welcome + Single Password Login) + Original Dashcam (unaltered logic)
+ Smart buzzer: beeps per motion-box, 3s continuous beep on danger.
Requirements: opencv-python, numpy
Run: python smart_dashcam_pro_v4_buzzer.py
"""

import cv2
import numpy as np
import time
import webbrowser
import random
import threading
import os
from collections import deque
from pathlib import Path

# Try to import winsound for Windows beep; else fallback
try:
    import winsound
    _HAS_WINSOUND = True
except Exception:
    _HAS_WINSOUND = False

# ----------------------------- Original dashcam settings (kept intact) -----------------------------
OUT_DIR = Path("dashcam_events")
OUT_DIR.mkdir(exist_ok=True)
SNAP_DIR = OUT_DIR / "images"
CLIP_DIR = OUT_DIR / "clips"
SNAP_DIR.mkdir(exist_ok=True)
CLIP_DIR.mkdir(exist_ok=True)

CAM_WIDTH = 1280
CAM_HEIGHT = 720

BG_HISTORY = 300
BG_THRESH = 50
MIN_MOTION_AREA = 1500
DANGER_AREA_THRESHOLD = 0.15

BUFFER_SECONDS = 3
FPS = 20
BUFFER_SIZE = int(BUFFER_SECONDS * FPS)
EVENT_COOLDOWN = 5.0

COLOR_ORANGE = (25,120,255)
COLOR_BLUE   = (255,100,50)
COLOR_PURPLE = (200,50,200)
COLOR_RED    = (0,0,200)
COLOR_GREEN  = (0,255,0)
COLOR_CYAN   = (0,255,200)
COLOR_WHITE  = (255,255,255)
COLOR_YELLOW = (0, 255, 255)
COLOR_PINK   = (255, 20, 147)
COLOR_SILVER = (192, 192, 192)
COLOR_PLATINUM = (229, 228, 226)

# ----------------------------- Preserve original helper functions -----------------------------
def timestamp_str():
    return time.strftime("%Y%m%d_%H%M%S", time.localtime())

def save_snapshot(frame, tag):
    fname = SNAP_DIR / f"{tag}_{timestamp_str()}.jpg"
    cv2.imwrite(str(fname), frame)
    return str(fname)

def save_clip(frames, tag, fps=FPS):
    if not frames:
        return None
    h, w = frames[0].shape[:2]
    fname = CLIP_DIR / f"{tag}_{timestamp_str()}.mp4"
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    writer = cv2.VideoWriter(str(fname), fourcc, fps, (w, h))
    for f in frames:
        writer.write(f)
    writer.release()
    return str(fname)

def draw_black_panels(disp, width=200, height=120, spacing=20):
    start_x = spacing
    start_y = CAM_HEIGHT - height - spacing
    colors = [COLOR_ORANGE, COLOR_BLUE, COLOR_PURPLE]
    t = time.time()*1000 % 1000
    for i in range(3):
        panel_x = start_x + i*(width + spacing)
        panel_y = start_y
        overlay = disp.copy()
        cv2.rectangle(overlay,(panel_x,panel_y),(panel_x+width,panel_y+height),(0,0,0),-1)
        cv2.addWeighted(overlay,0.7,disp,0.3,0,disp)
        for _ in range(40):
            px = random.randint(panel_x+5,panel_x+width-5)
            py = random.randint(panel_y+5,panel_y+height-5)
            cv2.circle(disp,(px,py),1,(255,255,255),-1)
        if i==0:
            for x in range(width):
                y = int(panel_y + height/2 + np.sin((x+t*0.01)/10)*30)
                cv2.circle(disp,(panel_x+x,y),2,colors[i],-1)
        elif i==1:
            y_pos = int(panel_y + height/2 + np.sin(t*0.02)*40)
            cv2.circle(disp,(panel_x+width//2,y_pos),5,colors[i],-1)
        else:
            angle = (t*0.3)%360
            x0 = int(panel_x+width/2 + np.cos(np.radians(angle))*40)
            y0 = int(panel_y+height/2 + np.sin(np.radians(angle))*40)
            cv2.line(disp,(panel_x+width//2,panel_y+height//2),(x0,y0),colors[i],2)

class Heartbeat:
    def __init__(self, pos=(CAM_WIDTH-120, CAM_HEIGHT-150), width=80, height=100):
        self.pos = pos
        self.width = width
        self.height = height
        self.data = deque(maxlen=100)
    def update(self):
        val = int(self.height/2 * (np.sin(time.time()*5) + np.random.rand()*0.5))
        self.data.append(val)
    def draw(self, disp):
        x0,y0 = self.pos
        for i,v in enumerate(self.data):
            xi = x0 + i
            yi = y0 + self.height//2 - v
            if i>0:
                cv2.line(disp,(x0+i-1,y0+self.height//2 - self.data[i-1]),(xi,yi),(0,0,255),2)

# ----------------------------- Buzzer / beep utilities -----------------------------
# Thread-safe state to prevent overlapping beep threads
_beep_lock = threading.Lock()
_last_beep_time = 0.0
_BEEP_COOLDOWN = 0.4  # seconds between triggered beep bursts to avoid constant retrigger

def _play_beep_windows(count=1, freq=1500, dur_ms=120, pause_ms=100, danger=False):
    """Play beeps on Windows using winsound. If danger=True -> continuous beep for 3000ms."""
    if danger:
        # continuous beep 3 seconds
        try:
            winsound.Beep(freq, 3000)
        except Exception:
            pass
    else:
        for i in range(count):
            try:
                winsound.Beep(freq, dur_ms)
            except Exception:
                pass
            time.sleep(pause_ms/1000.0)

def _play_beep_unix(count=1, freq=1500, dur_ms=120, pause_ms=100, danger=False):
    """Best-effort beep on non-Windows systems. Uses `play`/`paplay` if available, else terminal bell."""
    if danger:
        # attempt to use 'play' (sox) or paplay; otherwise print bell repeatedly for 3s
        end = time.time() + 3.0
        while time.time() < end:
            # try system beep
            print('\a', end='', flush=True)
            time.sleep(0.2)
    else:
        for i in range(count):
            print('\a', end='', flush=True)
            time.sleep((dur_ms + pause_ms)/1000.0)

def play_beep_async(count=1, danger=False):
    """Spawn a thread to play beep pattern. Non-blocking for main loop."""
    global _last_beep_time
    now = time.time()
    with _beep_lock:
        if now - _last_beep_time < _BEEP_COOLDOWN:
            # skip to avoid overlapping triggers
            return
        _last_beep_time = now

    # clamp count so we don't flood
    count = max(0, min(10, int(count)))

    def _runner():
        if _HAS_WINSOUND:
            if danger:
                _play_beep_windows(count=1, danger=True)
            else:
                _play_beep_windows(count=count, freq=1400, dur_ms=100, pause_ms=100, danger=False)
        else:
            # unix fallback
            if danger:
                _play_beep_unix(count=1, danger=True)
            else:
                _play_beep_unix(count=count, danger=False)

    t = threading.Thread(target=_runner, daemon=True)
    t.start()

# ----------------------------- UI utilities (unchanged) -----------------------------
def center_text(img, text, y, color, size=1.0, thick=2):
    (tw,th),_ = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, size, thick)
    x = (img.shape[1]-tw)//2
    cv2.putText(img, text, (x,y), cv2.FONT_HERSHEY_DUPLEX, size, color, thick, cv2.LINE_AA)

def draw_button(img, text, pos, size=(220,54), color_bg=(40,110,160), color_text=(255,255,255), border=1):
    x,y = pos; w,h = size
    cv2.rectangle(img,(x,y),(x+w,y+h),color_bg,-1)
    if border:
        cv2.rectangle(img,(x,y),(x+w,y+h),(220,220,220),2)
    (tw,th),_ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.75, 2)
    tx = x + (w-tw)//2
    ty = y + (h+th)//2
    cv2.putText(img, text, (tx,ty), cv2.FONT_HERSHEY_SIMPLEX, 0.75, color_text, 2, cv2.LINE_AA)

# Mouse state to detect clicks on welcome buttons
mouse = {"x":0,"y":0,"down":False}
def welcome_mouse(event, x, y, flags, param):
    global mouse
    if event == cv2.EVENT_MOUSEMOVE:
        mouse["x"], mouse["y"] = x, y
    elif event == cv2.EVENT_LBUTTONDOWN:
        mouse["down"] = True
        mouse["x"], mouse["y"] = x, y
    elif event == cv2.EVENT_LBUTTONUP:
        mouse["down"] = False
        mouse["x"], mouse["y"] = x, y

# ----------------------------- Welcome screen (typing preserved + top horizontal buttons + bottom bar) -----------------------------
def popup_modal(window_name, text, button_text="OK", error=False):
    cv2.namedWindow(window_name, cv2.WND_PROP_FULLSCREEN)
    cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
    while True:
        modal = np.zeros((CAM_HEIGHT, CAM_WIDTH, 3), dtype=np.uint8)
        overlay = modal.copy()
        cv2.rectangle(overlay, (0,0), (CAM_WIDTH, CAM_HEIGHT), (6,8,10), -1)
        alpha = 0.65
        modal = cv2.addWeighted(overlay, alpha, modal, 1-alpha, 0)

        box_w, box_h = 900, 420
        x0 = (CAM_WIDTH - box_w)//2
        y0 = (CAM_HEIGHT - box_h)//2
        cv2.rectangle(modal, (x0, y0), (x0+box_w, y0+box_h), (36,36,48), -1)
        cv2.rectangle(modal, (x0, y0), (x0+box_w, y0+box_h), (190,190,190), 2)

        lines = text.split("\n")
        ty = y0 + 60
        for line in lines:
            (tw,th),_ = cv2.getTextSize(line, cv2.FONT_HERSHEY_SIMPLEX, 0.86, 2)
            tx = x0 + (box_w - tw)//2
            cv2.putText(modal, line, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.86, COLOR_WHITE, 2, cv2.LINE_AA)
            ty += 38

        bx = x0 + (box_w - 220)//2
        by = y0 + box_h - 90
        draw_button(modal, button_text, (bx,by), size=(220,56), color_bg=(30,160,60) if not error else (160,30,30))
        center_text(modal, "Press ENTER to close", y0+box_h-14, COLOR_PLATINUM, 0.6, 1)
        cv2.imshow(window_name, modal)
        k = cv2.waitKey(30) & 0xFF
        if k == 13 or k == 27:
            break

def welcome_screen(window_name):
    cv2.namedWindow(window_name, cv2.WND_PROP_FULLSCREEN)
    cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
    cv2.setMouseCallback(window_name, welcome_mouse)

    messages = [
        {"text":"[ AirDash Professional V3 ] ", "pos":(CAM_WIDTH//2,CAM_HEIGHT//2-100), "size":2.5, "color":COLOR_CYAN, "wait":0.5},
        {"text":"[ Tactical Dashboard System with Motion & Sound Analysis ] ", "pos":(CAM_WIDTH//2,CAM_HEIGHT//2-30), "size":0.7, "color":COLOR_GREEN, "wait":1.0},
        {"text":"[ Designed by Amir Hossein Amani ] ", "pos":(CAM_WIDTH//2,CAM_HEIGHT//2+7), "size":0.7, "color":COLOR_PURPLE, "wait":1.0},
        {"text":"Press ENTER to start your journey :) ", "pos":(CAM_WIDTH//2,CAM_HEIGHT//2+40), "size":0.7, "color":COLOR_GREEN, "wait":0.5}
    ]

    btn_labels = ["Skip Intro","Visit Website","Contact","Program Guide","About Creator"]
    btn_positions = []
    total_w = len(btn_labels)*240 + (len(btn_labels)-1)*20
    start_x = (CAM_WIDTH - total_w)//2
    y_top = 30
    for i,label in enumerate(btn_labels):
        x = start_x + i*(240+20)
        btn_positions.append((label,(x,y_top)))

    website_url = "https://virgool.io/@m_77898233"
    contact_email = "a42464849@gmail.come"

    progress_start = time.time()
    lights_on = False
    glow = 0.0

    for msg in messages:
        for i in range(0, int(len(msg["text"])*2)):
            disp = np.zeros((CAM_HEIGHT, CAM_WIDTH, 3), dtype=np.uint8)
            for r in range(CAM_HEIGHT):
                a = r/CAM_HEIGHT
                disp[r,:,:] = (np.array([4,8,20])*(1-a) + np.array([10,30,40])*a).astype(np.uint8)
            mx,my = mouse["x"], mouse["y"]
            clicked = False
            if mouse["down"]:
                clicked = True
                mouse["down"] = False

            for label,(bx,by) in btn_positions:
                hover = (mx>=bx and mx<=bx+240 and my>=by and my<=by+54)
                bg = (70,130,180) if hover else (30,70,110)
                if label=="Skip Intro":
                    bg = (40,120,40) if hover else (20,80,30)
                draw_button(disp, label, (bx,by), size=(240,54), color_bg=bg)
                if hover and clicked:
                    if label=="Skip Intro":
                        for _ in range(8):
                            lights_on = not lights_on
                            time.sleep(0.05)
                        return True
                    elif label=="Visit Website":
                        try:
                            webbrowser.open(website_url, new=2)
                        except:
                            pass
                    elif label=="Contact":
                        popup_modal(window_name, f"Contact Me\n\nContact: {contact_email}\nTelegram: @amirhoossein_amani\nEitaa: @amirhoossein_amani\n\nId be happy to help :)", "Close")
                    elif label=="Program Guide":
                        guide_text = (
                            "Program Guide\n\n"
                            "- Press ENTER to begin.\n"
                            "- Skip Intro will jump directly to login.\n"
                            "- Visit Website opens the creator's page.\n"
                            "- Contact shows provided email.\n"
                            "- About Creator shows author info.\n\n"
                            
                        )
                        popup_modal(window_name, guide_text, "Close")
                    elif label=="About Creator":
                        popup_modal(window_name, "About the Creator\n\nI am Amir Hossein Amani\n\n- curious and always exploring new ideas -\n- a writer who loves sharing thoughts -\n- inspired and always striving to grow -", "Close")

            txt = msg["text"][:i//2]
            (text_w,text_h),_ = cv2.getTextSize(txt,cv2.FONT_HERSHEY_DUPLEX,msg["size"],2)
            pos = (msg["pos"][0]-text_w//2,msg["pos"][1]+text_h//2)
            cv2.putText(disp,txt,pos,cv2.FONT_HERSHEY_DUPLEX,msg["size"],msg["color"],2,cv2.LINE_AA)

            bar_w = int(CAM_WIDTH * 0.6)
            bar_h = 22
            bar_x = (CAM_WIDTH - bar_w)//2
            bar_y = int(CAM_HEIGHT * 0.86)
            cv2.rectangle(disp,(bar_x-2,bar_y-2),(bar_x+bar_w+2,bar_y+bar_h+2),(60,60,60),-1)
            cv2.rectangle(disp,(bar_x,bar_y),(bar_x+bar_w,bar_y+bar_h),(30,30,30),-1)
            progress = ((time.time() - progress_start) % 24.0) / 24.0
            fill = int(bar_w * progress)
            cv2.rectangle(disp,(bar_x,bar_y),(bar_x+fill,bar_y+bar_h),(0,180,255),-1)
            center_text(disp, "Loading Programming...", bar_y-13, COLOR_YELLOW, 0.7, 2)

            glow += 0.12
            g = (np.sin(glow) * 0.5 + 0.5)
            glow_color = (int(60 + 190*g), int(120 + 135*g), int(140 + 115*g))
            center_text(disp, "Press ENTER to Start", int(CAM_HEIGHT*0.72), glow_color, 1.1, 3)

            bulb_count = 10
            bx0 = int(CAM_WIDTH*0.22)
            by_bulb = 150
            for bi in range(bulb_count):
                bx = bx0 + bi*80
                ph = (time.time()*2 + bi) % 2.0
                alpha = 0.25 + 0.75*(np.sin(ph*3.14) * 0.5 + 0.5)
                if lights_on:
                    col = (int(255*alpha), int(180*alpha), int(80*alpha))
                else:
                    col = (int(30*alpha), int(30*alpha), int(30*alpha))
                cv2.circle(disp, (bx, by_bulb), 16, col, -1)
                cv2.circle(disp, (bx, by_bulb), 16, (20,20,20), 2)

            center_text(disp, "A . H . A", CAM_HEIGHT-30, COLOR_PLATINUM, 1.0, 2)

            cv2.imshow(window_name, disp)
            key = cv2.waitKey(40) & 0xFF
            if key == 13:
                for _ in range(8):
                    lights_on = not lights_on
                    time.sleep(0.05)
                return True
            elif key == 27:
                return False

        time.sleep(msg["wait"])

    while True:
        disp = np.zeros((CAM_HEIGHT, CAM_WIDTH, 3), dtype=np.uint8)
        for r in range(CAM_HEIGHT):
            a = r/CAM_HEIGHT
            disp[r,:,:] = (np.array([4,8,20])*(1-a) + np.array([10,30,40])*a).astype(np.uint8)

        mx,my = mouse["x"], mouse["y"]
        clicked = False
        if mouse["down"]:
            clicked = True
            mouse["down"] = False
        for label,(bx,by) in btn_positions:
            hover = (mx>=bx and mx<=bx+240 and my>=by and my<=by+54)
            bg = (70,130,180) if hover else (30,70,110)
            if label=="Skip Intro":
                bg = (40,120,40) if hover else (20,80,30)
            draw_button(disp, label, (bx,by), size=(240,54), color_bg=bg)
            if hover and clicked:
                if label=="Skip Intro":
                    for _ in range(8):
                        time.sleep(0.03)
                    return True
                elif label=="Visit Website":
                    try:
                        webbrowser.open(website_url, new=2)
                    except:
                        pass
                elif label=="Contact":
                    popup_modal(window_name, f"Contact Me\n\nContact: {contact_email}\nTelegram: @amirhoossein_amani\nEitaa: @amirhoossein_amani\n\nId be happy to help :)", "Close")
                elif label=="Program Guide":
                    guide_text = (
                        "Program Guide\n\n"
                        "- Press ENTER to begin.\n"
                        "- Skip Intro will jump directly to login.\n"
                        "- Visit Website opens the creator's page.\n"
                        "- Contact shows provided email.\n"
                        "- About Creator shows author info.\n\n"
                        
                    )
                    popup_modal(window_name, guide_text, "Close")
                elif label=="About Creator":
                    popup_modal(window_name, "About the Creator\n\nI am Amir Hossein Amani\n\n- curious and always exploring new ideas -\n- a writer who loves sharing thoughts -\n- inspired and always striving to grow -", "Close")


        for msg in messages:
            txt = msg["text"]
            (text_w,text_h),_ = cv2.getTextSize(txt,cv2.FONT_HERSHEY_DUPLEX,msg["size"],2)
            pos = (msg["pos"][0]-text_w//2,msg["pos"][1]+text_h//2)
            cv2.putText(disp,txt,pos,cv2.FONT_HERSHEY_DUPLEX,msg["size"],msg["color"],2,cv2.LINE_AA)

        bar_w = int(CAM_WIDTH * 0.6)
        bar_h = 22
        bar_x = (CAM_WIDTH - bar_w)//2
        bar_y = int(CAM_HEIGHT * 0.86)
        cv2.rectangle(disp,(bar_x-2,bar_y-2),(bar_x+bar_w+2,bar_y+bar_h+2),(60,60,60),-1)
        cv2.rectangle(disp,(bar_x,bar_y),(bar_x+bar_w,bar_y+bar_h),(30,30,30),-1)
        progress = ((time.time() - progress_start) % 12.0) / 12.0
        fill = int(bar_w * progress)
        cv2.rectangle(disp,(bar_x,bar_y),(bar_x+fill,bar_y+bar_h),(0,180,255),-1)
        center_text(disp, "Loading Programming...", bar_y-13, COLOR_YELLOW, 0.7, 2)

        glow += 0.12
        g = (np.sin(glow) * 0.5 + 0.5)
        glow_color = (int(60 + 190*g), int(120 + 135*g), int(140 + 115*g))
        center_text(disp, "Press ENTER to Start", int(CAM_HEIGHT*0.72), glow_color, 1.1, 3)

        center_text(disp, "A . H . A", CAM_HEIGHT-30, COLOR_PLATINUM, 1.0, 2)

        cv2.imshow(window_name, disp)
        key = cv2.waitKey(50) & 0xFF
        if key == 13:
            return True
        elif key == 27:
            return False

# ----------------------------- Authentication screen (single password only) -----------------------------
def authentication_screen(window_name):
    CORRECT_PASS = "0150918828"

    cv2.namedWindow(window_name, cv2.WND_PROP_FULLSCREEN)
    cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    input_pass = ""
    active = "pass"

    while True:
        frame = np.zeros((CAM_HEIGHT, CAM_WIDTH, 3), dtype=np.uint8)
        for r in range(CAM_HEIGHT):
            a = r/CAM_HEIGHT
            frame[r,:,:] = (np.array([4,8,16])*(1-a) + np.array([8,18,28])*a).astype(np.uint8)

        center_text(frame, "Welcome to the Program Management Panel", int(CAM_HEIGHT*0.28), COLOR_CYAN, 1.4, 3)
        center_text(frame, "Please enter the password to access the system", int(CAM_HEIGHT*0.34), COLOR_PLATINUM, 0.8, 1)

        box_w = 760
        bx = (CAM_WIDTH - box_w)//2
        by = int(CAM_HEIGHT*0.5)

        cv2.rectangle(frame, (bx-6, by-44), (bx+box_w+6, by+44), (26,26,32), -1)
        cv2.rectangle(frame, (bx-6, by-44), (bx+box_w+6, by+44), (200,200,200), 2)
        cv2.putText(frame, "Password", (bx+12, by-56), cv2.FONT_HERSHEY_SIMPLEX, 0.75, COLOR_PLATINUM, 2, cv2.LINE_AA)

        disp_pass = "*" * len(input_pass)
        cv2.putText(frame, disp_pass, (bx+16, by+12), cv2.FONT_HERSHEY_SIMPLEX, 1.0, COLOR_WHITE, 2, cv2.LINE_AA)
        cv2.rectangle(frame, (bx-6, by-44), (bx+box_w+6, by+44), (80,160,255), 2)

        center_text(frame, "A . H . A", CAM_HEIGHT-30, COLOR_YELLOW, 1.0, 2)
        center_text(frame, "Press ENTER to submit. ESC to exit.", int(CAM_HEIGHT*0.82), COLOR_PLATINUM, 0.6, 1)

        cv2.imshow(window_name, frame)
        k = cv2.waitKey(0)

        if k == 27:
            return False
        elif k == 13:
            if input_pass == CORRECT_PASS:
                popup_modal(window_name, "*** WELCOME ***\n\nHELLO AMIR HOSSEIN AMANI\n\n Authentication successful.\nYou may now proceed to the main dashboard.\nPress [ENTER] or click [Enter Program] to continue.", "Enter Program")
                return True
            else:
                # Danger-like behavior: 3s continuous beep and show Access Denied modal
                play_beep_async(count=1, danger=True)
                popup_modal(window_name, "!!! ACCESS DENIED !!!\n\n The password you entered is incorrect.\nPlease verify your credentials and try again.\nAccess is restricted until a valid password is provided.", "Try Again", error=True)
                input_pass = ""
        elif k == 8 or k == 127:
            input_pass = input_pass[:-1]
        else:
            try:
                ch = chr(k)
                if ch.isprintable():
                    input_pass += ch
            except:
                pass

# ----------------------------- Dashcam main (unchanged functionality) -----------------------------
def dashcam_main(camera_index=None):
    def select_camera():
        available_cams = []
        for i in range(5):
            cap = cv2.VideoCapture(i, cv2.CAP_DSHOW)
            if cap.isOpened():
                available_cams.append(i)
                cap.release()
        if not available_cams:
            print("No camera found!")
            return None
        print("Available cameras:", available_cams)
        choice = available_cams[0]
        if len(available_cams)>1:
            try:
                choice = int(input(f"Select camera from {available_cams} (default={available_cams[0]}): ") or available_cams[0])
                if choice not in available_cams:
                    choice = available_cams[0]
            except:
                choice = available_cams[0]
        return choice

    if camera_index is None:
        camera_index = select_camera()
        if camera_index is None:
            return

    window_name = "Smart Dashcam Minimal"
    cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
    cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        print(f"Cannot open camera: {camera_index}")
        return

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAM_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAM_HEIGHT)
    ret, frame = cap.read()
    if not ret:
        print("Failed to read from camera.")
        cap.release()
        return

    backSub = cv2.createBackgroundSubtractorMOG2(history=BG_HISTORY,varThreshold=BG_THRESH,detectShadows=True)
    frame_buffer = deque(maxlen=BUFFER_SIZE)
    last_event_time=0
    movement_count=0
    paused=False
    start_time = time.time()
    heartbeat_data = deque([50]*100,maxlen=100)

    print("AirDash Professional V3 started. Keys: q=quit, s=snapshot, p=pause/resume")

    while True:
        if not paused:
            ret, frame = cap.read()
            if not ret: break
            frame = cv2.resize(frame,(CAM_WIDTH,CAM_HEIGHT))
        else:
            time.sleep(0.05)
            continue

        frame_buffer.append(frame.copy())
        fgmask = backSub.apply(frame)
        _, fgmask = cv2.threshold(fgmask,254,255,cv2.THRESH_BINARY)
        fgmask = cv2.medianBlur(fgmask,5)
        contours,_ = cv2.findContours(fgmask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)

        motion_boxes=[]
        frame_area = CAM_WIDTH*CAM_HEIGHT
        danger=False
        danger_reason=""
        for cnt in contours:
            a = cv2.contourArea(cnt)
            if a<MIN_MOTION_AREA: continue
            x,y,w,h = cv2.boundingRect(cnt)
            motion_boxes.append((x,y,w,h,a))
            if a/frame_area>DANGER_AREA_THRESHOLD:
                danger=True
                danger_reason="DANGER! APPROACHING OBJECT!"

        # --- NEW: trigger buzzer behavior based on motion_boxes and danger ---
        # If danger -> continuous 3s beep; else if N boxes -> N short beeps (clamped)
        if danger:
            # Ensure we only play danger beep once per detection moment (play_beep_async has cooldown)
            play_beep_async(count=1, danger=True)
        else:
            n_boxes = len(motion_boxes)
            if n_boxes > 0:
                # play n short beeps (clamped inside play_beep_async)
                play_beep_async(count=n_boxes, danger=False)
            # if n_boxes == 0 -> no sound (do nothing)

        # -------------------- rest of original processing (unchanged) --------------------
        roi=frame[int(CAM_HEIGHT*0.5):,:]
        gray_roi=cv2.cvtColor(roi,cv2.COLOR_BGR2GRAY)
        blur=cv2.GaussianBlur(gray_roi,(5,5),0)
        edges=cv2.Canny(blur,50,150)
        lines=cv2.HoughLinesP(edges,1,np.pi/180,60,minLineLength=80,maxLineGap=50)

        heartbeat_value = 50 + 25*np.sin(time.time()*3) + 5*np.random.randn()
        heartbeat_data.append(int(heartbeat_value))

        disp = frame.copy()
        overlay = disp.copy()
        cv2.rectangle(overlay,(0,0),(CAM_WIDTH,60),(4,8,20),-1)
        cv2.addWeighted(overlay,0.35,disp,0.65,0,disp)

        colors=[COLOR_ORANGE,COLOR_BLUE,COLOR_PURPLE,COLOR_RED]
        for i,(x,y,w,h,a) in enumerate(motion_boxes):
            c=colors[i%4]
            cv2.rectangle(disp,(x,y),(x+w,y+h),c,2)
            cv2.putText(disp,f"MOTION {int(a)}",(x,y-8),cv2.FONT_HERSHEY_SIMPLEX,0.6,c,2)

        if lines is not None:
            for l in lines:
                x1,y1,x2,y2 = l[0]
                cv2.line(disp,(x1,int(CAM_HEIGHT*0.5)+y1),(x2,int(CAM_HEIGHT*0.5)+y2),COLOR_GREEN,3)

        if danger:
            cv2.putText(disp,danger_reason,(CAM_WIDTH//2-320,400),cv2.FONT_HERSHEY_DUPLEX,1.5,COLOR_RED,3)

        cv2.putText(disp,f"AirDash Professional V3 - Events: {movement_count}",(20,40),cv2.FONT_HERSHEY_DUPLEX,0.8,COLOR_CYAN,2)
        cv2.putText(disp,f" [ A . H . A ] ",(540,40),cv2.FONT_HERSHEY_DUPLEX,0.8,COLOR_GREEN,2)
        cv2.putText(disp,f" [ Results page ] ",(30,530),cv2.FONT_HERSHEY_DUPLEX,0.6,COLOR_CYAN,2)
        cv2.putText(disp,f" ... [ Amir Hossein Amani ] ... ",(490,690),cv2.FONT_HERSHEY_DUPLEX,0.6,COLOR_GREEN,2)
        cv2.putText(disp,f"General radar",(47,130),cv2.FONT_HERSHEY_SIMPLEX,0.6,COLOR_CYAN,2)
        elapsed=int(time.time()-start_time)
        cv2.putText(disp,f"Time: {elapsed}s",(CAM_WIDTH-170,40),cv2.FONT_HERSHEY_SIMPLEX,0.7,COLOR_WHITE,2)
        cv2.putText(disp,f"FPS: {10:.1f} (Target {10})  Events: {movement_count}",(CAM_WIDTH-520,40),cv2.FONT_HERSHEY_SIMPLEX,0.6,(200,255,220),1,cv2.LINE_AA)

        for i,y in enumerate(heartbeat_data):
            x_pos = 10+i*2
            y_pos = CAM_HEIGHT-609 - y//2
            if 0 <= x_pos < CAM_WIDTH and 0 <= y_pos < CAM_HEIGHT:
                cv2.line(disp,(x_pos,CAM_HEIGHT-609),(x_pos,y_pos),COLOR_RED,2)

        if motion_boxes and (time.time()-last_event_time)>EVENT_COOLDOWN:
            movement_count+=1
            last_event_time=time.time()
            tag=f"event_{movement_count}"
            save_snapshot(frame,tag)

        key=cv2.waitKey(1)&0xFF
        if key==ord('q'):
            break
        elif key==ord('s'):
            save_snapshot(frame,"manual")
        elif key==ord('p'):
            paused=not paused

        danger = False
        danger_reason = ""
        for (x,y,w,h,a) in motion_boxes:
            if a / frame_area > DANGER_AREA_THRESHOLD:
                danger = True
                danger_reason = "Large approaching object"
                break
            if (w * h) / frame_area > DANGER_AREA_THRESHOLD:
                danger = True
                danger_reason = "Close object"
                break

        if motion_boxes and (time.time() - last_event_time) > EVENT_COOLDOWN:
            movement_count += 1
            last_event_time = time.time()
            tag = f"event_{movement_count}"
            snap_path = save_snapshot(frame, tag)
            future_frames = []
            future_n = int(1.5 * FPS)
            for i in range(future_n):
                ret2, f2 = cap.read()
                if not ret2:
                    break
                f2 = cv2.resize(f2, (CAM_WIDTH,CAM_HEIGHT))
                future_frames.append(f2)
                frame_buffer.append(f2)
            clip_frames = list(frame_buffer)[-BUFFER_SIZE:]
            clip_frames.extend(future_frames)
            clip_path = save_clip(clip_frames, tag)
            print(f"[EVENT] {tag} saved: snapshot={snap_path}, clip={clip_path}")

        mask_small = cv2.cvtColor(fgmask, cv2.COLOR_GRAY2BGR)
        mask_small = cv2.resize(mask_small, (240,170))
        bottom_margin = 10
        disp[CAM_HEIGHT-170-bottom_margin : CAM_HEIGHT-bottom_margin, 10:10+240] = mask_small

        cv2.imshow(window_name, disp)

    cap.release()
    cv2.destroyAllWindows()
    print("Exit. Events saved at:",OUT_DIR.resolve())

# ----------------------------- Main entry -----------------------------
def main():
    win = "AirDash Pro V4"
    ok = welcome_screen(win)
    if not ok:
        print("Exited at welcome.")
        cv2.destroyAllWindows()
        return

    auth_ok = authentication_screen(win)
    if not auth_ok:
        print("Auth failed or exited.")
        cv2.destroyAllWindows()
        return

    cv2.destroyAllWindows()
    dashcam_main()

if __name__ == "__main__":
    main()

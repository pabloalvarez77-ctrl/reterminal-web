#!/usr/bin/env python3
"""
Servidor Definitivo para reTerminal E1002 (Spectra 6)
- Estación Meteorológica fija: Aeroparque Jorge Newbery (SABE, -34.5586, -58.4164) con respaldo METAR oficial (aviationweather.gov)
- Paleta estricta de los 6 colores primarios Spectra 6 (#FFFFFF, #000000, #D60000, #008833, #0044CC, #FFCC00)
- Cálculo y visualización de ETA con Google Maps API:
  * Solo activo de Lunes a Viernes entre las 15:00 y las 19:00 hs (fuera de esa ventana no consume API y entran 6 citas)
  * Origen: BITALI, Planta Industrial Talar -> Destino: Iberá 3544, CABA
  * Barra de 1 sola fila al pie del panel izquierdo con silueta de Ford Bronco Sport dinámica (Verde/Roja según congestión)
- Exclusión total de "Tiempo de concentración" (libre en timeline y omitido en citas)
- Timeline de 8 a 17 hs: 8px de alto, Negro/Blanco, marcas cada 1h, etiquetas cada 3h y marcador actual en Rojo
- Citas (Propuesta A): Horario y título al mismo nivel en 13px negrita, ventana de permanencia de 45 min
- Finanzas: 6 activos con velas de 60 días, variación con % garantizado
- Generación atómica y sincronizada (<5 ms) en /dashboard.png y /
"""

import http.server
import socketserver
import json
import urllib.request
import urllib.parse
import re
import os
import time
import gzip
import threading
import math
import io
import base64
import calendar
from datetime import datetime, timedelta, timezone
from PIL import Image, ImageDraw, ImageFont

PORT = int(os.environ.get("PORT", 5000))

# URL directa oficial de Outlook / Office 365 (Bitali)
ICAL_URL = os.environ.get(
    "ICAL_URL",
    "https://outlook.office365.com/owa/calendar/4ebd49ac2ad843ee9cc8519536437d40@bitali.com/dc1dbade01494a418a37e61fda7f3e7b6471521803256032760/calendar.ics"
)

# Google Sheet 'Activos' de Pablo
SHEET_ID = "1t1l4MjlXuid0ljh2zZuUC-5mAyHVZyQUrjV-NtfXKx4"
SHEET_CSV_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv"

# Google Maps API Key y Trayecto Trabajo -> Casa
GOOGLE_MAPS_API_KEY = os.environ.get("GOOGLE_MAPS_API_KEY", "")
# Coordenadas exactas de Bitali y dirección de Iberá (extraídas de Google Maps)
TRAFFIC_ORIGIN = "-34.4725309,-58.6749598"
TRAFFIC_DESTINATION = "Iberá 3544, C1430AVF, CABA"

# Coordenadas exactas Estación Meteorológica Aeroparque Jorge Newbery (SABE)
AEROPARQUE_LAT = "-34.5586"
AEROPARQUE_LON = "-58.4164"

# Exclusiones de títulos solicitadas por el usuario
EXCLUDED_TITLES = [
    "tiempo de concentración",
    "tiempo de concentracion",
    "focus time"
]

# Memoria RAM compartida
CACHE_LOCK = threading.Lock()
INITIAL_READY = threading.Event()
CALENDAR_CACHE = {"events": [], "today_all_events": [], "timestamp": 0}
FINANCE_CACHE = {"data": [], "timestamp": 0}
WEATHER_CACHE = {"data": None, "debug": {}, "timestamp": 0}
TRAFFIC_CACHE = {"data": None, "debug": {}, "timestamp": 0}
IMAGE_CACHE = {"bytes": None, "b64": "", "timestamp": 0}

def get_font(size):
    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf",
        "C:\\Windows\\Fonts\\arial.ttf"
    ]
    for p in font_paths:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()

def is_traffic_window(dt):
    """Solo activo de Lunes a Viernes entre las 15:00 y las 19:00 hs (hardcodeado)"""
    is_weekday = (0 <= dt.weekday() <= 4)
    is_in_hours = (15 <= dt.hour < 19) or (dt.hour == 19 and dt.minute == 0)
    return is_weekday and is_in_hours

def draw_cloud_shape(draw, cx, cy, r=10, fill_color="#FFFFFF", outline_color="#000000", ow=2):
    """
    Dibuja una nube estilizada de 3 lóbulos suaves con base plana redondeada,
    contorno negro nítido y relleno blanco puro (sin costuras ni líneas internas).
    """
    scale = r / 10.0
    ow_val = max(1, ow)
    lx, ly, lr = cx - int(6.0 * scale), cy + int(1.0 * scale), int(5.0 * scale)
    mx, my, mr = cx - int(0.5 * scale), cy - int(2.5 * scale), int(7.0 * scale)
    rx, ry, rr = cx + int(6.0 * scale), cy + int(1.5 * scale), int(4.5 * scale)
    
    by_bot = cy + int(6.0 * scale)
    by_top = cy
    bx_left = lx - lr
    bx_right = rx + rr
    rad_base = max(int(2.5 * scale), 2)
    
    # 1. Silueta externa negra (outline)
    draw.ellipse([lx - lr, ly - lr, lx + lr, ly + lr], fill=outline_color)
    draw.ellipse([mx - mr, my - mr, mx + mr, my + mr], fill=outline_color)
    draw.ellipse([rx - rr, ry - rr, rx + rr, ry + rr], fill=outline_color)
    draw.rounded_rectangle([bx_left, by_top, bx_right, by_bot], radius=rad_base, fill=outline_color)
    
    # 2. Relleno interno blanco puro sin artefactos
    draw.ellipse([lx - lr + ow_val, ly - lr + ow_val, lx + lr - ow_val, ly + lr - ow_val], fill=fill_color)
    draw.ellipse([mx - mr + ow_val, my - mr + ow_val, mx + mr - ow_val, my + mr - ow_val], fill=fill_color)
    draw.ellipse([rx - rr + ow_val, ry - rr + ow_val, rx + rr - ow_val, ry + rr - ow_val], fill=fill_color)
    draw.rounded_rectangle([bx_left + ow_val, by_top + ow_val, bx_right - ow_val, by_bot - ow_val], radius=max(rad_base - ow_val, 1), fill=fill_color)
    draw.rectangle([lx + ow_val, by_top, rx - ow_val, by_bot - ow_val], fill=fill_color)

def draw_weather_icon(draw, code, cx, cy, r=7, is_day=True):
    """Paleta pura Spectra 6 con mapeo exhaustivo de todos los codigos WMO de Open-Meteo (sin 'else' ciego)"""
    # Normalizar codigo nulo o invalido
    if code is None:
        code = 1 if is_day else 0

    # 1. Cielo claro / despejado / mayormente despejado (WMO 0, 1)
    if code in (0, 1):
        if not is_day:
            # Luna creciente (#FFCC00)
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill="#FFCC00", outline="#000000", width=2 if r > 7 else 1)
            draw.ellipse([cx - r + 5, cy - r - 2, cx + r + 3, cy + r - 2], fill="#FFFFFF", outline="#000000", width=2 if r > 7 else 1)
            draw.ellipse([cx - r + 6, cy - r - 1, cx + r + 2, cy + r - 3], fill="#FFFFFF")
        else:
            # Sol (#FFCC00) con 8 rayos nítidos
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill="#FFCC00", outline="#000000", width=2 if r > 7 else 1)
            num_rays = 8
            for i in range(num_rays):
                angle = i * (2 * math.pi / num_rays)
                x1 = cx + (r + 2) * math.cos(angle)
                y1 = cy + (r + 2) * math.sin(angle)
                x2 = cx + (r + 5 if r > 7 else r + 4) * math.cos(angle)
                y2 = cy + (r + 5 if r > 7 else r + 4) * math.sin(angle)
                draw.line([int(x1), int(y1), int(x2), int(y2)], fill="#000000", width=2 if r > 7 else 1)

    # 2. Parcialmente nublado (WMO 2)
    elif code == 2:
        sun_r = int(r * 0.7)
        sun_cx, sun_cy = cx - int(r * 0.35), cy - int(r * 0.35)
        draw.ellipse([sun_cx - sun_r, sun_cy - sun_r, sun_cx + sun_r, sun_cy + sun_r], fill="#FFCC00", outline="#000000", width=1)
        if r > 7:
            for angle in [-math.pi/2, -3*math.pi/4, -math.pi, -math.pi/4]:
                x1 = sun_cx + (sun_r + 2) * math.cos(angle)
                y1 = sun_cy + (sun_r + 2) * math.sin(angle)
                x2 = sun_cx + (sun_r + 4) * math.cos(angle)
                y2 = sun_cy + (sun_r + 4) * math.sin(angle)
                draw.line([int(x1), int(y1), int(x2), int(y2)], fill="#000000", width=1)
        draw_cloud_shape(draw, cx + int(r * 0.2), cy + int(r * 0.2), r=int(r * 0.85), ow=1)

    # 3. Cubierto / Nublado / Niebla (WMO 3, 45, 48)
    elif code in (3, 45, 48):
        ow = 2 if r >= 9 else 1
        draw_cloud_shape(draw, cx, cy, r=r, ow=ow)

    # 4. Tormentas electricas con o sin granizo (WMO 95, 96, 99)
    elif code in (95, 96, 99) or code > 90:
        ow = 2 if r >= 9 else 1
        draw_cloud_shape(draw, cx, cy - 3, r=int(r * 0.9), ow=ow)
        draw.polygon([
            (cx - 2, cy + 2), (cx + 3, cy + 2), (cx, cy + 6),
            (cx + 4, cy + 6), (cx - 3, cy + 13), (cx - 1, cy + 7), (cx - 4, cy + 7)
        ], fill="#FFCC00", outline="#000000")

    # 5. Precipitaciones liquidas: Llovizna, lluvia y chaparrones (WMO 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82)
    elif (50 <= code <= 69) or (80 <= code <= 82):
        ow = 2 if r >= 9 else 1
        draw_cloud_shape(draw, cx, cy - 3, r=int(r * 0.9), ow=ow)
        drop_len = 5 if r > 7 else 3
        draw.line([cx - 4, cy + 4, cx - 6, cy + 4 + drop_len], fill="#0044CC", width=1)
        draw.line([cx + 1, cy + 4, cx - 1, cy + 4 + drop_len], fill="#0044CC", width=1)
        draw.line([cx + 6, cy + 4, cx + 4, cy + 4 + drop_len], fill="#0044CC", width=1)

    # 6. Precipitaciones solidas: Nieve, granizo blando, chubascos de nieve (WMO 71, 73, 75, 77, 85, 86)
    elif (70 <= code <= 79) or (85 <= code <= 86):
        ow = 2 if r >= 9 else 1
        draw_cloud_shape(draw, cx, cy - 3, r=int(r * 0.9), ow=ow)
        # Copos de nieve / cristales (#0044CC)
        draw.line([cx - 4, cy + 5, cx - 4, cy + 9], fill="#0044CC", width=1)
        draw.line([cx - 6, cy + 7, cx - 2, cy + 7], fill="#0044CC", width=1)
        draw.line([cx + 4, cy + 5, cx + 4, cy + 9], fill="#0044CC", width=1)
        draw.line([cx + 2, cy + 7, cx + 6, cy + 7], fill="#0044CC", width=1)

    # 7. Respaldo estricto de seguridad para cualquier codigo desconocido (Sol de dia / Luna de noche)
    elif not is_day:
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill="#FFCC00", outline="#000000", width=2 if r > 7 else 1)
        draw.ellipse([cx - r + 5, cy - r - 2, cx + r + 3, cy + r - 2], fill="#FFFFFF", outline="#000000", width=2 if r > 7 else 1)
        draw.ellipse([cx - r + 6, cy - r - 1, cx + r + 2, cy + r - 3], fill="#FFFFFF")
    else:
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill="#FFCC00", outline="#000000", width=2 if r > 7 else 1)
        for i in range(8):
            angle = i * (2 * math.pi / 8)
            x1 = cx + (r + 2) * math.cos(angle)
            y1 = cy + (r + 2) * math.sin(angle)
            x2 = cx + (r + 5 if r > 7 else r + 4) * math.cos(angle)
            y2 = cy + (r + 5 if r > 7 else r + 4) * math.sin(angle)
            draw.line([int(x1), int(y1), int(x2), int(y2)], fill="#000000", width=2 if r > 7 else 1)

def draw_ford_bronco(draw, x, y, body_color="#008833"):
    """Dibuja la silueta todoterreno de una Ford Bronco Sport (28x16 px)"""
    # Barras de techo longitudinales (Roof Rails)
    draw.line([x + 6, y, x + 20, y], fill="#000000", width=1)
    draw.line([x + 8, y, x + 8, y + 2], fill="#000000", width=1)
    draw.line([x + 18, y, x + 18, y + 2], fill="#000000", width=1)

    # Carrocería estilo Bronco (Boxy SUV)
    draw.polygon([
        (x + 2, y + 5),   # Esquina trasera superior
        (x + 5, y + 2),   # Luneta
        (x + 20, y + 2),  # Techo safari plano
        (x + 23, y + 5),  # Parabrisas inclinado
        (x + 28, y + 5),  # Capó horizontal
        (x + 28, y + 10), # Parrilla delantera vertical
        (x + 1, y + 10),  # Paragolpes trasero
        (x + 1, y + 5)    # Portón vertical
    ], fill=body_color, outline="#000000")

    # Ventanillas laterales cuadradas (blanco puro)
    draw.polygon([(x + 4, y + 5), (x + 6, y + 3), (x + 10, y + 3), (x + 10, y + 5)], fill="#FFFFFF", outline="#000000")
    draw.polygon([(x + 12, y + 5), (x + 12, y + 3), (x + 18, y + 3), (x + 20, y + 5)], fill="#FFFFFF", outline="#000000")

    # Zócalo en negro
    draw.rectangle([x + 1, y + 10, x + 28, y + 11], fill="#000000")

    # Neumáticos All-Terrain grandes con mayor despeje
    draw.ellipse([x + 4, y + 9, x + 10, y + 15], fill="#000000")
    draw.ellipse([x + 6, y + 11, x + 8, y + 13], fill="#FFFFFF")
    draw.ellipse([x + 19, y + 9, x + 25, y + 15], fill="#000000")
    draw.ellipse([x + 21, y + 11, x + 23, y + 13], fill="#FFFFFF")

    # Ópticas: faro delantero redondo (amarillo) y luz trasera (roja)
    draw.rectangle([x + 27, y + 6, x + 28, y + 8], fill="#FFCC00")
    draw.rectangle([x + 1, y + 6, x + 2, y + 8], fill="#D60000")

def get_tickers_from_sheet():
    try:
        req = urllib.request.Request(
            SHEET_CSV_URL,
            headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            lines = resp.read().decode('utf-8', errors='ignore').splitlines()

        tickers = []
        for line in lines:
            val = line.split(",")[0].strip().replace('"', '').replace("'", "")
            if not val or val.lower() in ("ticker", "activo", "symbol", "activos"):
                continue
            display_label = val
            api_sym = val
            if val.upper() == "BRK.B":
                api_sym = "BRK-B"
            elif val.upper() == "BTC":
                api_sym = "BTC-USD"

            tickers.append({"sym": api_sym, "label": display_label, "name": display_label})
            if len(tickers) == 6:
                break
        return tickers
    except Exception as e:
        print(f"[BG FINANCE] Error al leer Google Sheet: {e}")
        return []

def update_finance_data_sync():
    tickers = get_tickers_from_sheet()
    if not tickers:
        return

    results = []
    headers = {'User-Agent': 'Mozilla/5.0'}

    for t in tickers:
        sym = t["sym"]
        label = t.get("label", sym)
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=3mo"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode())
                result = data["chart"]["result"][0]
                meta = result["meta"]
                
                price = meta.get("regularMarketPrice", 0)
                raw_name = meta.get("shortName") or meta.get("symbol") or label
                short_name = str(raw_name) if raw_name else label
                
                quote = result.get("indicators", {}).get("quote", [{}])[0]
                opens = quote.get("open", [])
                highs = quote.get("high", [])
                lows = quote.get("low", [])
                closes = quote.get("close", [])
                
                valid_candles = []
                for o, h, l, c in zip(opens, highs, lows, closes):
                    if None not in (o, h, l, c) and o > 0 and h > 0 and l > 0 and c > 0:
                        try:
                            valid_candles.append((float(o), float(h), float(l), float(c)))
                        except Exception:
                            pass
                
                prev_close = meta.get("regularMarketPreviousClose")
                if not prev_close or prev_close <= 0:
                    if len(valid_candles) >= 2:
                        prev_close = valid_candles[-2][3]
                    else:
                        prev_close = price
                
                if prev_close and prev_close > 0 and prev_close != price:
                    change_pct = ((price - prev_close) / prev_close) * 100
                else:
                    change_pct = 0.0
                
                up = change_pct >= 0
                sign = "+" if up else ""
                price_str = f"{price:,.2f}" if price >= 1000 else f"{price:.2f}"
                
                results.append({
                    "sym": label, "name": short_name, "price": price_str,
                    "change": f"{sign}{change_pct:.2f}%", "up": up,
                    "candles": valid_candles[-60:]
                })
        except Exception:
            results.append({
                "sym": label, "name": label, "price": "N/A", "change": "0.00%", "up": True,
                "candles": []
            })

    if results:
        with CACHE_LOCK:
            FINANCE_CACHE["data"] = results
            FINANCE_CACHE["timestamp"] = time.time()
        print(f"[BG WORKER] Finanzas actualizadas: {len(results)} activos")

def parse_ical_dt(dt_raw, tz_ba):
    is_z = 'Z' in dt_raw
    clean = re.sub(r'[^0-9T]', '', dt_raw)
    if 'T' in clean:
        dt = datetime.strptime(clean, "%Y%m%dT%H%M%S")
    else:
        dt = datetime.strptime(clean, "%Y%m%d")
        
    if is_z:
        return dt.replace(tzinfo=timezone.utc).astimezone(tz_ba)
    else:
        return dt.replace(tzinfo=tz_ba)

def is_clean_human_name(name):
    if not name:
        return False
    lower = str(name).lower().strip()
    bad_tokens = (
        'thread.', '19_meeting', '19:', 'resource.calendar', 'skype',
        'microsoft teams', 'reunión de microsoft', 'teams meeting'
    )
    if any(x in lower for x in bad_tokens):
        return False
    return len(str(name).strip()) >= 2

def extract_people_from_vevent(raw):
    people = []
    org_line = re.search(r'ORGANIZER[^\r\n]+', raw, re.IGNORECASE)
    if org_line:
        line = org_line.group(0)
        cn = re.search(r';CN=(?:"([^"]+)"|([^;:\r\n]+))', line, re.IGNORECASE)
        if cn:
            cand = str(cn.group(1) or cn.group(2)).strip().replace('"', '')
            if is_clean_human_name(cand) and cand not in people:
                people.append(cand)
        else:
            mail = re.search(r'mailto:([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)', line, re.IGNORECASE)
            if mail:
                em = mail.group(1).strip()
                if is_clean_human_name(em):
                    cand = em.split('@')[0].replace('.', ' ').title()
                    if is_clean_human_name(cand) and cand not in people:
                        people.append(cand)

    for line in re.findall(r'ATTENDEE[^\r\n]+', raw, re.IGNORECASE):
        cn = re.search(r';CN=(?:"([^"]+)"|([^;:\r\n]+))', line, re.IGNORECASE)
        if cn:
            cand = str(cn.group(1) or cn.group(2)).strip().replace('"', '')
            if is_clean_human_name(cand) and cand not in people:
                people.append(cand)
        else:
            mail = re.search(r'mailto:([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)', line, re.IGNORECASE)
            if mail:
                em = mail.group(1).strip()
                if is_clean_human_name(em):
                    cand = em.split('@')[0].replace('.', ' ').title()
                    if is_clean_human_name(cand) and cand not in people:
                        people.append(cand)

    return people

def check_event_rejection_or_cancellation(raw_vevent):
    """
    Determina si un VEVENT de Office 365 / Outlook en modo METHOD:PUBLISH está cancelado o no aceptado.
    Basado estrictamente en la especificación oficial de Microsoft [MS-OXCICAL] y RFC 5545.
    
    En calendarios publicados (METHOD:PUBLISH), la disponibilidad y aceptación del usuario se 
    determina canónicamente por la propiedad MAPI PidLidBusyStatus, exportada como X-MICROSOFT-CDO-BUSYSTATUS:
    - BUSY (0x02), OOF (0x03), WORKINGELSEWHERE (0x04): Cita confirmada y aceptada por el usuario.
    - TENTATIVE (0x01): Cita provisoria o recibida que el usuario NO aceptó (se excluye).
    - FREE (0x00): Cita declinada/rechazada o marcada como libre (se excluye).
    
    Retorna (is_excluded, reason)
    """
    status_m = re.search(r'STATUS(?:;[^:\r\n]*)?:\s*([A-Z\-]+)', raw_vevent, re.IGNORECASE)
    status = status_m.group(1).upper() if status_m else ''

    busy_m = re.search(r'X-MICROSOFT-CDO-BUSYSTATUS(?:;[^:\r\n]*)?:\s*([A-Z]+)', raw_vevent, re.IGNORECASE)
    busystatus = busy_m.group(1).upper() if busy_m else ''

    summary_m = re.search(r'SUMMARY(?:;[^:\r\n]*)?:(.*?)\r?\n', raw_vevent, re.IGNORECASE)
    summary = summary_m.group(1).strip() if summary_m else ''

    # 1. Estados explícitos de cancelación según RFC 5545
    if status in ('CANCELLED', 'CANCELED'):
        return True, f'STATUS:{status}'

    # 2. X-MICROSOFT-CDO-BUSYSTATUS canónico de Exchange ([MS-OXCICAL] Sección 2.1.3.1.1.20.31):
    # - FREE: Citas declinadas/rechazadas o tiempo libre
    # - TENTATIVE: Citas recibidas que el usuario NO aceptó (o aceptó provisionalmente)
    if busystatus == 'FREE':
        return True, 'X-MICROSOFT-CDO-BUSYSTATUS:FREE'
    if busystatus == 'TENTATIVE':
        return True, 'X-MICROSOFT-CDO-BUSYSTATUS:TENTATIVE (No aceptada / Provisoria)'

    # 3. Status RFC 5545: TENTATIVE o NEEDS-ACTION
    if status in ('TENTATIVE', 'NEEDS-ACTION'):
        return True, f'STATUS:{status} (No confirmada / Pendiente)'

    # 4. Título excluido explícito por el usuario (Tiempo de concentración / Focus time)
    if any(ex in summary.lower() for ex in EXCLUDED_TITLES):
        return True, f'EXCLUDED_TITLE ({summary})'

    # 5. Prefijo de cancelación en SUMMARY
    if re.search(r'^(?:canceled|cancelado|cancelled|rechazado)[\s:]', summary, re.IGNORECASE):
        return True, f'SUMMARY_CANCELED_PREFIX ({summary})'

    # 6. Prevalencia de aceptación de Exchange: Si busystatus es BUSY, OOF o WORKINGELSEWHERE,
    # el usuario ya aceptó formalmente la cita. En METHOD:PUBLISH nunca se inspeccionan las líneas
    # ATTENDEE para rechazar citas (los grupos/listas de distribución tienen PARTSTAT=NEEDS-ACTION).
    if busystatus in ('BUSY', 'OOF', 'WORKINGELSEWHERE'):
        return False, ''

    # 7. Si por alguna razón busystatus no está presente (ICS no estándar), verificar rechazo explícito
    if 'PARTSTAT=DECLINED' in raw_vevent.upper():
        return True, 'PARTSTAT=DECLINED'

    return False, ''


def check_rrule_matches_today(rrule_str, dt_start, now_ba):
    """
    Evalúa de forma exhaustiva y robusta si una regla RRULE de RFC 5545 / Office 365
    genera una ocurrencia para la fecha de hoy (now_ba.date()).
    Soporta: DAILY (con INTERVAL y COUNT), WEEKLY (con INTERVAL y BYDAY),
    MONTHLY (por día o posición ordinal ej. 3FR) y YEARLY.
    Retorna (matches_today, reason_skipped)
    """
    today_date = now_ba.date()
    start_date = dt_start.date()

    if today_date < start_date:
        return False, "START_DATE_IN_FUTURE"

    rrule_upper = rrule_str.upper()

    # 1. Comprobar UNTIL
    until_m = re.search(r'UNTIL=([0-9TZ]+)', rrule_upper)
    if until_m:
        until_dt = parse_ical_dt(until_m.group(1), now_ba.tzinfo)
        if until_dt and today_date > until_dt.date():
            return False, "SKIPPED_BY_RRULE_UNTIL"

    # 2. Parámetros clave
    freq_m = re.search(r'FREQ=([A-Z]+)', rrule_upper)
    freq = freq_m.group(1) if freq_m else "DAILY"

    interval_m = re.search(r'INTERVAL=(\d+)', rrule_upper)
    interval = int(interval_m.group(1)) if interval_m else 1
    if interval <= 0:
        interval = 1

    count_m = re.search(r'COUNT=(\d+)', rrule_upper)
    count = int(count_m.group(1)) if count_m else None

    weekday_map = {0: "MO", 1: "TU", 2: "WE", 3: "TH", 4: "FR", 5: "SA", 6: "SU"}
    today_code = weekday_map[today_date.weekday()]

    if freq == "DAILY":
        days_diff = (today_date - start_date).days
        if days_diff % interval != 0:
            return False, "DAILY_INTERVAL_MISMATCH"
        if count is not None:
            occurrence_idx = days_diff // interval
            if occurrence_idx >= count:
                return False, "COUNT_EXCEEDED"
        return True, ""

    elif freq == "WEEKLY":
        start_monday = start_date - timedelta(days=start_date.weekday())
        today_monday = today_date - timedelta(days=today_date.weekday())
        weeks_diff = (today_monday - start_monday).days // 7
        if weeks_diff % interval != 0:
            return False, "WEEKLY_INTERVAL_MISMATCH"

        byday_m = re.search(r'BYDAY=([A-Z,]+)', rrule_upper)
        if byday_m:
            bydays = [d.strip() for d in byday_m.group(1).split(",")]
            if today_code not in bydays:
                return False, "WEEKLY_BYDAY_MISMATCH"
        else:
            if dt_start.weekday() != today_date.weekday():
                return False, "WEEKLY_DAY_MISMATCH"

        if count is not None:
            occurrence_idx = weeks_diff // interval
            if occurrence_idx >= count:
                return False, "COUNT_EXCEEDED"
        return True, ""

    elif freq == "MONTHLY":
        months_diff = (today_date.year - start_date.year) * 12 + (today_date.month - start_date.month)
        if months_diff < 0 or (months_diff % interval != 0):
            return False, "MONTHLY_INTERVAL_MISMATCH"

        byday_m = re.search(r'BYDAY=([0-9\-]*)([A-Z]{2})', rrule_upper)
        setpos_m = re.search(r'BYSETPOS=([\-0-9]+)', rrule_upper)

        if byday_m:
            ordinal_str = byday_m.group(1)
            day_code = byday_m.group(2)
            if day_code != today_code:
                return False, "MONTHLY_BYDAY_MISMATCH"

            ordinal = int(ordinal_str) if ordinal_str else (int(setpos_m.group(1)) if setpos_m else None)
            if ordinal is not None:
                cal = calendar.monthcalendar(today_date.year, today_date.month)
                days_in_month = [w[today_date.weekday()] for w in cal if w[today_date.weekday()] != 0]
                if ordinal > 0 and ordinal <= len(days_in_month):
                    if days_in_month[ordinal - 1] != today_date.day:
                        return False, "MONTHLY_ORDINAL_MISMATCH"
                elif ordinal < 0 and abs(ordinal) <= len(days_in_month):
                    if days_in_month[ordinal] != today_date.day:
                        return False, "MONTHLY_ORDINAL_MISMATCH"
                else:
                    return False, "MONTHLY_ORDINAL_OUT_OF_RANGE"
            else:
                if dt_start.weekday() != today_date.weekday():
                    return False, "MONTHLY_WEEKDAY_MISMATCH"
        else:
            bymonthday_m = re.search(r'BYMONTHDAY=([0-9,]+)', rrule_upper)
            if bymonthday_m:
                valid_days = [int(d.strip()) for d in bymonthday_m.group(1).split(",")]
                if today_date.day not in valid_days:
                    return False, "MONTHLY_BYMONTHDAY_MISMATCH"
            else:
                if today_date.day != start_date.day:
                    return False, "MONTHLY_DAY_MISMATCH"

        if count is not None:
            occurrence_idx = months_diff // interval
            if occurrence_idx >= count:
                return False, "COUNT_EXCEEDED"
        return True, ""

    elif freq == "YEARLY":
        years_diff = today_date.year - start_date.year
        if years_diff < 0 or (years_diff % interval != 0):
            return False, "YEARLY_INTERVAL_MISMATCH"

        bymonth_m = re.search(r'BYMONTH=([0-9]+)', rrule_upper)
        target_month = int(bymonth_m.group(1)) if bymonth_m else start_date.month
        if today_date.month != target_month:
            return False, "YEARLY_MONTH_MISMATCH"

        byday_m = re.search(r'BYDAY=([0-9\-]*)([A-Z]{2})', rrule_upper)
        setpos_m = re.search(r'BYSETPOS=([\-0-9]+)', rrule_upper)
        if byday_m:
            ordinal_str = byday_m.group(1)
            day_code = byday_m.group(2)
            if day_code != today_code:
                return False, "YEARLY_BYDAY_MISMATCH"
            ordinal = int(ordinal_str) if ordinal_str else (int(setpos_m.group(1)) if setpos_m else None)
            if ordinal is not None:
                cal = calendar.monthcalendar(today_date.year, today_date.month)
                days_in_month = [w[today_date.weekday()] for w in cal if w[today_date.weekday()] != 0]
                if ordinal > 0 and ordinal <= len(days_in_month):
                    if days_in_month[ordinal - 1] != today_date.day:
                        return False, "YEARLY_ORDINAL_MISMATCH"
                elif ordinal < 0 and abs(ordinal) <= len(days_in_month):
                    if days_in_month[ordinal] != today_date.day:
                        return False, "YEARLY_ORDINAL_MISMATCH"
            else:
                if dt_start.weekday() != today_date.weekday():
                    return False, "YEARLY_WEEKDAY_MISMATCH"
        else:
            bymonthday_m = re.search(r'BYMONTHDAY=([0-9,]+)', rrule_upper)
            target_day = int(bymonthday_m.group(1)) if bymonthday_m else start_date.day
            if today_date.day != target_day:
                return False, "YEARLY_DAY_MISMATCH"

        if count is not None:
            occurrence_idx = years_diff // interval
            if occurrence_idx >= count:
                return False, "COUNT_EXCEEDED"
        return True, ""

    return False, "UNKNOWN_FREQ"


def update_calendar_data_sync():
    """
    Gestión 100% conforme a las especificaciones oficiales de Microsoft Office 365 [MS-OXCICAL] y RFC 5545:
    - Procesamiento en dos pasadas (Two-Pass Resolution)
    - Soporte completo de EXDATE y X-MICROSOFT-EXDATE (fechas de recurrencia excluidas / canceladas)
    - Soporte completo de RECURRENCE-ID para excepciones canceladas y reprogramadas
    - Detección rigurosa de disponibilidad y aceptación del usuario mediante X-MICROSOFT-CDO-BUSYSTATUS (PidLidBusyStatus)
    - Identidad unívoca de eventos por UID (sin deduplicación arbitraria por subcadenas de texto)
    - Sincronización estricta del Timeline (8 a 17h) únicamente a partir de citas activas confirmadas
    - Registro de decisiones para diagnóstico vía /api/debug_calendar
    """
    tz_ba = timezone(timedelta(hours=-3))
    now_ba = datetime.now(tz_ba)
    window_end_ba = now_ba + timedelta(hours=8)
    day_start_ba = now_ba.replace(hour=8, minute=0, second=0, microsecond=0)
    day_end_ba = now_ba.replace(hour=17, minute=0, second=0, microsecond=0)
    today_ymd = now_ba.strftime('%Y%m%d')

    try:
        # Cache-busting contra Microsoft Azure CDN para forzar datos en tiempo real
        ts_cb = int(time.time())
        fetch_url = f"{ICAL_URL}&_cb={ts_cb}" if "?" in ICAL_URL else f"{ICAL_URL}?_cb={ts_cb}"
        req = urllib.request.Request(
            fetch_url,
            headers={
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                'Accept': 'text/calendar, text/plain, */*',
                'Accept-Encoding': 'gzip, deflate',
                'Cache-Control': 'no-cache, no-store, must-revalidate',
                'Pragma': 'no-cache',
                'Expires': '0',
                'Connection': 'close'
            }
        )
        http_headers = {}
        with urllib.request.urlopen(req, timeout=25) as resp:
            http_headers = {
                "Last-Modified": resp.headers.get("Last-Modified", "N/A"),
                "Date": resp.headers.get("Date", "N/A"),
                "Age": resp.headers.get("Age", "N/A"),
                "ETag": resp.headers.get("ETag", "N/A")
            }
            raw_data = resp.read()
            encoding = resp.headers.get("Content-Encoding", "").lower()
            if "gzip" in encoding or raw_data.startswith(bytes([0x1f, 0x8b])):
                content = gzip.decompress(raw_data).decode('utf-8', errors='ignore')
            else:
                content = raw_data.decode('utf-8', errors='ignore')

        unfolded = re.sub(r'\r?\n[ \t]', '', content)
        raw_events = re.findall(r'BEGIN:VEVENT(.*?)END:VEVENT', unfolded, re.DOTALL | re.IGNORECASE)

        # =========================================================================
        # PASADA 1: REGISTRO DE CANCELACIONES, EXCEPCIONES Y FECHAS EXCLUIDAS (EXDATE)
        # =========================================================================
        cancelled_instances = set()      # {(uid, 'YYYYMMDD'), (uid, 'YYYYMMDD_HH:MM'), (uid, 'HH:MM')}
        cancelled_master_uids = set()    # {uid} para eventos maestros cancelados
        exdates_by_uid = set()           # {(uid, 'YYYYMMDD'), (uid, 'YYYYMMDD_HH:MM')}
        active_exceptions = {}           # {(uid, 'YYYYMMDD'): raw_vevent, ...}
        debug_decisions = []

        for raw in raw_events:
            uid_m = re.search(r'UID:(.*?)\r?\n', raw, re.IGNORECASE)
            uid = uid_m.group(1).strip() if uid_m else ''
            if not uid:
                continue

            summary_m = re.search(r'SUMMARY(?:;[^:\r\n]*)?:(.*?)\r?\n', raw, re.IGNORECASE)
            summary = summary_m.group(1).strip() if summary_m else ''

            rec_id_m = re.search(r'RECURRENCE-ID(?:;[^:\r\n]*)?:([0-9TZ]+)', raw, re.IGNORECASE)
            rec_id_str = rec_id_m.group(1).strip() if rec_id_m else ''

            # Extraer todas las fechas excluidas (EXDATE y X-MICROSOFT-EXDATE de Exchange)
            for line in re.findall(r'(?:EXDATE|X-MICROSOFT-EXDATE)(?:;[^:\r\n]*)?:([^\r\n]+)', raw, re.IGNORECASE):
                for part in line.split(','):
                    part = part.strip()
                    if part:
                        try:
                            ex_dt = parse_ical_dt(part, tz_ba)
                            if ex_dt:
                                ex_ymd = ex_dt.strftime('%Y%m%d')
                                ex_hm = ex_dt.strftime('%H:%M')
                                exdates_by_uid.add((uid, ex_ymd))
                                exdates_by_uid.add((uid, f"{ex_ymd}_{ex_hm}"))
                        except Exception:
                            pass

            is_cancelled, cancel_reason = check_event_rejection_or_cancellation(raw)

            if rec_id_str:
                rec_dt = parse_ical_dt(rec_id_str, tz_ba)
                if rec_dt:
                    rec_ymd = rec_dt.strftime('%Y%m%d')
                    rec_hm = rec_dt.strftime('%H:%M')
                    if is_cancelled:
                        cancelled_instances.add((uid, rec_ymd))
                        cancelled_instances.add((uid, f"{rec_ymd}_{rec_hm}"))
                        cancelled_instances.add((uid, rec_hm))
                        debug_decisions.append({
                            'uid': uid, 'summary': summary, 'rec_id': rec_id_str,
                            'decision': 'CANCELLED_EXCEPTION', 'reason': cancel_reason
                        })
                    else:
                        active_exceptions[(uid, rec_ymd)] = raw
                        active_exceptions[(uid, f"{rec_ymd}_{rec_hm}")] = raw
            else:
                if is_cancelled:
                    cancelled_master_uids.add(uid)
                    debug_decisions.append({
                        'uid': uid, 'summary': summary,
                        'decision': 'CANCELLED_MASTER_OR_SINGLE', 'reason': cancel_reason
                    })

        # =========================================================================
        # PASADA 2: GENERACIÓN Y FILTRADO EXACTO DE CITAS PARA HOY Y TIMELINE
        # =========================================================================
        events_by_key = {}          # Citas vigentes/próximas para las tarjetas
        timeline_by_key = {}        # Mapa de ocupación 8-17h de todo el día para la barra de estado

        for raw in raw_events:
            uid_m = re.search(r'UID:(.*?)\r?\n', raw, re.IGNORECASE)
            uid = uid_m.group(1).strip() if uid_m else ''
            if not uid:
                continue

            rec_id_m = re.search(r'RECURRENCE-ID(?:;[^:\r\n]*)?:([0-9TZ]+)', raw, re.IGNORECASE)
            rec_id_str = rec_id_m.group(1).strip() if rec_id_m else ''

            summary_m = re.search(r'SUMMARY(?:;[^:\r\n]*)?:(.*?)\r?\n', raw, re.IGNORECASE)
            summary = summary_m.group(1).strip() if summary_m else 'Reunión'
            summary = summary.replace('\\,', ',').replace('\\;', ';')

            is_self_cancelled, cancel_reason = check_event_rejection_or_cancellation(raw)
            if is_self_cancelled:
                debug_decisions.append({
                    'uid': uid, 'summary': summary,
                    'decision': 'EXCLUDED_UNACCEPTED_OR_CANCELLED', 'reason': cancel_reason
                })
                continue

            people = extract_people_from_vevent(raw)

            loc_m = re.search(r'LOCATION(?:;[^:\r\n]*)?:(.*?)\r?\n', raw, re.IGNORECASE)
            loc_str = ""
            if loc_m:
                loc_raw = loc_m.group(1).strip().replace('\\,', ',').replace('\;', ';')
                loc_str = loc_raw.replace("Reunión de Microsoft Teams", "Microsoft Teams").strip("; ")

            dtstart_m = re.search(r'DTSTART(?:;[^:\r\n]*)?:([0-9TZ]+)', raw, re.IGNORECASE)
            dtend_m = re.search(r'DTEND(?:;[^:\r\n]*)?:([0-9TZ]+)', raw, re.IGNORECASE)
            rrule_m = re.search(r'RRULE:(.*?)\r?\n', raw, re.IGNORECASE)

            if not dtstart_m:
                continue

            dt_start = parse_ical_dt(dtstart_m.group(1), tz_ba)
            if not dt_start:
                continue
            dt_end = parse_ical_dt(dtend_m.group(1), tz_ba) if dtend_m else dt_start + timedelta(minutes=60)
            if dt_end <= dt_start:
                dt_end = dt_start + timedelta(minutes=60)
            duration = dt_end - dt_start
            start_hm = dt_start.strftime('%H:%M')

            target_start = None
            target_end = None
            is_exception = bool(rec_id_str)

            if is_exception:
                # Es una excepción de recurrencia (instancia modificada confirmada)
                if dt_start.date() == now_ba.date():
                    target_start = dt_start
                    target_end = dt_end
            elif rrule_m:
                # Es una serie maestra recurrente
                if uid in cancelled_master_uids:
                    continue
                rrule_str = rrule_m.group(1).upper()

                matches, skip_reason = check_rrule_matches_today(rrule_str, dt_start, now_ba)
                if not matches:
                    if "UNTIL" in skip_reason or "COUNT" in skip_reason:
                        debug_decisions.append({'uid': uid, 'summary': summary, 'decision': 'SKIPPED_BY_RRULE_EXPIRATION', 'reason': skip_reason})
                    continue

                if matches:
                    # 1. Comprobar si la fecha de hoy está en la lista de EXDATE de la serie
                    if (uid, today_ymd) in exdates_by_uid or (uid, f"{today_ymd}_{start_hm}") in exdates_by_uid:
                        debug_decisions.append({
                            'uid': uid, 'summary': summary, 'time': start_hm,
                            'decision': 'EXCLUDED', 'reason': 'EXDATE_MATCH'
                        })
                        continue

                    # 2. Comprobar si esta ocurrencia fue cancelada por un evento hijo RECURRENCE-ID
                    if (uid, today_ymd) in cancelled_instances or (uid, f"{today_ymd}_{start_hm}") in cancelled_instances or (uid, start_hm) in cancelled_instances:
                        debug_decisions.append({
                            'uid': uid, 'summary': summary, 'time': start_hm,
                            'decision': 'EXCLUDED', 'reason': 'RECURRENCE_ID_CANCELLED'
                        })
                        continue

                    # 3. Comprobar si hay una excepción activa reprogramada que toma su lugar
                    if (uid, today_ymd) in active_exceptions or (uid, f"{today_ymd}_{start_hm}") in active_exceptions:
                        continue

                    cand_start = now_ba.replace(hour=dt_start.hour, minute=dt_start.minute, second=0, microsecond=0)
                    cand_end = cand_start + duration
                    target_start = cand_start
                    target_end = cand_end
            else:
                # Evento único puntual (no recurrente)
                if uid in cancelled_master_uids or is_self_cancelled:
                    continue
                if (uid, today_ymd) in cancelled_instances or (uid, start_hm) in cancelled_instances:
                    continue
                if dt_start.date() == now_ba.date():
                    target_start = dt_start
                    target_end = dt_end

            # Si el evento corresponde al día de hoy, procesar tanto la barra de estado como las tarjetas
            if target_start and target_end:
                s_str = target_start.strftime("%H:%M")
                e_str = target_end.strftime("%H:%M")
                dur_min = int((target_end - target_start).total_seconds() / 60)
                dur_str = f"{dur_min}m" if dur_min < 60 else f"{dur_min//60}h"
                
                # Identidad única estándar RFC 5545 por UID y horario
                event_key = f"{uid}_{s_str}" if uid else f"{summary}_{s_str}"

                ev_candidate = {
                    "title": summary,
                    "start": s_str,
                    "end": e_str,
                    "start_dt": target_start,
                    "end_dt": target_end,
                    "duration": dur_str,
                    "attendees": people,
                    "location": loc_str,
                    "is_exception": is_exception,
                    "uid": uid
                }

                # 1. BARRA DE ESTADO (Timeline 8-17h de todo el día):
                # Incluye cualquier cita confirmada que intersecte la jornada laboral (8 a 17 hs),
                # sin borrar las que ya ocurrieron antes de la hora actual.
                is_allday = (dur_min >= 720) or ("X-MICROSOFT-CDO-ALLDAYEVENT:TRUE" in raw.upper())
                if not is_allday and target_end > day_start_ba and target_start < day_end_ba:
                    if event_key in timeline_by_key:
                        if is_exception:
                            timeline_by_key[event_key] = ev_candidate
                    else:
                        timeline_by_key[event_key] = ev_candidate

                # 2. TARJETAS DE PRÓXIMAS CITAS (Ventana dinámica):
                # Solo muestra las citas que terminen después de (now - 45 min) y empiecen antes de (now + 8h)
                if target_end >= (now_ba - timedelta(minutes=45)) and target_start <= window_end_ba:
                    if event_key in events_by_key:
                        if is_exception:
                            events_by_key[event_key] = ev_candidate
                        elif "maps" in loc_str.lower() or "http" in loc_str.lower():
                            events_by_key[event_key] = ev_candidate
                    else:
                        events_by_key[event_key] = ev_candidate
                    debug_decisions.append({'uid': uid, 'summary': summary, 'time': s_str, 'decision': 'INCLUDED'})

        # Extraer lista final ordenada de citas de la ventana para las tarjetas
        events_window = list(events_by_key.values())
        events_window.sort(key=lambda x: (x["start"], x["title"]))

        # Extraer lista final de citas para el timeline completo de 8 a 17h
        timeline_events = list(timeline_by_key.values())
        timeline_events.sort(key=lambda x: x["start_dt"])

        with CACHE_LOCK:
            CALENDAR_CACHE["events"] = events_window
            CALENDAR_CACHE["today_all_events"] = timeline_events
            CALENDAR_CACHE["debug"] = {
                "server_build_version": "2026-12-21-v3.7-smn-argentina-metno",
                "now_ba": now_ba.strftime("%Y-%m-%d %H:%M:%S"),
                "http_headers": http_headers,
                "total_vevents_found": len(raw_events),
                "total_exdates": len(exdates_by_uid),
                "total_cancelled_instances": len(cancelled_instances),
                "total_cancelled_uids": len(cancelled_master_uids),
                "active_meetings_count": len(events_window),
                "timeline_meetings_count": len(timeline_events),
                "decisions": debug_decisions
            }
            CALENDAR_CACHE["timestamp"] = time.time()
        print(f"[CALENDAR] Actualizado con éxito: {len(events_window)} citas activas, {len(timeline_events)} timeline (día completo), {len(cancelled_instances)} cancelaciones procesadas")
    except Exception as e:
        print(f"[CALENDAR] Error en procesamiento: {e}")

def parse_weather_desc_and_code(desc_raw, is_day=True):
    d = desc_raw.lower().strip()
    if "overcast" in d or "cubierto" in d:
        return 3, "Cubierto"
    if "partly cloudy" in d or "parcialmente nublado" in d:
        return 2, "Parcialmente nublado"
    if "cloudy" in d or "nublado" in d:
        return 3, "Nublado"
    if "clear" in d or "despejado" in d:
        return (1 if is_day else 0), ("Despejado" if is_day else "Cielo claro")
    if "sunny" in d or "soleado" in d:
        return 1, "Soleado"
    if "thunder" in d or "tormenta" in d or "storm" in d:
        return 95, "Tormenta"
    if "rain" in d or "lluvia" in d or "drizzle" in d or "llovizna" in d:
        return 61, "Lluvia"
    if "mist" in d or "fog" in d or "niebla" in d or "neblina" in d:
        return 3, "Neblina"
    return 3, desc_raw.title()

def smn_desc_to_wmo(desc):
    """Mapea descripciones oficiales del SMN Argentina a codigos WMO estandar"""
    d = str(desc or "").lower()
    if "tormenta" in d: return 95
    if "nieve" in d or "aguanieve" in d: return 71
    if "chaparr" in d: return 80
    if "lluvia" in d: return 61
    if "llovizna" in d: return 51
    if "niebla" in d or "neblina" in d or "humo" in d: return 45
    if "despejado" in d: return 0
    if "algo nublado" in d or "ligeramente nublado" in d: return 1
    if "parcialmente nublado" in d: return 2
    if "nublado" in d or "cubierto" in d: return 3
    return 1

def fetch_smn_argentina_forecast():
    """Consulta el pronostico oficial de 7 dias del SMN Argentina para CABA (ID 4864)"""
    try:
        url = "https://ws1.smn.gob.ar/v1/forecast/location/4864"
        req = urllib.request.Request(url, headers={
            'User-Agent': 'reTerminal-Dashboard/3.7',
            'Accept': 'application/json'
        })
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='ignore'))

        forecast_list = data.get("forecast", [])
        if not forecast_list:
            return None

        daily_time = []
        daily_min = []
        daily_max = []
        daily_code = []

        for d in forecast_list:
            date_str = d.get("date")
            tmin = d.get("temp_min")
            tmax = d.get("temp_max")
            if not date_str or tmin is None or tmax is None:
                continue

            desc = ""
            for slot in ("afternoon", "morning", "night", "early_morning"):
                slot_obj = d.get(slot)
                if isinstance(slot_obj, dict) and isinstance(slot_obj.get("weather"), dict):
                    desc = slot_obj["weather"].get("description", "")
                    if desc:
                        break

            daily_time.append(date_str)
            daily_min.append(float(tmin))
            daily_max.append(float(tmax))
            daily_code.append(smn_desc_to_wmo(desc))

        if len(daily_time) >= 2:
            return {
                "time": daily_time,
                "temperature_2m_min": daily_min,
                "temperature_2m_max": daily_max,
                "weather_code": daily_code
            }
        return None
    except Exception as e:
        print(f"[BG WORKER] SMN Argentina forecast aviso: {e}")
        return None

def fetch_smn_argentina_current(is_day_now):
    """Consulta el estado actual oficial del SMN Argentina para CABA (ID 4864)"""
    try:
        url = "https://ws1.smn.gob.ar/v1/weather/location/4864"
        req = urllib.request.Request(url, headers={
            'User-Agent': 'reTerminal-Dashboard/3.7',
            'Accept': 'application/json'
        })
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='ignore'))

        temp = data.get("temperature")
        if temp is None:
            return None
        desc = (data.get("weather") or {}).get("description") or "Despejado"
        wmo = smn_desc_to_wmo(desc)
        return {
            "temperature_2m": float(temp),
            "weather_code": wmo,
            "is_day": is_day_now,
            "desc_text": desc
        }
    except Exception as e:
        print(f"[BG WORKER] SMN Argentina current aviso: {e}")
        return None

def metno_symbol_to_wmo(sym):
    """Mapea symbol_code de MET Norway (api.met.no) a codigos WMO estandar"""
    s = str(sym or "").lower()
    if "thunder" in s: return 95
    if "snow" in s or "sleet" in s: return 71
    if "rainshowers" in s: return 80
    if "rain" in s: return 61
    if "fog" in s: return 45
    if "clearsky" in s: return 0
    if "fair" in s: return 1
    if "partlycloudy" in s: return 2
    if "cloudy" in s: return 3
    return 1

def fetch_met_norway_daily():
    """Respaldo gratuito de 10 dias via MET Norway (api.met.no / modelo ECMWF, sin API key)"""
    try:
        url = f"https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={AEROPARQUE_LAT}&lon={AEROPARQUE_LON}"
        req = urllib.request.Request(url, headers={
            'User-Agent': 'reTerminal-Dashboard/3.7 github.com/pabloalvarez77-ctrl/reterminal-web',
            'Accept': 'application/json'
        })
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='ignore'))

        ts_list = data.get("properties", {}).get("timeseries", [])
        if not ts_list:
            return None

        tz_ba = timezone(timedelta(hours=-3))
        by_day = {}
        for item in ts_list:
            t_str = item.get("time", "")
            if not t_str:
                continue
            dt_utc = datetime.strptime(t_str[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            dt_ba = dt_utc.astimezone(tz_ba)
            ymd = dt_ba.strftime("%Y-%m-%d")
            hour = dt_ba.hour

            d_obj = item.get("data", {})
            inst = d_obj.get("instant", {}).get("details", {})
            temp = inst.get("air_temperature")
            if temp is None:
                continue

            sym = None
            for k in ("next_6_hours", "next_1_hours", "next_12_hours"):
                s_obj = d_obj.get(k, {}).get("summary", {})
                if s_obj.get("symbol_code"):
                    sym = s_obj["symbol_code"]
                    break

            entry = by_day.setdefault(ymd, {"temps": [], "best_sym": None, "best_dist": 99})
            entry["temps"].append(float(temp))
            if sym:
                dist = abs(hour - 14)
                if dist < entry["best_dist"]:
                    entry["best_dist"] = dist
                    entry["best_sym"] = sym

        daily_time = []
        daily_min = []
        daily_max = []
        daily_code = []
        for ymd in sorted(by_day.keys()):
            e = by_day[ymd]
            if not e["temps"]:
                continue
            daily_time.append(ymd)
            daily_min.append(min(e["temps"]))
            daily_max.append(max(e["temps"]))
            daily_code.append(metno_symbol_to_wmo(e["best_sym"]))

        if len(daily_time) >= 2:
            return {
                "time": daily_time,
                "temperature_2m_min": daily_min,
                "temperature_2m_max": daily_max,
                "weather_code": daily_code
            }
        return None
    except Exception as e:
        print(f"[BG WORKER] MET Norway aviso: {e}")
        return None

def google_weather_type_to_wmo(g_type):
    """Mapea tipos de condicion de Google Weather API a codigos WMO compatibles"""
    t = str(g_type).upper()
    if "THUNDER" in t: return 95
    if "SNOW" in t or "SLEET" in t: return 71
    if "HEAVY_RAIN" in t or "SHOWERS" in t: return 80
    if "RAIN" in t or "DRIZZLE" in t: return 61
    if "FOG" in t or "HAZE" in t or "MIST" in t: return 45
    if "PARTLY" in t: return 2
    if "CLOUDY" in t: return 3
    if "CLEAR" in t or "SUNNY" in t: return 0
    return 1

def fetch_google_weather_daily():
    """Consulta el pronostico oficial de 10 dias de Google Weather API (MetNet)"""
    if not GOOGLE_MAPS_API_KEY:
        return None
    try:
        url = f"https://weather.googleapis.com/v1/forecast/days:lookup?key={GOOGLE_MAPS_API_KEY}&location.latitude={AEROPARQUE_LAT}&location.longitude={AEROPARQUE_LON}&days=10&pageSize=10&unitsSystem=METRIC"
        req = urllib.request.Request(url, headers={'User-Agent': 'reTerminal-Dashboard/2.0'})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='ignore'))
        
        forecast_days = list(data.get("forecastDays", []))
        next_token = data.get("nextPageToken")
        if next_token and len(forecast_days) < 7:
            try:
                url_p2 = f"{url}&pageToken={next_token}"
                req_p2 = urllib.request.Request(url_p2, headers={'User-Agent': 'reTerminal-Dashboard/2.0'})
                with urllib.request.urlopen(req_p2, timeout=8) as resp_p2:
                    data_p2 = json.loads(resp_p2.read().decode('utf-8', errors='ignore'))
                    forecast_days.extend(data_p2.get("forecastDays", []))
            except Exception as pe:
                print(f"[BG WORKER] Google Weather page 2 aviso: {pe}")

        if not forecast_days:
            return None
        
        daily_time = []
        daily_min = []
        daily_max = []
        daily_code = []

        for d in forecast_days:
            dt = d.get("displayDate", {})
            date_str = f"{dt.get('year')}-{dt.get('month', 1):02d}-{dt.get('day', 1):02d}"
            min_deg = d.get("minTemperature", {}).get("degrees") if d.get("minTemperature") else None
            max_deg = d.get("maxTemperature", {}).get("degrees") if d.get("maxTemperature") else None
            day_fc = d.get("daytimeForecast", {})
            cond_type = day_fc.get("weatherCondition", {}).get("type", "CLEAR")
            
            if min_deg is not None and max_deg is not None:
                daily_time.append(date_str)
                daily_min.append(float(min_deg))
                daily_max.append(float(max_deg))
                daily_code.append(google_weather_type_to_wmo(cond_type))

        if len(daily_time) >= 2:
            return {
                "time": daily_time,
                "temperature_2m_min": daily_min,
                "temperature_2m_max": daily_max,
                "weather_code": daily_code
            }
        return None
    except Exception as e:
        print(f"[BG WORKER] Google Weather API error/aviso: {e}")
        return None

def wwo_to_wmo(code):
    """Mapea codigos meteorologicos WWO de wttr.in a WMO estandar"""
    try:
        c = int(code)
        if c == 113: return 0  # Despejado
        if c == 116: return 2  # Parcialmente nublado
        if c in (119, 122): return 3  # Nublado
        if c in (143, 248, 260): return 45  # Niebla
        if c in (200, 386, 389, 392, 395): return 95  # Tormenta
        if c in (179, 227, 323, 326, 329, 332, 335, 338, 368, 371): return 71  # Nieve
        if c in (176, 263, 266, 293, 296, 299, 302, 305, 308, 353, 356, 359): return 61  # Lluvia
        return 1
    except Exception:
        return 1

def fetch_wttr_weather_backup():
    """Respaldo resiliente de pronostico diario y actual via wttr.in"""
    try:
        url = f'https://wttr.in/{AEROPARQUE_LAT},{AEROPARQUE_LON}?format=j1'
        req = urllib.request.Request(url, headers={'User-Agent': 'curl/7.68.0'})
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode('utf-8', errors='ignore')
            data = json.loads(raw)
            daily_time = []
            daily_min = []
            daily_max = []
            daily_code = []
            for w in data.get('weather', []):
                daily_time.append(w['date'])
                daily_min.append(float(w['mintempC']))
                daily_max.append(float(w['maxtempC']))
                hourly = w.get('hourly', [])
                mid_code = hourly[4]['weatherCode'] if len(hourly) > 4 else (hourly[0]['weatherCode'] if hourly else 113)
                daily_code.append(wwo_to_wmo(mid_code))
            
            cur_cond = data.get('current_condition', [{}])[0]
            temp_cur = float(cur_cond.get('temp_C', 20))
            code_cur = wwo_to_wmo(cur_cond.get('weatherCode', 113))

            return {
                "current": {
                    "temperature_2m": temp_cur,
                    "weather_code": code_cur,
                    "is_day": 1
                },
                "daily": {
                    "time": daily_time,
                    "temperature_2m_min": daily_min,
                    "temperature_2m_max": daily_max,
                    "weather_code": daily_code
                }
            }
    except Exception as e:
        print(f"[BG WORKER] wttr backup aviso: {e}")
        return None

def update_weather_data_sync():
    """Consulta el clima de Buenos Aires con arquitectura multicapa: SMN Argentina (7D) -> MET Norway (10D) -> Google Weather -> Open-Meteo -> wttr.in + METAR SABE"""
    weather_result = None
    daily_forecast = None
    tz_ba = timezone(timedelta(hours=-3))
    now_ba = datetime.now(tz_ba)
    hour_now = now_ba.hour
    is_day_now = 1 if (7 <= hour_now < 19) else 0
    debug_w = {
        "timestamp": now_ba.strftime("%Y-%m-%d %H:%M:%S"),
        "station": "SMN CABA (4864) / Aeroparque (SABE)",
        "source_used": None,
        "smn_status": None,
        "met_norway_status": None,
        "google_weather_status": None,
        "open_meteo_status": None,
        "wttr_status": None,
        "aviation_weather_status": None
    }

    # 1. FUENTE PRINCIPAL GRATUITA: SMN Argentina (7 dias oficiales CABA)
    smn_daily = fetch_smn_argentina_forecast()
    if smn_daily and len(smn_daily.get("time", [])) >= 2:
        daily_forecast = smn_daily
        debug_w["smn_status"] = f"OK ({len(smn_daily['time'])} dias)"
        debug_w["source_used"] = "SMN Argentina (7D)"
        print(f"[BG WORKER] Pronostico oficial obtenido de SMN Argentina ({len(smn_daily['time'])} dias)")
    else:
        debug_w["smn_status"] = "No disponible"

    # 2. RESPALDO / EXTENSION GRATUITA (10 dias): MET Norway (api.met.no)
    # Se consulta si fallo SMN o si faltan dias futuros (ej. los domingos para cubrir el domingo siguiente +7d)
    if not daily_forecast or len(daily_forecast.get("time", [])) < 8:
        metno_daily = fetch_met_norway_daily()
        if metno_daily and len(metno_daily.get("time", [])) >= 2:
            debug_w["met_norway_status"] = f"OK ({len(metno_daily['time'])} dias)"
            if not daily_forecast:
                daily_forecast = metno_daily
                debug_w["source_used"] = "MET Norway (10D)"
                print(f"[BG WORKER] Pronostico obtenido de MET Norway ({len(metno_daily['time'])} dias)")
            else:
                # Completar unicamente los dias futuros que SMN no incluye
                existing_dates = set(daily_forecast["time"])
                added = 0
                for i, dt_str in enumerate(metno_daily["time"]):
                    if dt_str not in existing_dates:
                        daily_forecast["time"].append(dt_str)
                        daily_forecast["temperature_2m_min"].append(metno_daily["temperature_2m_min"][i])
                        daily_forecast["temperature_2m_max"].append(metno_daily["temperature_2m_max"][i])
                        daily_forecast["weather_code"].append(metno_daily["weather_code"][i])
                        added += 1
                if added > 0:
                    debug_w["source_used"] = f"SMN Argentina (7D) + MET Norway (+{added}d)"
        else:
            debug_w["met_norway_status"] = "No disponible"

    # 3. Respaldo adicional: Google Weather API (10 dias, si tiene billing activo)
    if not daily_forecast or len(daily_forecast.get("time", [])) < 7:
        google_daily = fetch_google_weather_daily()
        if google_daily and len(google_daily.get("time", [])) >= 2:
            daily_forecast = google_daily
            debug_w["google_weather_status"] = f"OK ({len(google_daily['time'])} dias)"
            debug_w["source_used"] = "Google Weather API (10D)"
            print(f"[BG WORKER] Pronostico extendido obtenido de Google Weather API ({len(google_daily['time'])} dias)")
        else:
            debug_w["google_weather_status"] = "No disponible / desactivado"

    # 4. Respaldo para pronostico: Open-Meteo Aeroparque (SABE)
    if not daily_forecast or len(daily_forecast.get("time", [])) < 7:
        try:
            url = f'https://api.open-meteo.com/v1/forecast?latitude={AEROPARQUE_LAT}&longitude={AEROPARQUE_LON}&current=temperature_2m,weather_code,is_day&daily=weather_code,temperature_2m_max,temperature_2m_min&timezone=America%2FArgentina%2FBuenos_Aires&forecast_days=10'
            req = urllib.request.Request(
                url,
                headers={
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)',
                    'Accept': 'application/json'
                }
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw_data = resp.read()
                encoding = resp.headers.get("Content-Encoding", "").lower()
                if "gzip" in encoding or raw_data.startswith(bytes([0x1f, 0x8b])):
                    content = gzip.decompress(raw_data).decode('utf-8', errors='ignore')
                else:
                    content = raw_data.decode('utf-8', errors='ignore')
                data = json.loads(content)
                if "current" in data and "temperature_2m" in data["current"]:
                    if not daily_forecast:
                        daily_forecast = data.get("daily")
                    weather_result = data
                    debug_w["open_meteo_status"] = "OK"
                    if not debug_w["source_used"]:
                        debug_w["source_used"] = "Open-Meteo"
                    print("[BG WORKER] Clima obtenido desde Open-Meteo")
        except Exception as e:
            debug_w["open_meteo_status"] = f"Error: {e}"

    # 5. Respaldo adicional: wttr.in (si todavia no hay pronostico diario)
    if not daily_forecast or len(daily_forecast.get("time", [])) < 2:
        wttr_res = fetch_wttr_weather_backup()
        if wttr_res:
            daily_forecast = wttr_res.get("daily")
            debug_w["wttr_status"] = "OK"
            if not weather_result:
                weather_result = wttr_res
                debug_w["source_used"] = "wttr.in"
        else:
            debug_w["wttr_status"] = "Error"

    # 6. CONDICION EN TIEMPO REAL: SMN Argentina (oficial CABA) -> METAR oficial SABE
    smn_cur = fetch_smn_argentina_current(is_day_now)
    if smn_cur:
        weather_result = {
            "current": smn_cur,
            "daily": daily_forecast or {
                "temperature_2m_min": [round(smn_cur["temperature_2m"] - 4)],
                "temperature_2m_max": [round(smn_cur["temperature_2m"] + 5)],
                "weather_code": [smn_cur["weather_code"]],
                "time": [now_ba.strftime("%Y-%m-%d")]
            }
        }
        debug_w["source_used"] = (debug_w.get("source_used") or "SMN") + " + SMN Actual"
        print(f"[BG WORKER] Clima actual en vivo desde SMN CABA: {smn_cur['temperature_2m']}C ({smn_cur['desc_text']})")
    else:
        try:
            url_aw = 'https://aviationweather.gov/api/data/metar?ids=SABE&format=json'
            req_aw = urllib.request.Request(url_aw, headers={'User-Agent': 'reTerminal-Dashboard/2.0'})
            with urllib.request.urlopen(req_aw, timeout=8) as resp:
                raw_aw = resp.read().decode('utf-8', errors='ignore')
                data_aw = json.loads(raw_aw)
                if isinstance(data_aw, list) and len(data_aw) > 0:
                    metar_item = data_aw[0]
                    temp_c = float(metar_item.get("temp", 15.0))
                    cover = str(metar_item.get("cover", "CLR")).upper()
                    code_mapped = 0 if cover in ("SKC", "CLR", "CAVOK") else (1 if cover == "FEW" else (2 if cover == "SCT" else 3))
                    desc_text = "Despejado" if code_mapped in (0, 1) else ("Parcialmente nublado" if code_mapped == 2 else "Nublado")
                    debug_w["aviation_weather_status"] = "OK"

                    weather_result = {
                        "current": {
                            "temperature_2m": temp_c,
                            "weather_code": code_mapped,
                            "is_day": is_day_now,
                            "desc_text": desc_text
                        },
                        "daily": daily_forecast or {
                            "temperature_2m_min": [round(temp_c - 4)],
                            "temperature_2m_max": [round(temp_c + 5)],
                            "weather_code": [code_mapped],
                            "time": [now_ba.strftime("%Y-%m-%d")]
                        }
                    }
                    debug_w["source_used"] = (debug_w.get("source_used") or "METAR SABE") + " + METAR Actual"
                    print(f"[BG WORKER] Clima actual en vivo desde METAR SABE: {temp_c}C")
        except Exception as e_aw:
            debug_w["aviation_weather_status"] = f"Error: {e_aw}"
            print(f"[BG WORKER] AviationWeather aviso: {e_aw}.")

    # Si METAR no estuvo disponible pero teniamos otro resultado, asegurar que tenga el daily_forecast
    if weather_result and daily_forecast:
        weather_result["daily"] = daily_forecast

    with CACHE_LOCK:
        if weather_result:
            old_w = WEATHER_CACHE.get("data")
            if old_w and "daily" in old_w and len(old_w["daily"].get("time", [])) >= 2:
                if len(weather_result.get("daily", {}).get("time", [])) < 2:
                    weather_result["daily"] = old_w["daily"]
            WEATHER_CACHE["data"] = weather_result
            WEATHER_CACHE["timestamp"] = time.time()
        WEATHER_CACHE["debug"] = debug_w

def update_traffic_eta_sync(now_ba, force_check=False):
    """
    Consulta en tiempo real la API de tráfico de Google Maps:
    1. Intenta con la moderna Google Routes API (computeRoutes) - recomendada por Google
    2. Si falla o no está disponible, intenta con la Distance Matrix API (legacy)
    - Lunes a Viernes de 15:00 a 19:00 hs
    - Entre 15:00 y 17:00 hs: salida proyectada a las 17:00 hs
    - A partir de las 17:00 hs: salida en tiempo real ('now')
    - CERO DATOS INVENTADOS: Si no hay API Key o falla, no se simula ninguna duración
    - Si force_check es True (desde /api/debug_traffic), ejecuta la consulta para diagnosticar
    """
    tz_ba = timezone(timedelta(hours=-3))
    in_window = is_traffic_window(now_ba)
    debug_tr = {
        "api_key_configured": bool(GOOGLE_MAPS_API_KEY),
        "api_key_preview": (GOOGLE_MAPS_API_KEY[:8] + "...") if GOOGLE_MAPS_API_KEY else "NO_CONFIGURADA",
        "origin": TRAFFIC_ORIGIN,
        "destination": TRAFFIC_DESTINATION,
        "is_window_active": in_window,
        "now_ba": now_ba.strftime("%Y-%m-%d %H:%M:%S"),
        "departure_param": None,
        "api_used": None,
        "google_status": None,
        "duration_in_traffic": None,
        "eta_calculated": None,
        "error": None
    }

    if not in_window and not force_check:
        with CACHE_LOCK:
            TRAFFIC_CACHE["data"] = None
            TRAFFIC_CACHE["debug"] = debug_tr
        return

    # Determinar el horario de partida programado
    dt_17hs = now_ba.replace(hour=17, minute=0, second=0, microsecond=0)
    is_before_17 = now_ba.hour < 17
    
    if is_before_17:
        dep_param = str(int(dt_17hs.timestamp()))
        base_dep_dt = dt_17hs
        label_salida = "A CASA (Salida 17h)"
    else:
        dep_param = "now"
        base_dep_dt = now_ba
        label_salida = "A CASA"

    debug_tr["departure_param"] = dep_param

    if not GOOGLE_MAPS_API_KEY:
        debug_tr["error"] = "Variable de entorno GOOGLE_MAPS_API_KEY no configurada en Render"
        print("[BG WORKER] Tráfico: falta GOOGLE_MAPS_API_KEY en Render. Sin datos simulados.")
        with CACHE_LOCK:
            TRAFFIC_CACHE["data"] = None
            TRAFFIC_CACHE["debug"] = debug_tr
        return

    # 1. INTENTO CON MODERNA GOOGLE ROUTES API (computeRoutes)
    try:
        routes_url = "https://routes.googleapis.com/directions/v2:computeRoutes"
        try:
            lat, lng = [float(x.strip()) for x in TRAFFIC_ORIGIN.split(',')]
            orig_obj = {"location": {"latLng": {"latitude": lat, "longitude": lng}}}
        except Exception:
            orig_obj = {"address": TRAFFIC_ORIGIN}
            
        try:
            lat, lng = [float(x.strip()) for x in TRAFFIC_DESTINATION.split(',')]
            dest_obj = {"location": {"latLng": {"latitude": lat, "longitude": lng}}}
        except Exception:
            dest_obj = {"address": TRAFFIC_DESTINATION}

        routes_payload = {
            "origin": orig_obj,
            "destination": dest_obj,
            "travelMode": "DRIVE",
            "routingPreference": "TRAFFIC_AWARE"
        }
        if is_before_17:
            dep_utc = base_dep_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            routes_payload["departureTime"] = dep_utc
        req_data = json.dumps(routes_payload).encode("utf-8")
        routes_req = urllib.request.Request(
            routes_url,
            data=req_data,
            headers={
                'Content-Type': 'application/json',
                'X-Goog-Api-Key': GOOGLE_MAPS_API_KEY,
                'X-Goog-FieldMask': 'routes.duration,routes.distanceMeters,routes.staticDuration'
            },
            method='POST'
        )
        with urllib.request.urlopen(routes_req, timeout=8) as r_resp:
            r_raw = r_resp.read().decode("utf-8", errors="ignore")
            r_res = json.loads(r_raw)
            debug_tr["api_used"] = "Routes API (Modern)"
            debug_tr["google_response"] = r_res
            if "routes" in r_res and len(r_res["routes"]) > 0:
                route = r_res["routes"][0]
                dur_sec = int(route.get("duration", "0s").rstrip("s"))
                norm_sec = int(route.get("staticDuration", "1680s").rstrip("s"))
                dur_mins = round(dur_sec / 60)
                is_delayed = dur_sec > (norm_sec * 1.25)
                eta_dt = base_dep_dt + timedelta(seconds=dur_sec)
                
                t_info = {
                    "label": label_salida,
                    "duration_str": f"{dur_mins} min",
                    "eta_str": f"{eta_dt.hour:02d}:{eta_dt.minute:02d}",
                    "status": "DEMORADO" if is_delayed else "FLUIDO",
                    "color": "#D60000" if is_delayed else "#008833"
                }
                debug_tr["google_status"] = "OK"
                debug_tr["duration_in_traffic"] = f"{dur_mins} min"
                debug_tr["eta_calculated"] = f"{eta_dt.hour:02d}:{eta_dt.minute:02d}"
                with CACHE_LOCK:
                    TRAFFIC_CACHE["data"] = t_info
                    TRAFFIC_CACHE["debug"] = debug_tr
                    TRAFFIC_CACHE["timestamp"] = time.time()
                print(f"[BG WORKER] Tráfico Routes API REAL ({label_salida}): {dur_mins} min (llegada {eta_dt.strftime('%H:%M')})")
                return
    except urllib.error.HTTPError as he:
        err_body = he.read().decode('utf-8', errors='ignore')
        debug_tr["routes_api_error"] = f"HTTP {he.code}: {err_body}"
    except Exception as e:
        debug_tr["routes_api_error"] = str(e)

    # 2. FALLBACK CON DISTANCE MATRIX API (LEGACY)
    try:
        url = (
            f"https://maps.googleapis.com/maps/api/distancematrix/json"
            f"?origins={urllib.parse.quote(TRAFFIC_ORIGIN)}"
            f"&destinations={urllib.parse.quote(TRAFFIC_DESTINATION)}"
            f"&departure_time={dep_param}"
            f"&traffic_model=best_guess"
            f"&key={GOOGLE_MAPS_API_KEY}"
        )
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw_json = resp.read().decode('utf-8', errors='ignore')
            res = json.loads(raw_json)
            debug_tr["api_used"] = "Distance Matrix API (Legacy fallback)"
            debug_tr["google_response"] = res
            
            status_api = res.get("status")
            debug_tr["google_status"] = status_api

            if status_api == "OK":
                element = res["rows"][0]["elements"][0]
                elem_status = element.get("status")
                debug_tr["element_status"] = elem_status

                if elem_status == "OK":
                    dur_sec = element.get("duration_in_traffic", element.get("duration", {})).get("value", 0)
                    norm_sec = element.get("duration", {}).get("value", 1680)
                    dur_mins = round(dur_sec / 60)
                    is_delayed = dur_sec > (norm_sec * 1.25)
                    eta_dt = base_dep_dt + timedelta(seconds=dur_sec)
                    
                    t_info = {
                        "label": label_salida,
                        "duration_str": f"{dur_mins} min",
                        "eta_str": f"{eta_dt.hour:02d}:{eta_dt.minute:02d}",
                        "status": "DEMORADO" if is_delayed else "FLUIDO",
                        "color": "#D60000" if is_delayed else "#008833"
                    }
                    debug_tr["duration_in_traffic"] = f"{dur_mins} min"
                    debug_tr["eta_calculated"] = f"{eta_dt.hour:02d}:{eta_dt.minute:02d}"

                    with CACHE_LOCK:
                        TRAFFIC_CACHE["data"] = t_info
                        TRAFFIC_CACHE["debug"] = debug_tr
                        TRAFFIC_CACHE["timestamp"] = time.time()
                    print(f"[BG WORKER] Tráfico Distance Matrix REAL ({label_salida}): {dur_mins} min (llegada {eta_dt.strftime('%H:%M')})")
                    return
                else:
                    debug_tr["error"] = f"Element status not OK: {elem_status}"
            else:
                debug_tr["error"] = f"Google API status error: {status_api} - {res.get('error_message', '')}"
    except Exception as e:
        debug_tr["distance_matrix_error"] = str(e)
        debug_tr["error"] = f"Fallo Routes API ({debug_tr.get('routes_api_error')}) y Distance Matrix ({e})"
        print(f"[BG WORKER] Error Google Maps APIs: {e}")

    with CACHE_LOCK:
        TRAFFIC_CACHE["data"] = None
        TRAFFIC_CACHE["debug"] = debug_tr

def render_png_dashboard():
    """Genera la imagen PNG exacta de 800x480 píxeles usando Pillow y la guarda en RAM"""
    try:
        width, height = 800, 480
        img = Image.new('RGB', (width, height), color='#FFFFFF')
        draw = ImageDraw.Draw(img)

        # Tipografías
        font_clock = get_font(26)
        font_day = get_font(13)
        font_meta = get_font(10)
        font_title = get_font(13)
        font_body = get_font(12)
        font_label = get_font(10)
        font_price = get_font(15)
        font_badge = get_font(12)
        font_t_big = get_font(13)
        font_time = get_font(12)
        font_tick = get_font(9.5)
        font_desc_clima = get_font(12)
        font_range_clima = get_font(10.5)

        tz_ba = timezone(timedelta(hours=-3))
        now_ba = datetime.now(tz_ba)
        window_end_ba = now_ba + timedelta(hours=8)
        
        pad = lambda n: str(n).zfill(2)
        time_str = f"{pad(now_ba.hour)}:{pad(now_ba.minute)}"
        window_str = f"{time_str} – {pad(window_end_ba.hour)}:{pad(window_end_ba.minute)}"
        
        dias = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
        meses = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]
        day_str = f"{dias[now_ba.weekday()]}, {now_ba.day} de {meses[now_ba.month - 1]}"

        with CACHE_LOCK:
            wdata = WEATHER_CACHE.get("data")
            events = CALENDAR_CACHE.get("events") or []
            timeline_events = CALENDAR_CACHE.get("today_all_events") or []
            stocks = FINANCE_CACHE.get("data") or []
            traffic_info = TRAFFIC_CACHE.get("data")

        # Clima Aeroparque
        temp_cur = "--°"
        desc_cur = "Estación Aeroparque"
        range_cur = "Mín: --° | Máx: --°"
        sat_temp = "--°/--°"
        sun_temp = "--°/--°"
        sat_code = None
        sun_code = None
        cur_code = 1
        # Determinar día/noche en Buenos Aires con prioridad horaria local inquebrantable
        # En Buenos Aires (lat -34.5°), el sol sale siempre antes de las 07:55 y se oculta después de las 18:00
        # A las 08:15 AM es pleno día y NUNCA debe mostrar luna.
        h_now = now_ba.hour
        api_day_val = wdata.get("current", {}).get("is_day") if wdata else None
        if 7 <= h_now < 19:
            is_day = True
        elif h_now >= 20 or h_now < 6:
            is_day = False
        else:
            if api_day_val is not None:
                is_day = bool(api_day_val)
            else:
                is_day = (h_now == 6 and now_ba.minute >= 45) or (h_now == 19 and now_ba.minute <= 15)

        if wdata:
            try:
                t = round(wdata["current"]["temperature_2m"])
                temp_cur = f"{t}°"
                code = wdata["current"].get("weather_code", 1)
                cur_code = code

                if "desc_text" in wdata["current"]:
                    desc_cur = wdata["current"]["desc_text"][:24]
                else:
                    if code in (0, 1): desc_cur = "Despejado" if is_day else "Cielo claro"
                    elif code == 2: desc_cur = "Parcialmente nublado"
                    elif code in (3, 45, 48): desc_cur = "Nublado" if code == 3 else "Niebla"
                    elif (50 <= code <= 69): desc_cur = "Lluvia"
                    elif (70 <= code <= 79) or (85 <= code <= 86): desc_cur = "Nieve"
                    elif (80 <= code <= 82): desc_cur = "Chaparrones"
                    elif code >= 90: desc_cur = "Tormenta"
                    else: desc_cur = "Despejado" if is_day else "Cielo claro"
                
                min_c = round(wdata["daily"]["temperature_2m_min"][0])
                max_c = round(wdata["daily"]["temperature_2m_max"][0])
                range_cur = f"Mín: {min_c}° | Máx: {max_c}°"

                # Fin de semana sincronizado
                if now_ba.weekday() == 6:
                    target_sat = (now_ba + timedelta(days=6)).date()
                else:
                    days_to_sat = 5 - now_ba.weekday()
                    target_sat = (now_ba + timedelta(days=days_to_sat)).date()
                target_sun = target_sat + timedelta(days=1)

                times = wdata["daily"]["time"]
                for i, ts in enumerate(times):
                    if ts:
                        d = datetime.strptime(ts, "%Y-%m-%d").date()
                        if d == target_sat:
                            sat_temp = f"{round(wdata['daily']['temperature_2m_min'][i])}°/{round(wdata['daily']['temperature_2m_max'][i])}°"
                            sat_code = wdata["daily"]["weather_code"][i]
                        elif d == target_sun:
                            sun_temp = f"{round(wdata['daily']['temperature_2m_min'][i])}°/{round(wdata['daily']['temperature_2m_max'][i])}°"
                            sun_code = wdata["daily"]["weather_code"][i]

# Sin valores de resguardo para fin de semana (mostrar guiones si no hay datos)
            except Exception:
                pass

        # 1. CABECERA (Paleta pura Spectra 6)
        draw.rounded_rectangle([8, 8, 792, 74], radius=6, outline="#000000", width=2, fill="#FFFFFF")
        draw.text((20, 24), time_str, font=font_clock, fill="#0044CC")
        draw.line([104, 16, 104, 66], fill="#000000", width=2)
        draw.text((114, 24), day_str, font=font_day, fill="#000000")
        draw.text((114, 46), "Buenos Aires", font=font_meta, fill="#000000")

        draw.line([325, 16, 325, 66], fill="#000000", width=2)

        draw.text((333, 20), "PRONÓSTICO FIN DE SEMANA", font=font_meta, fill="#0044CC")
        if sat_code is not None and sat_temp != "--°/--°":
            draw_weather_icon(draw, sat_code, 338, 48, r=6, is_day=True)
            draw.text((350, 42), f"SÁB: {sat_temp}", font=font_label, fill="#000000")
        else:
            draw.text((338, 42), f"SÁB: {sat_temp}", font=font_label, fill="#000000")

        if sun_code is not None and sun_temp != "--°/--°":
            draw_weather_icon(draw, sun_code, 432, 48, r=6, is_day=True)
            draw.text((444, 42), f"DOM: {sun_temp}", font=font_label, fill="#000000")
        else:
            draw.text((432, 42), f"DOM: {sun_temp}", font=font_label, fill="#000000")

        draw.line([525, 16, 525, 66], fill="#000000", width=2)

        # Clima actual Aeroparque (Sol de día / Luna de noche)
        draw_weather_icon(draw, cur_code, 550, 41, r=10, is_day=is_day)
        draw.text((572, 24), temp_cur, font=font_clock, fill="#000000")
        draw.text((634, 27), desc_cur, font=font_desc_clima, fill="#000000")
        draw.text((634, 48), range_cur, font=font_range_clima, fill="#0044CC")

        # 2. PANEL AGENDA
        draw.rounded_rectangle([8, 80, 448, 472], radius=6, outline="#000000", width=2, fill="#FFFFFF")
        draw.text((20, 92), "PRÓXIMAS 8 HORAS", font=font_title, fill="#000000")
        draw.rounded_rectangle([325, 88, 436, 108], radius=3, fill="#0044CC")
        draw.text((332, 92), window_str, font=font_meta, fill="#FFFFFF")
        draw.line([10, 114, 446, 114], fill="#000000", width=2)

        # Timeline 8-17h (B/W, 8px)
        tl_x = 16
        tl_y = 124
        tl_w = 424
        tl_h = 8
        draw.rounded_rectangle([tl_x, tl_y, tl_x + tl_w, tl_y + tl_h], radius=2, fill="#FFFFFF", outline="#000000", width=1)

        def time_to_tl_x(hh, mm):
            mins = (hh - 8) * 60 + mm
            ratio = max(0.0, min(1.0, mins / 540.0))
            return int(tl_x + ratio * tl_w)

        # Bloques ocupados en negro sólido
        for ev in timeline_events:
            s_dt = ev.get("start_dt")
            e_dt = ev.get("end_dt")
            if s_dt and e_dt:
                x_start = time_to_tl_x(s_dt.hour, s_dt.minute)
                x_end = time_to_tl_x(e_dt.hour, e_dt.minute)
                if x_end > x_start:
                    draw.rectangle([x_start, tl_y + 1, x_end, tl_y + tl_h - 1], fill="#000000")

        # Marcas cada 1h y etiquetas cada 3h
        labeled_hours = {8, 11, 14, 17}
        for h in range(8, 18):
            hx = time_to_tl_x(h, 0)
            is_major = h in labeled_hours
            tick_bottom = tl_y + tl_h + (4 if is_major else 2)
            draw.line([hx, tl_y, hx, tick_bottom], fill="#000000", width=1)

            if is_major:
                h_str = f"{h:02d}h"
                bbox_h = draw.textbbox((0, 0), h_str, font=font_tick)
                hw = int(bbox_h[2] - bbox_h[0])
                tx = hx if h == 8 else (hx - hw if h == 17 else hx - hw // 2)
                draw.text((tx, tl_y + tl_h + 5), h_str, font=font_tick, fill="#000000")

        # Marcador de hora actual en Rojo (#D60000)
        cur_hour = now_ba.hour
        cur_min = now_ba.minute
        if 8 <= cur_hour <= 17:
            now_x = time_to_tl_x(cur_hour, cur_min)
            draw.line([now_x, tl_y - 4, now_x, tl_y + tl_h + 2], fill="#D60000", width=2)
            draw.polygon([(now_x - 3, tl_y - 5), (now_x + 3, tl_y - 5), (now_x, tl_y - 1)], fill="#D60000")

        draw.line([12, tl_y + 28, 444, tl_y + 28], fill="#000000", width=1)

        # DETERMINAR SI CORRESPONDE MOSTRAR LA BARRA DE TRÁFICO (Lunes a Viernes 15 a 19 hs)
        show_traffic = is_traffic_window(now_ba) and (traffic_info is not None)
        max_events = 5 if show_traffic else 6

        # REUNIONES FORMATO "PROPUESTA A"
        if not events:
            draw.rounded_rectangle([20, tl_y + 44, 436, 420 if show_traffic else 455], radius=4, outline="#000000", width=1, fill="#FFFFFF")
            draw.text((120, tl_y + 110), "Sin citas en las próximas 8 horas", font=font_title, fill="#008833")
            draw.text((95, tl_y + 135), "Tu calendario no registra compromisos en este período", font=font_label, fill="#000000")
        else:
            y_card = tl_y + 35
            card_h = 49
            gap = 6
            
            for evt in events[:max_events]:
                draw.rounded_rectangle([16, y_card, 440, y_card + card_h], radius=4, outline="#000000", width=1, fill="#FFFFFF")
                draw.rectangle([16, y_card, 21, y_card + card_h], fill="#0044CC")
                
                s_val = str(evt.get('start') or '--:--')
                e_val = str(evt.get('end') or '--:--')
                t_full = f"{s_val} – {e_val}"
                dur = str(evt.get("duration") or "30m")
                t_str = str(evt.get("title") or "Reunión")[:25]

                # Fila 1: Horario + Título grande en negrita (13px) al mismo nivel
                draw.text((28, y_card + 5), t_full, font=font_time, fill="#0044CC")
                draw.text((120, y_card + 4), "•", font=font_time, fill="#000000")
                draw.text((130, y_card + 4), t_str, font=font_t_big, fill="#000000")
                
                # Pastilla de duración a la derecha
                bbox_d = draw.textbbox((0, 0), dur, font=font_label)
                dw = int(bbox_d[2] - bbox_d[0])
                pw = max(dw + 8, 30)
                draw.rounded_rectangle([432 - pw, y_card + 5, 432, y_card + 20], radius=2, fill="#000000")
                draw.text((432 - pw + 4, y_card + 6), dur, font=font_label, fill="#FFFFFF")
                
                # Fila 2: Detalles en negro sólido (limpieza de URLs y caracteres incompatibles)
                loc_raw = str(evt.get("location") or "").strip()
                if evt.get("attendees"):
                    sub = f"👤 {', '.join(str(a) for a in evt['attendees'])}"
                elif loc_raw:
                    # Limpiar prefijos no imprimibles
                    loc_clean = re.sub(r'^[^\w\s📍🍽️👤]+', '', loc_raw).strip()
                    if loc_clean.startswith("http://") or loc_clean.startswith("https://"):
                        if "maps" in loc_clean.lower():
                            sub = "📍 Ubicación (Google Maps)"
                        elif "teams" in loc_clean.lower():
                            sub = "📍 Microsoft Teams"
                        else:
                            sub = "📍 Enlace externo"
                    elif "teams" in loc_clean.lower():
                        sub = "📍 Microsoft Teams"
                    elif not any(loc_clean.startswith(p) for p in ("📍", "🍽️", "👤")):
                        sub = f"📍 {loc_clean}"
                    else:
                        sub = loc_clean
                elif "almuerzo" in t_str.lower():
                    sub = "🍽️ Almuerzo"
                else:
                    sub = "📍 Microsoft Teams"

                draw.text((28, y_card + 28), sub[:48], font=font_label, fill="#000000")
                
                y_card += card_h + gap

        # BARRA DE 1 FILA: FORD BRONCO DINÁMICA + ETA A CASA (Solo activa de 15 a 18 hs L-V)
        if show_traffic:
            y_traffic = 432
            card_h_tr = 32
            t_dur = traffic_info.get("duration_str", "37 min")
            t_eta = traffic_info.get("eta_str", "--:--")
            t_stat = traffic_info.get("status", "FLUIDO")
            t_col = traffic_info.get("color", "#008833")

            draw.rounded_rectangle([16, y_traffic, 440, y_traffic + card_h_tr], radius=4, outline="#000000", width=1, fill="#FFFFFF")
            draw.rectangle([16, y_traffic, 21, y_traffic + card_h_tr], fill=t_col)

            # Silueta Ford Bronco con color según tráfico (Verde / Roja)
            draw_ford_bronco(draw, 26, y_traffic + 8, body_color=t_col)

            # Texto en 1 sola fila horizontal con etiqueta dinámica (Salida 17h o Salida inmediata)
            t_lbl = traffic_info.get("label", "A CASA")
            draw.text((58, y_traffic + 9), t_lbl, font=font_time, fill="#0044CC")
            bbox_lbl = draw.textbbox((0, 0), t_lbl, font=font_time)
            lw = int(bbox_lbl[2] - bbox_lbl[0])
            sep_x = 58 + lw + 6
            draw.text((sep_x, y_traffic + 8), "•", font=font_time, fill="#000000")
            draw.text((sep_x + 8, y_traffic + 8), f"{t_dur}  (Llegada {t_eta})", font=font_t_big, fill="#000000")

            # Pastilla de estado FLUIDO / DEMORADO
            bbox_st = draw.textbbox((0, 0), t_stat, font=font_label)
            sw = int(bbox_st[2] - bbox_st[0])
            spw = max(sw + 10, 48)
            draw.rounded_rectangle([432 - spw, y_traffic + 6, 432, y_traffic + 25], radius=2, fill=t_col)
            draw.text((432 - spw + 5, y_traffic + 9), t_stat, font=font_label, fill="#FFFFFF")

        # 3. PANEL FINANZAS (Paleta pura Spectra 6)
        draw.rounded_rectangle([454, 80, 792, 472], radius=6, outline="#000000", width=2, fill="#FFFFFF")
        draw.text((466, 92), "GOOGLE FINANCE", font=font_title, fill="#000000")
        draw.rounded_rectangle([720, 88, 780, 108], radius=3, fill="#000000")
        draw.text((727, 92), "CARTERA", font=font_meta, fill="#FFFFFF")
        draw.line([456, 114, 790, 114], fill="#000000", width=2)

        if not stocks:
            draw.rounded_rectangle([466, 180, 780, 370], radius=4, outline="#000000", width=1, fill="#FFFFFF")
            draw.text((530, 250), "Sin información disponible", font=font_title, fill="#000000")
            draw.text((485, 275), "No se pudieron obtener las cotizaciones de tu cartera", font=font_label, fill="#000000")
        else:
            card_w = 158
            card_h_st = 110
            row_gap_st = 6
            
            for idx, st in enumerate(stocks[:6]):
                r = idx // 2
                c = idx % 2
                x_c = 462 if c == 0 else 626
                y_c = 120 + r * (card_h_st + row_gap_st)
                
                draw.rounded_rectangle([x_c, y_c, x_c + card_w, y_c + card_h_st], radius=4, outline="#000000", width=1, fill="#FFFFFF")
                sym_str = str(st.get("sym") or "")
                draw.text((x_c + 7, y_c + 6), sym_str, font=font_body, fill="#000000")
                
                is_up = bool(st.get("up", True))
                badge_bg = "#008833" if is_up else "#D60000"
                arrow = "▲" if is_up else "▼"
                chg_text = f"{arrow} {str(st.get('change') or '0.00%')}"
                
                bbox = draw.textbbox((0, 0), chg_text, font=font_badge)
                tw = int(max(bbox[2] - bbox[0], 20))
                th = int(max(bbox[3] - bbox[1], 10))
                
                pill_pad_x = 5
                pill_pad_y = 2
                pill_x2 = int(x_c + card_w - 6)
                pill_x1 = int(max(pill_x2 - (tw + 2 * pill_pad_x), x_c + 60))
                pill_y1 = int(y_c + 5)
                pill_y2 = int(pill_y1 + th + 2 * pill_pad_y + 3)
                
                draw.rounded_rectangle([pill_x1, pill_y1, pill_x2, pill_y2], radius=3, fill=badge_bg)
                draw.text((pill_x1 + pill_pad_x, pill_y1 + pill_pad_y), chg_text, font=font_badge, fill="#FFFFFF")
                
                prc_str = str(st.get("price") or "0.00")
                draw.text((x_c + 7, y_c + 26), f"${prc_str}", font=font_price, fill="#000000")
                
                # Gráfico con fondo blanco puro y borde negro
                chart_x = x_c + 7
                chart_y = y_c + 48
                chart_w = 144
                chart_h = 36
                draw.rounded_rectangle([chart_x, chart_y, chart_x + chart_w, chart_y + chart_h], radius=3, fill="#FFFFFF", outline="#000000", width=1)
                draw.text((chart_x + 3, chart_y + 2), "60D", font=font_label, fill="#000000")
                
                candles = st.get("candles") or []
                clean_candles = []
                for cd in candles:
                    if isinstance(cd, (list, tuple)) and len(cd) == 4 and None not in cd:
                        try:
                            op, hi, lo, cl = float(cd[0]), float(cd[1]), float(cd[2]), float(cd[3])
                            if op > 0 and hi > 0 and lo > 0 and cl > 0:
                                clean_candles.append((op, hi, lo, cl))
                        except Exception:
                            pass

                if clean_candles and len(clean_candles) >= 2:
                    all_l = [cd[2] for cd in clean_candles]
                    all_h = [cd[3] for cd in clean_candles]
                    p_min, p_max = min(all_l), max(all_h)
                    p_range = p_max - p_min if p_max > p_min else 1.0
                    step = (chart_w - 8) / max(len(clean_candles) - 1, 1)
                    
                    for ci, (op, hi, lo, cl) in enumerate(clean_candles):
                        c_col = "#008833" if cl >= op else "#D60000"
                        cx = int(chart_x + 4 + ci * step)
                        
                        def to_y(val):
                            return int((chart_y + chart_h - 3) - ((val - p_min) / p_range * (chart_h - 6)))
                        
                        y_h = to_y(hi)
                        y_l = to_y(lo)
                        y_o = to_y(op)
                        y_c = to_y(cl)
                        
                        draw.line([cx, y_h, cx, y_l], fill=c_col, width=1)
                        bt = min(y_o, y_c)
                        bb = max(y_o, y_c)
                        if bb - bt < 1: bb = bt + 1
                        draw.rectangle([cx - 1, bt, cx + 1, bb], fill=c_col, outline=c_col)

                draw.line([x_c + 7, y_c + 89, x_c + card_w - 7, y_c + 89], fill="#000000", width=1)
                name_str = str(st.get("name") or st.get("sym") or "")[:22]
                draw.text((x_c + 7, y_c + 93), name_str, font=font_label, fill="#000000")

        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        png_bytes = buf.getvalue()
        b64_str = base64.b64encode(png_bytes).decode('ascii')
        
        with CACHE_LOCK:
            IMAGE_CACHE["bytes"] = png_bytes
            IMAGE_CACHE["b64"] = b64_str
            IMAGE_CACHE["timestamp"] = time.time()

        try:
            with open("dashboard.png", "wb") as f:
                f.write(png_bytes)
        except Exception:
            pass

        return png_bytes, b64_str
    except Exception as e:
        import traceback
        err_msg = f"Error: {e}\n{traceback.format_exc()}"
        print(f"[RENDER PNG] Error capturado: {err_msg}")
        fallback = Image.new('RGB', (800, 480), '#FFFFFF')
        d = ImageDraw.Draw(fallback)
        d.text((30, 30), err_msg[:350], fill="#D60000")
        buf = io.BytesIO()
        fallback.save(buf, format="PNG")
        fb_bytes = buf.getvalue()
        return fb_bytes, base64.b64encode(fb_bytes).decode('ascii')

def background_worker_loop():
    print("[BG WORKER] Iniciando carga de datos...")
    tz_ba = timezone(timedelta(hours=-3))

    def run_all_updates():
        now_ba = datetime.now(tz_ba)
        for name, fn in [
            ("Finanzas", update_finance_data_sync),
            ("Clima", update_weather_data_sync),
            ("Calendario", update_calendar_data_sync),
            ("Tráfico", lambda: update_traffic_eta_sync(now_ba))
        ]:
            try:
                fn()
            except Exception as e:
                print(f"[BG WORKER] Error en {name}: {e}")

    try:
        run_all_updates()
        render_png_dashboard()
        INITIAL_READY.set()
        print("[BG WORKER] Primera imagen generada con éxito con TODOS los datos.")
    except Exception as e:
        print(f"[BG WORKER] Error inicial: {e}")
        render_png_dashboard()
        INITIAL_READY.set()

    while True:
        time.sleep(300)
        try:
            run_all_updates()
            render_png_dashboard()
            print(f"[BG WORKER] Imagen actualizada atómicamente ({datetime.now().strftime('%H:%M:%S')})")
        except Exception as e:
            print(f"[BG WORKER] Error en ciclo: {e}")

class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True

class RequestHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        try:
            if self.path in ("/dashboard.png", "/image.png"):
                with CACHE_LOCK:
                    png_bytes = IMAGE_CACHE.get("bytes")
                
                # Espera sincronizada inicial si aún no terminó la primera pasada
                if not png_bytes:
                    INITIAL_READY.wait(timeout=20)
                    with CACHE_LOCK:
                        png_bytes = IMAGE_CACHE.get("bytes")

                if not png_bytes and os.path.exists("dashboard.png"):
                    with open("dashboard.png", "rb") as f:
                        png_bytes = f.read()

                if not png_bytes:
                    png_bytes, _ = render_png_dashboard()

                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_bytes)))
                self.send_header("Connection", "close")
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(png_bytes)
                return

            elif self.path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Connection", "close")
                self.end_headers()
                return

            elif self.path == "/api/finance":
                with CACHE_LOCK:
                    data = FINANCE_CACHE.get("data", [])
                body = json.dumps(data).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
                return

            elif self.path == "/api/calendar":
                with CACHE_LOCK:
                    events = CALENDAR_CACHE.get("events", [])
                body = json.dumps(events).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
                return

            elif self.path.startswith("/api/debug_weather"):
                update_weather_data_sync()
                tz_ba = timezone(timedelta(hours=-3))
                now_ba = datetime.now(tz_ba)
                with CACHE_LOCK:
                    wdata = WEATHER_CACHE.get("data")
                    wdebug = dict(WEATHER_CACHE.get("debug", {}))
                
                h_now = now_ba.hour
                api_day_val = wdata.get("current", {}).get("is_day") if wdata else None
                if 7 <= h_now < 19:
                    is_day_calc = True
                    is_day_rule = "7 <= hora < 19 (Pleno día en Buenos Aires)"
                elif h_now >= 20 or h_now < 6:
                    is_day_calc = False
                    is_day_rule = "hora >= 20 o hora < 6 (Noche cerrada en Buenos Aires)"
                else:
                    if api_day_val is not None:
                        is_day_calc = bool(api_day_val)
                        is_day_rule = f"Transición crepuscular (usa flag API: {api_day_val})"
                    else:
                        is_day_calc = (h_now == 6 and now_ba.minute >= 45) or (h_now == 19 and now_ba.minute <= 15)
                        is_day_rule = "Transición crepuscular (cálculo astronómico local)"

                code_val = wdata.get("current", {}).get("weather_code", 1) if wdata else 1
                if not is_day_calc and code_val in (0, 1):
                    icon_name = "LUNA creciente (amarilla con cráter)"
                elif code_val in (0, 1):
                    icon_name = "SOL con rayos (amarillo)"
                elif code_val == 2:
                    icon_name = f"PARCIALMENTE NUBLADO ({'Sol' if is_day_calc else 'Luna'} detrás de nube)"
                elif code_val in (3, 45, 48):
                    icon_name = "NUBLADO / NIEBLA (Nube blanca pura)"
                elif (70 <= code_val <= 79) or (85 <= code_val <= 86):
                    icon_name = "NIEVE (Nube con copos azules)"
                elif code_val in (95, 96, 99) or code_val > 90:
                    icon_name = "TORMENTA (Nube con rayo amarillo)"
                elif (50 <= code_val <= 69) or (80 <= code_val <= 82):
                    icon_name = "LLUVIA (Nube con gotas azules)"
                else:
                    icon_name = f"{'SOL con rayos' if is_day_calc else 'LUNA'} (por defecto)"

                desc_text_final = "Despejado" if is_day_calc else "Cielo claro"
                if wdata and "desc_text" in wdata.get("current", {}):
                    desc_text_final = wdata["current"]["desc_text"]
                elif code_val == 2:
                    desc_text_final = "Mayormente despejado" if is_day_calc else "Parcialmente nublado"
                elif code_val == 3:
                    desc_text_final = "Nublado"

                google_weather_test = {}
                if GOOGLE_MAPS_API_KEY:
                    try:
                        url_gw = f"https://weather.googleapis.com/v1/forecast/days:lookup?key={GOOGLE_MAPS_API_KEY}&location.latitude={AEROPARQUE_LAT}&location.longitude={AEROPARQUE_LON}&days=10&pageSize=10&unitsSystem=METRIC"
                        req_gw = urllib.request.Request(url_gw, headers={'User-Agent': 'reTerminal/2.0'})
                        with urllib.request.urlopen(req_gw, timeout=6) as r_gw:
                            google_weather_test = {
                                "status": "ENABLED",
                                "http_code": r_gw.status,
                                "response": json.loads(r_gw.read().decode('utf-8', errors='ignore'))
                            }
                    except urllib.error.HTTPError as he:
                        err_body = he.read().decode('utf-8', errors='ignore')
                        try:
                            err_json = json.loads(err_body)
                        except Exception:
                            err_json = err_body
                        google_weather_test = {
                            "status": "ERROR_OR_DISABLED",
                            "http_code": he.code,
                            "details": err_json
                        }
                    except Exception as ge:
                        google_weather_test = {"status": "EXCEPTION", "error": str(ge)}
                else:
                    google_weather_test = {"status": "NO_API_KEY_SET"}

                weather_report = {
                    "google_weather_api_test": google_weather_test,
                    "now_ba": now_ba.strftime("%Y-%m-%d %H:%M:%S"),
                    "station": "Aeroparque Jorge Newbery (SABE, lat: -34.5586, lon: -58.4164)",
                    "calculated_is_day": is_day_calc,
                    "day_night_rule_applied": is_day_rule,
                    "icon_drawn_on_screen": icon_name,
                    "current_weather": {
                        "temperature": f"{wdata.get('current', {}).get('temperature_2m')}°C" if wdata else "N/A",
                        "weather_code": code_val,
                        "desc_text": desc_text_final,
                        "api_is_day_flag": api_day_val
                    },
                    "daily_forecast": {
                        "temp_min_today": f"{wdata.get('daily', {}).get('temperature_2m_min', [None])[0]}°C" if wdata else "N/A",
                        "temp_max_today": f"{wdata.get('daily', {}).get('temperature_2m_max', [None])[0]}°C" if wdata else "N/A",
                        "forecast_days_available": len(wdata.get("daily", {}).get("time", [])) if wdata else 0
                    },
                    "debug_details": wdebug
                }
                body = json.dumps(weather_report, indent=2, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
                return

            elif self.path.startswith("/api/debug_calendar"):
                update_calendar_data_sync()
                with CACHE_LOCK:
                    cal_copy = {
                        "events_window": [
                            {"title": e["title"], "start": e["start"], "end": e["end"], "duration": e["duration"], "location": e["location"]}
                            for e in CALENDAR_CACHE.get("events", [])
                        ],
                        "timeline_events": [
                            {"start": e["start_dt"].strftime("%H:%M"), "end": e["end_dt"].strftime("%H:%M")}
                            for e in CALENDAR_CACHE.get("today_all_events", [])
                        ],
                        "debug_info": CALENDAR_CACHE.get("debug", {})
                    }
                body = json.dumps(cal_copy, indent=2, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
                return

            elif self.path.startswith("/api/debug_traffic"):
                tz_ba = timezone(timedelta(hours=-3))
                now_ba = datetime.now(tz_ba)
                # Ejecutar SIEMPRE la consulta en vivo para diagnóstico inmediato
                update_traffic_eta_sync(now_ba, force_check=True)
                with CACHE_LOCK:
                    tr_copy = dict(TRAFFIC_CACHE.get("debug", {}))
                    tr_copy["current_traffic_data"] = TRAFFIC_CACHE.get("data")
                body = json.dumps(tr_copy, indent=2, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
                return

            elif self.path in ("/", "/index.html"):
                with CACHE_LOCK:
                    b64_str = IMAGE_CACHE.get("b64")
                if not b64_str:
                    INITIAL_READY.wait(timeout=20)
                    with CACHE_LOCK:
                        b64_str = IMAGE_CACHE.get("b64")
                if not b64_str:
                    _, b64_str = render_png_dashboard()

                html = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=800, height=480, initial-scale=1.0">
  <title>reTerminal E1002 - Dashboard</title>
  <style>
    * {{ margin:0; padding:0; box-sizing:border-box; background:#FFFFFF; }}
    body {{ width:800px; height:480px; overflow:hidden; }}
    img {{ width:800px; height:480px; display:block; }}
  </style>
</head>
<body>
  <img src="data:image/png;base64,{b64_str}" alt="Dashboard E-Paper">
</body>
</html>"""
                body = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.end_headers()
                self.wfile.write(body)
                return

            return super().do_GET()
        except Exception:
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"OK")

if __name__ == "__main__":
    print(f"Servidor escuchando en el puerto {PORT}...")
    bg_thread = threading.Thread(target=background_worker_loop, daemon=True)
    bg_thread.start()
    server = ThreadedHTTPServer(("", PORT), RequestHandler)
    server.serve_forever()

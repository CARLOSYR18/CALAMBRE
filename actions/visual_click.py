# -*- coding: utf-8 -*-
"""
visual_click.py  -  Automatizacion visual de JARVIS
Optimizado para Blackboard Ultra (senati.blackboard.com) y sitios similares.
Estrategia: la IA identifica la letra correcta (A/B/C/D), luego OpenCV
localiza el radio button vacio con template matching - mucho mas preciso
que pedirle coordenadas pixel-perfect a la IA.
"""

import json
import urllib.request
import base64
import io
import re
import time
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
API_FILE = BASE_DIR / "config" / "api_keys.json"


# ─── helpers basicos ─────────────────────────────────────────────────────────

def _get_api_key() -> str:
    if not API_FILE.exists():
        return ""
    try:
        data = json.loads(API_FILE.read_text(encoding="utf-8"))
        return data.get("openrouter_api_key", "")
    except Exception:
        return ""


def _get_dpi_scale() -> float:
    try:
        import ctypes
        hdc = ctypes.windll.user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)
        ctypes.windll.user32.ReleaseDC(0, hdc)
        return dpi / 96.0
    except Exception:
        return 1.0


def _hide_jarvis():
    jarvis_win = None
    jarvis_mini = None
    try:
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QTimer
        app = QApplication.instance()
        if not app:
            return jarvis_win, jarvis_mini
        for widget in app.topLevelWidgets():
            cls = type(widget).__name__
            if cls == "MainWindow" and widget.isVisible():
                jarvis_win = widget
            elif cls == "MiniBar" and widget.isVisible():
                jarvis_mini = widget
        if not jarvis_win and not jarvis_mini:
            return jarvis_win, jarvis_mini
        done = threading.Event()
        def _do_hide():
            try:
                if jarvis_win: jarvis_win.hide()
                if jarvis_mini: jarvis_mini.hide()
            finally:
                done.set()
        QTimer.singleShot(0, _do_hide)
        done.wait(timeout=1.0)
        time.sleep(0.2)
    except Exception:
        pass
    return jarvis_win, jarvis_mini


def _restore_jarvis(jarvis_win, jarvis_mini):
    try:
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QTimer
        app = QApplication.instance()
        if not app:
            return
        def _do_restore():
            try:
                if jarvis_win:
                    jarvis_win.show()
                    jarvis_win.raise_()
                elif jarvis_mini:
                    jarvis_mini.show()
                    jarvis_mini.raise_()
            except Exception:
                pass
        QTimer.singleShot(0, _do_restore)
    except Exception:
        pass


def _capture_screen():
    """
    Oculta JARVIS, captura pantalla, restaura JARVIS.
    Retorna (img_pil, img_b64, scale_x, scale_y, orig_w, orig_h, new_w, new_h)
    """
    import mss
    from PIL import Image
    jarvis_win, jarvis_mini = _hide_jarvis()
    try:
        with mss.mss() as sct:
            mon = sct.monitors[1]
            sct_img = sct.grab(mon)
            orig_w, orig_h = sct_img.width, sct_img.height
            img = Image.frombytes("RGB", (orig_w, orig_h), sct_img.bgra, "raw", "BGRX")
    finally:
        _restore_jarvis(jarvis_win, jarvis_mini)

    api_img = img.copy()
    api_img.thumbnail((1280, 720), Image.Resampling.LANCZOS)
    new_w, new_h = api_img.size
    scale_x = orig_w / new_w
    scale_y = orig_h / new_h

    buf = io.BytesIO()
    api_img.save(buf, format="JPEG", quality=85)
    img_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    return img, img_b64, scale_x, scale_y, orig_w, orig_h, new_w, new_h


def _call_vision_api(api_key: str, prompt: str, img_b64: str, max_tokens: int = 120) -> str:
    payload = {
        "model": "google/gemini-2.5-flash",
        "max_tokens": max_tokens,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}}
            ]
        }]
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "HTTP-Referer": "https://github.com/jarvis-beta",
        "X-Title": "JARVIS UI Automation",
        "Content-Type": "application/json"
    }
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "choices" in data and data["choices"]:
        return data["choices"][0]["message"]["content"].strip()
    raise ValueError("Respuesta inesperada de OpenRouter")


def _parse_coords(raw: str):
    match = re.search(r"\[\s*(\d+)\s*,\s*(\d+)\s*\]", raw)
    if match:
        return int(match.group(1)), int(match.group(2))
    match2 = re.search(r"[Xx]\s*[=:]\s*(\d+)[^\d]+[Yy]\s*[=:]\s*(\d+)", raw)
    if match2:
        return int(match2.group(1)), int(match2.group(2))
    return None


def _do_click(x: int, y: int, log_fn=None):
    import pyautogui
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
    if log_fn:
        log_fn(f"   Moviendo a ({x}, {y})...")
    pyautogui.moveTo(x, y, duration=0.25, tween=pyautogui.easeInOutQuad)
    time.sleep(0.08)
    pyautogui.click()


# ─── BLACKBOARD: localizar radio button por template matching ────────────────

def _find_radio_buttons_opencv(img_pil, scale_x, scale_y, dpi_scale):
    """
    Busca todos los radio buttons vacios en la imagen usando OpenCV HoughCircles.
    Retorna lista de (real_x, real_y) en coordenadas logicas del OS.
    Blackboard Ultra usa circulos de ~16-20px de diametro, borde gris/negro.
    """
    try:
        import cv2
        import numpy as np
        from PIL import Image

        img_np = np.array(img_pil.convert("L"))  # escala de grises

        # Escalar la imagen API de vuelta al tamano original para mejor precision
        # (ya viene en tamano reducido, trabajamos en ese tamano)
        # Blackboard radio buttons: ~8-14px radio en pantalla 1080p, ~5-9px en 720p
        circles = cv2.HoughCircles(
            img_np,
            cv2.HOUGH_GRADIENT,
            dp=1,
            minDist=20,
            param1=50,
            param2=18,
            minRadius=5,
            maxRadius=14
        )

        if circles is None:
            return []

        results = []
        circles = np.round(circles[0, :]).astype("int")
        for (cx, cy, r) in circles:
            # Verificar que sea radio button vacio: pixel central claro, borde oscuro
            roi = img_np[max(0, cy-r):cy+r, max(0, cx-r):cx+r]
            if roi.size == 0:
                continue
            center_val = img_np[cy, cx] if 0 <= cy < img_np.shape[0] and 0 <= cx < img_np.shape[1] else 0
            # Radio button vacio: centro blanco/claro (>180), borde mas oscuro
            if center_val > 160:
                # Convertir a coordenadas reales del OS
                real_x = int((cx * scale_x) / dpi_scale)
                real_y = int((cy * scale_y) / dpi_scale)
                results.append((real_x, real_y, cx, cy))

        return results
    except ImportError:
        return []
    except Exception:
        return []


def _find_letter_y_position(img_pil, letter: str):
    """
    Busca la posicion Y aproximada de la letra A/B/C/D en la imagen
    usando deteccion de texto simple por color/contraste.
    Retorna la Y en coordenadas de imagen API, o None.
    """
    try:
        import cv2
        import numpy as np

        img_np = np.array(img_pil.convert("RGB"))
        h, w = img_np.shape[:2]

        # En Blackboard las letras A/B/C/D estan en una columna fija (~x=170-200 en 1366px)
        # En imagen 1280px seria ~x=155-185
        # Buscamos en esa franja vertical
        x_start = int(w * 0.10)
        x_end   = int(w * 0.18)
        strip = img_np[:, x_start:x_end]

        # Convertir a gris y buscar texto oscuro (las letras son negras/grises)
        gray = cv2.cvtColor(strip, cv2.COLOR_RGB2GRAY)
        # Umbral: pixeles oscuros son texto
        _, thresh = cv2.threshold(gray, 80, 255, cv2.THRESH_BINARY_INV)
        # Encontrar contornos de texto
        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # Los contornos de letras tienen tamano medio (~10-20px alto)
        candidates = []
        for cnt in contours:
            x, y, cw, ch = cv2.boundingRect(cnt)
            if 8 <= ch <= 25 and 4 <= cw <= 20:
                candidates.append((y + ch // 2, y))

        # Las opciones A B C D estan distribuidas verticalmente
        # Ordenar por Y y tomar las 4 primeras agrupadas
        if not candidates:
            return None

        candidates.sort()
        # Agrupar cercanas (misma opcion puede tener varios contornos)
        groups = []
        for cy, _ in candidates:
            placed = False
            for g in groups:
                if abs(cy - g[0]) < 30:
                    placed = True
                    break
            if not placed:
                groups.append((cy,))

        # Mapear letra a indice
        letter_map = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4}
        idx = letter_map.get(letter.upper().strip(), -1)
        if idx < 0 or idx >= len(groups):
            return None

        return groups[idx][0]

    except Exception:
        return None


def _click_blackboard_option(img_pil, letter: str, scale_x, scale_y, dpi_scale, log_fn=None):
    """
    Estrategia optimizada para Blackboard Ultra:
    1. Encontrar todos los radio buttons vacios con OpenCV
    2. Encontrar la posicion Y de la letra indicada
    3. Hacer clic en el radio button mas cercano a esa Y
    4. Si falla, fallback a coordenadas directas del texto
    Retorna (real_x, real_y) o None si falla.
    """
    letter = letter.upper().strip()
    if log_fn:
        log_fn(f"🔍 Buscando radio button para opcion {letter} con OpenCV...")

    radio_buttons = _find_radio_buttons_opencv(img_pil, scale_x, scale_y, dpi_scale)
    if log_fn:
        log_fn(f"   Encontrados {len(radio_buttons)} radio buttons")

    if not radio_buttons:
        return None

    # Buscar la Y de la letra en la imagen
    letter_y_api = _find_letter_y_position(img_pil, letter)

    if letter_y_api is not None:
        # Convertir Y de imagen a coordenadas reales
        target_real_y = int((letter_y_api * scale_y) / dpi_scale)
        if log_fn:
            log_fn(f"   Letra {letter} detectada en Y={letter_y_api} (imagen) -> Y={target_real_y} (real)")

        # Encontrar el radio button con Y mas cercana
        best = min(radio_buttons, key=lambda rb: abs(rb[1] - target_real_y))
        if log_fn:
            log_fn(f"   Radio button mas cercano: ({best[0]}, {best[1]})")
        return best[0], best[1]
    else:
        # Sin deteccion de letra: usar indice (A=0, B=1, C=2, D=3)
        letter_map = {"A": 0, "B": 1, "C": 2, "D": 3}
        idx = letter_map.get(letter, 0)
        # Ordenar radio buttons por Y
        sorted_rb = sorted(radio_buttons, key=lambda rb: rb[1])
        if idx < len(sorted_rb):
            rb = sorted_rb[idx]
            if log_fn:
                log_fn(f"   Usando radio button #{idx}: ({rb[0]}, {rb[1]})")
            return rb[0], rb[1]
        elif sorted_rb:
            rb = sorted_rb[0]
            return rb[0], rb[1]

    return None


# ─── visual_click: clic en elemento generico ─────────────────────────────────

def visual_click(parameters: dict, player=None) -> str:
    element_desc = parameters.get("element_description", "").strip()
    if not element_desc:
        return "Error: No se especifico el elemento a cliquear."

    api_key = _get_api_key()
    if not api_key:
        return "Error: No se encontro openrouter_api_key."

    try:
        import mss, pyautogui
        from PIL import Image
    except ImportError as e:
        return f"Error: Faltan dependencias ({e})."

    log = (lambda msg: player.write_log(msg)) if player else (lambda msg: None)
    log(f"Buscando elemento: '{element_desc}'...")

    try:
        _img, img_b64, scale_x, scale_y, orig_w, orig_h, new_w, new_h = _capture_screen()
        dpi_scale = _get_dpi_scale()

        prompt = (
            f"Imagen {new_w}x{new_h}px. "
            f"Localiza el centro del elemento: '{element_desc}'. "
            "Responde SOLO [X, Y] o [] si no existe. Sin texto extra."
        )
        raw = _call_vision_api(api_key, prompt, img_b64, max_tokens=40)
        log(f"IA: {raw}")

        if re.match(r"^\[\s*\]$", raw.strip()):
            return f"Elemento '{element_desc}' no encontrado."

        coords = _parse_coords(raw)
        if not coords:
            return f"No se pudieron parsear coordenadas: {raw}"

        ai_x, ai_y = coords
        real_x = int((ai_x * scale_x) / dpi_scale)
        real_y = int((ai_y * scale_y) / dpi_scale)

        if not (0 <= real_x <= orig_w and 0 <= real_y <= orig_h):
            return f"Coordenadas fuera de pantalla: ({real_x},{real_y})"

        _do_click(real_x, real_y, log_fn=log)
        return f"Clic en '{element_desc}' ({real_x},{real_y})"

    except Exception as e:
        return f"Error en visual_click: {e}"


# ─── exam_answer_and_click: responder una pregunta de examen ─────────────────

def exam_answer_and_click(parameters: dict, player=None) -> str:
    """
    Analiza la pantalla, determina la respuesta correcta con IA,
    y usa OpenCV para encontrar y clickear el radio button exacto.
    Optimizado para Blackboard Ultra.
    """
    api_key = _get_api_key()
    if not api_key:
        return "Error: No se encontro openrouter_api_key."

    try:
        import mss, pyautogui
        from PIL import Image
    except ImportError as e:
        return f"Error: Faltan dependencias ({e})."

    context = parameters.get("context", "").strip()
    log = (lambda msg: player.write_log(msg)) if player else (lambda msg: None)
    log("Analizando pregunta en pantalla...")

    try:
        img_pil, img_b64, scale_x, scale_y, orig_w, orig_h, new_w, new_h = _capture_screen()
        dpi_scale = _get_dpi_scale()

        context_line = f"\nContexto: {context}" if context else ""

        # PASO 1: la IA solo necesita decir la letra correcta - no coordenadas
        prompt = (
            f"Captura de examen {new_w}x{new_h}px.{context_line}\n\n"
            "Tarea:\n"
            "1. Lee la pregunta visible.\n"
            "2. Identifica las opciones A, B, C, D.\n"
            "3. Determina cual es la correcta.\n\n"
            "Responde SOLO con JSON (sin markdown):\n"
            '{"pregunta": "texto breve", "letra": "A", "opcion": "texto de la opcion", "razon": "breve"}\n'
            "La letra debe ser exactamente A, B, C o D."
        )

        log("Enviando a IA...")
        raw = _call_vision_api(api_key, prompt, img_b64, max_tokens=200)
        log(f"IA: {raw[:150]}")

        clean = re.sub(r"```(?:json)?|```", "", raw).strip()
        try:
            result = json.loads(clean)
        except json.JSONDecodeError:
            jm = re.search(r"\{.*\}", clean, re.DOTALL)
            result = json.loads(jm.group(0)) if jm else {}

        if "error" in result:
            return f"IA reporto: {result['error']}"

        letra = result.get("letra", "").strip().upper()
        pregunta = result.get("pregunta", "?")
        opcion = result.get("opcion", "?")
        razon = result.get("razon", "")

        if not letra or letra not in "ABCDE":
            return f"IA no devolvio letra valida. Respuesta: {raw}"

        log(f"Pregunta: {pregunta}")
        log(f"Respuesta correcta: {letra} - {opcion}")
        log(f"Razon: {razon}")

        # PASO 2: OpenCV busca el radio button de esa letra
        coords = _click_blackboard_option(img_pil, letra, scale_x, scale_y, dpi_scale, log_fn=log)

        if coords:
            real_x, real_y = coords
            log(f"Radio button encontrado: ({real_x}, {real_y})")
            _do_click(real_x, real_y, log_fn=log)
            time.sleep(0.4)

            # PASO 3: verificar que quedo marcado
            img_pil2, img_b64_2, sx2, sy2, ow2, oh2, nw2, nh2 = _capture_screen()
            verify_prompt = (
                f"En esta captura {nw2}x{nh2}px, "
                f"la opcion {letra} del examen, "
                "el radio button esta MARCADO (circulo relleno/punto interior)? "
                'Responde solo: {"marcado": true} o {"marcado": false}'
            )
            try:
                raw_v = _call_vision_api(api_key, verify_prompt, img_b64_2, max_tokens=30)
                clean_v = re.sub(r"```(?:json)?|```", "", raw_v).strip()
                vres = json.loads(clean_v)
                if not vres.get("marcado", True):
                    log("Radio button no marcado, reintentando con clic en el texto...")
                    # Fallback: pedir coordenadas del texto directamente
                    fb_prompt = (
                        f"Imagen {nw2}x{nh2}px. "
                        f"Dame las coordenadas del INICIO DEL TEXTO de la opcion {letra} "
                        "(no el circulo, el texto que sigue a la letra). "
                        "Solo [X, Y]."
                    )
                    raw_fb = _call_vision_api(api_key, fb_prompt, img_b64_2, max_tokens=30)
                    fb_coords = _parse_coords(raw_fb)
                    if fb_coords:
                        fx = int((fb_coords[0] * sx2) / dpi_scale)
                        fy = int((fb_coords[1] * sy2) / dpi_scale)
                        log(f"Fallback clic en texto: ({fx}, {fy})")
                        _do_click(fx, fy, log_fn=log)
            except Exception as ve:
                log(f"Verificacion omitida: {ve}")

        else:
            # OpenCV fallo, usar IA para coordenadas como ultimo recurso
            log("OpenCV no encontro radio buttons, usando coordenadas de IA...")
            fb_prompt = (
                f"Imagen {new_w}x{new_h}px. "
                f"Dame las coordenadas del radio button (circulo) de la opcion {letra}. "
                "Solo [X, Y]."
            )
            raw_fb = _call_vision_api(api_key, fb_prompt, img_b64, max_tokens=30)
            fb_coords = _parse_coords(raw_fb)
            if fb_coords:
                real_x = int((fb_coords[0] * scale_x) / dpi_scale)
                real_y = int((fb_coords[1] * scale_y) / dpi_scale)
                _do_click(real_x, real_y, log_fn=log)
            else:
                return f"No se pudo localizar el radio button de la opcion {letra}."

        return (
            f"Respondido: {letra} - {opcion}\n"
            f"Pregunta: {pregunta}\n"
            f"Razon: {razon}"
        )

    except Exception as e:
        return f"Error en exam_answer_and_click: {e}"


# ─── exam_solve_all: resolver examen completo ────────────────────────────────

def exam_solve_all(parameters: dict, player=None) -> str:
    """
    Resuelve automaticamente todas las preguntas visibles en pantalla.
    Optimizado para Blackboard Ultra: usa OpenCV para radio buttons.
    """
    api_key = _get_api_key()
    if not api_key:
        return "Error: No se encontro openrouter_api_key."

    try:
        import mss, pyautogui
        from PIL import Image
    except ImportError as e:
        return f"Error: Faltan dependencias ({e})."

    max_q      = int(parameters.get("max_questions", 50))
    delay      = float(parameters.get("delay_between", 2.5))
    next_btn   = parameters.get("next_button_text", "").strip()
    context    = parameters.get("context", "").strip()

    log = (lambda msg: player.write_log(msg)) if player else (lambda msg: None)
    log(f"Iniciando examen automatico (max {max_q} preguntas)...")

    resultados = []
    preguntas_anteriores = []

    for i in range(1, max_q + 1):
        log(f"\n--- Pregunta {i}/{max_q} ---")
        time.sleep(0.5)

        try:
            img_pil, img_b64, scale_x, scale_y, orig_w, orig_h, new_w, new_h = _capture_screen()
            dpi_scale = _get_dpi_scale()

            historial = ""
            if preguntas_anteriores:
                historial = "\nYa respondidas (no repetir):\n" + \
                    "\n".join(f"- {p}" for p in preguntas_anteriores[-3:])

            context_line = f"\nContexto: {context}" if context else ""

            prompt = (
                f"Captura de examen Blackboard {new_w}x{new_h}px.{context_line}{historial}\n\n"
                "Tarea:\n"
                "1. Identifica la pregunta activa (sin responder).\n"
                "2. Lee sus opciones A, B, C, D.\n"
                "3. Determina la correcta.\n"
                "4. Indica si hay boton Siguiente/Continuar visible.\n\n"
                "Si no hay mas preguntas sin responder: {\"fin\": true}\n\n"
                "JSON estricto:\n"
                '{"pregunta": "texto", "letra": "A", "opcion": "texto", "razon": "breve", '
                '"hay_siguiente": true/false}'
            )

            raw = _call_vision_api(api_key, prompt, img_b64, max_tokens=250)
            log(f"IA: {raw[:200]}")

            clean = re.sub(r"```(?:json)?|```", "", raw).strip()
            try:
                result = json.loads(clean)
            except json.JSONDecodeError:
                jm = re.search(r"\{.*\}", clean, re.DOTALL)
                result = json.loads(jm.group(0)) if jm else {}

            if result.get("fin"):
                log("Fin del examen detectado.")
                break

            if "error" in result:
                log(f"IA reporto error: {result['error']}")
                break

            letra  = result.get("letra", "").strip().upper()
            pregunta = result.get("pregunta", f"Pregunta {i}")
            opcion = result.get("opcion", "?")
            razon  = result.get("razon", "")

            if not letra or letra not in "ABCDE":
                log("Letra no valida, deteniendo.")
                break

            log(f"Pregunta: {pregunta}")
            log(f"Respuesta: {letra} - {opcion} | {razon}")

            # Usar OpenCV para encontrar el radio button
            coords = _click_blackboard_option(img_pil, letra, scale_x, scale_y, dpi_scale, log_fn=log)

            if coords:
                real_x, real_y = coords
                _do_click(real_x, real_y, log_fn=log)
            else:
                # Fallback IA
                log("OpenCV fallo, pidiendo coordenadas a IA...")
                fb_prompt = (
                    f"Imagen {new_w}x{new_h}px. "
                    f"Coordenadas del radio button de opcion {letra}. Solo [X, Y]."
                )
                raw_fb = _call_vision_api(api_key, fb_prompt, img_b64, max_tokens=30)
                fb_coords = _parse_coords(raw_fb)
                if fb_coords:
                    real_x = int((fb_coords[0] * scale_x) / dpi_scale)
                    real_y = int((fb_coords[1] * scale_y) / dpi_scale)
                    _do_click(real_x, real_y, log_fn=log)
                    coords = (real_x, real_y)
                else:
                    log("No se pudo localizar el radio button. Saltando.")
                    continue

            preguntas_anteriores.append(f"{pregunta} -> {letra}")
            resultados.append({"n": i, "pregunta": pregunta, "letra": letra, "opcion": opcion})

            time.sleep(delay * 0.4)

            # Avanzar a siguiente
            hay_sig = result.get("hay_siguiente", False)
            if hay_sig or next_btn:
                btn_texto = next_btn or "Siguiente"
                log(f"Buscando boton '{btn_texto}'...")
                time.sleep(delay * 0.4)
                r = visual_click({"element_description": btn_texto}, player=player)
                log(f"   {r}")
                if "no encontrado" in r.lower() and not next_btn:
                    for alt in ["Continuar", "Next", "Continue"]:
                        r2 = visual_click({"element_description": alt}, player=player)
                        if "Clic" in r2:
                            log(f"   Boton '{alt}' encontrado.")
                            break

            time.sleep(delay)

        except Exception as e:
            log(f"Error en pregunta {i}: {e}")
            break

    if resultados:
        resumen = f"\nEXAMEN COMPLETADO: {len(resultados)} pregunta(s)\n"
        for r in resultados:
            resumen += f"  {r['n']}. {r['pregunta'][:55]}... -> {r['letra']}: {r['opcion'][:30]}\n"
        log(resumen)
        return resumen
    else:
        return "No se respondio ninguna pregunta. Verifica que el examen este visible."
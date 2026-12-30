#!/usr/bin/env python3
"""
IPTV curado v12: canales nacionales del Peru + Arequipa + deportes.

Fuentes oficiales de iptv-org:
  Peru (fuente completa con todas las alternativas):
    https://raw.githubusercontent.com/iptv-org/iptv/master/streams/pe.m3u
  Arequipa:
    https://iptv-org.github.io/iptv/subdivisions/pe-are.m3u
  Deportes:
    https://iptv-org.github.io/iptv/categories/sports.m3u

Criterios:
- Mantiene los canales nacionales peruanos seleccionados.
- Elimina los canales regionales del resto del Peru.
- Mantiene automaticamente los canales clasificados como Arequipa.
- Mantiene deportes de Peru, Latinoamerica y Espana.
- Elimina duplicados por tvg-id; si falta, usa nombre normalizado.
- Conserva la mejor señal disponible.
- Si un canal peruano tiene varias URLs, prueba cuales responden antes de elegir.
- Excluye [Geo-blocked], [Not 24/7] y [Offline].
- Prioriza los canales peruanos mas comunes.
- En Deportes Latinoamerica prioriza marcas conocidas como TyC Sports,
  ESPN, TNT Sports, FOX Sports, DSports, Claro Sports, Win Sports,
  GolTV, Tigo Sports, SporTV y Premiere cuando esten disponibles.

Orden inicial aproximado:
  America TV
  Latina
  ATV
  Panamericana TV
  TV Peru
  L1
  L1 Max
  Movistar Deportes
  Canal N
  ATV+
  Global TV
  La Tele
  Gol Peru
  Ovacion TV
  ...resto de nacionales...
  ...Arequipa...
  ...deportes Latinoamerica...
  ...deportes Espana...

Uso:
    python generate_playlist.py

Salida:
    playlist.m3u
"""

from __future__ import annotations

import concurrent.futures
import csv
import os
import shutil
import tempfile
import time
import subprocess
import http.client
import ipaddress
import re
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

PERU_URL = "https://raw.githubusercontent.com/iptv-org/iptv/master/streams/pe.m3u"
AREQUIPA_URL = "https://iptv-org.github.io/iptv/subdivisions/pe-are.m3u"
SPORTS_URL = "https://iptv-org.github.io/iptv/categories/sports.m3u"
OUTPUT = "playlist.m3u"

# ---------------------------------------------------------------------------
# MODO IPTV SMARTERS
# ---------------------------------------------------------------------------
# Esta versión prioriza compatibilidad con el reproductor interno de
# IPTV Smarters. Para canales problemáticos se prefieren URLs HLS simples
# sin Referer, User-Agent especial ni puertos TLS no estándar.
SMARTERS_COMPATIBILITY_MODE = True

# ---------------------------------------------------------------------------
# OVERRIDES DE COMPATIBILIDAD
# ---------------------------------------------------------------------------
# Algunas apps IPTV no interpretan directivas VLC como #EXTVLCOPT:http-referrer.
# Para esos casos forzamos una URL HLS directa sin headers adicionales.
COMPATIBILITY_OVERRIDES = {}

# La auditoria del 19-11-2026 confirmo que estas URLs permitieron obtener
# un segmento desde GitHub. Las mantenemos como preferencia, NO como override
# obligatorio: si dejan de responder y otra alternativa funciona, cambiaremos.
RECENTLY_VERIFIED = {
    "tvperu.pe": "http://190.93.224.42/TV-PERU/index.m3u8",
    "tvperunoticias.pe": "http://190.93.224.42/TV-PERU-NOTICIAS/index.m3u8",
}

# Informe descargable opcional del generador.
SELECTION_REPORT = "source_selection_report.csv"
EXTRA_COUNTRIES = ("br", "mx", "cl")

# Esta URL de Canal N da imagen sin audio en Fire TV del usuario.
REPORTED_SILENT_STREAMS = {"canaln.pe": {"http://190.108.91.206:9050/play/a0bd/index.m3u8"}}

# IMPORTANTE:
# La v8 mantiene las preferencias de fuentes y añade compatibilidad IPTV Smarters.
# peruanos principales cuando iptv-org publica mas de una URL.
# Para TV Peru se fuerza una alternativa HLS simple por HTTP estándar,
# ya que VLC tolera más variantes HLS que el reproductor interno de Smarters.
#
# Usamos streams/pe.m3u y no countries/pe.m3u porque la playlist por pais
# puede venir ya seleccionada/curada. El archivo streams/pe.m3u contiene
# las alternativas originales de cada canal (America, Panamericana, ATV,
# Latina, etc.), permitiendo que este script elija realmente la mejor URL.

# ---------------------------------------------------------------------------
# CANALES NACIONALES DEL PERU
# ---------------------------------------------------------------------------
# No incluimos regionales de otras zonas. Arequipa se obtiene aparte desde
# AREQUIPA_URL, por lo que no hay que mantener sus IDs manualmente.
NATIONAL_TV_IDS = {
    "americatelevision.pe",
    "latina.pe",
    "atv.pe",
    "panamericanatv.pe",
    "tvperu.pe",
    "tvperunoticias.pe",
    "canalipe.pe",
    "canaln.pe",
    "atvplus.pe",
    "globaltv.pe",
    "latele.pe",
    "latinanoticias247.pe",
    "latinaclasicos.pe",
    "latinasclasicos.pe",
}

PERU_SPORTS_IDS = {
    "l1.pe",
    "l1max.pe",
    "movistardeportes.pe",
    "golperu.pe",
    "ovaciontv.pe",
}

# Prioridad manual para que los canales mas comunes aparezcan primero.
# Los IDs no incluidos aqui se ordenan despues alfabeticamente.
COMMON_PRIORITY = [
    "americatelevision.pe",
    "latina.pe",
    "atv.pe",
    "panamericanatv.pe",
    "tvperu.pe",
    "l1.pe",
    "l1max.pe",
    "movistardeportes.pe",
    "canaln.pe",
    "atvplus.pe",
    "globaltv.pe",
    "latele.pe",
    "golperu.pe",
    "ovaciontv.pe",
    "tvperunoticias.pe",
    "canalipe.pe",
    "latinanoticias247.pe",
    "latinaclasicos.pe",
    "latinasclasicos.pe",
]

PRIORITY_RANK = {
    channel_id: position
    for position, channel_id in enumerate(COMMON_PRIORITY)
}

# Prioridad para Deportes Latinoamerica.
# Se evalua primero por tvg-id y luego por nombre visible normalizado.
# No fuerza la inclusion de ningun canal: solo cambia el orden SI el canal
# existe en la playlist Sports descargada en ese momento.
LATAM_SPORTS_PRIORITY_IDS = [
    "tycsports.ar",
    "tycsportslatinamerica.ar",
    "espndeportes.us",
    "clarosports.mx",
    "clarosportschile.cl",
    "winsports.co",
]

LATAM_SPORTS_PRIORITY_TERMS = [
    # Marcas deportivas mas conocidas / utiles para futbol.
    "tycsports",
    "espndeportes",
    "espn",
    "tntsports",
    "foxsports",
    "dsports",
    "directvsports",
    "clarosports",
    "winsports",
    "goltv",
    "tigosports",
    "tntsportsbrasil",
    "sportv",
    "premiere",
    "bandsports",

    # Despues, otras senales deportivas reconocibles.
    "canaldelfutbol",
    "cdf",
    "telefe deportes",
    "deportv",
    "argentinagobdeportes",
]

LATAM_SPORTS_ID_RANK = {
    channel_id: position
    for position, channel_id in enumerate(LATAM_SPORTS_PRIORITY_IDS)
}

LATAM_COUNTRIES = {
    "ar",  # Argentina
    "bo",  # Bolivia
    "br",  # Brasil
    "cl",  # Chile
    "co",  # Colombia
    "cr",  # Costa Rica
    "cu",  # Cuba
    "do",  # Republica Dominicana
    "ec",  # Ecuador
    "gt",  # Guatemala
    "hn",  # Honduras
    "mx",  # Mexico
    "ni",  # Nicaragua
    "pa",  # Panama
    "py",  # Paraguay
    "pr",  # Puerto Rico
    "sv",  # El Salvador
    "uy",  # Uruguay
    "ve",  # Venezuela
}

BLOCKED_MARKERS = (
    "[geo-blocked]",
    "[not 24/7]",
    "[offline]",
)

# Cuando un canal peruano tiene varias URLs, probamos las alternativas antes
# de elegir una. Esto evita seleccionar una senal 1080p que ya no responde
# solo porque tiene mayor resolucion declarada.
PROBE_TIMEOUT = 12
PROBE_WORKERS = 7
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36"
)

# ---------------------------------------------------------------------------
# PREFERENCIAS DE FUENTE
# ---------------------------------------------------------------------------
# El probe se ejecuta desde GitHub Actions y una URL puede funcionar alli pero
# fallar en el ISP/reproductor del usuario (o al reves). Por eso el probe ya no
# decide por si solo: la calidad de la fuente tiene mayor peso.
#
# Estas reglas NO agregan streams nuevos. Solo ordenan las alternativas que
# ya publica iptv-org.
CHANNEL_HOST_PREFERENCES = {
    # Principales nacionales.
    "americatelevision.pe": [
        "live-bd1.tv360.bitel.com.pe",
        "bantel-cdn1.iptvperu.tv",
    ],
    "latina.pe": [
        "redirector.rudo.video",
    ],
    "atv.pe": [
        "d19e55ehz2il4i.cloudfront.net",
        "d2b5h5wyivfnfl.cloudfront.net",
    ],
    "panamericanatv.pe": [
        "bantel-cdn1.iptvperu.tv",
    ],
    "tvperu.pe": [
        # Cablered es HTTPS directo y no depende de http-referrer.
        "cablered.iptvperu.tv",
        # IBLUPS queda como segunda opcion porque requiere referrer.
        "cdnhd.iblups.com",
        "bantel-cdn1.iptvperu.tv",
    ],

    # Nacionales complementarios.
    "atvplus.pe": [
        "d26l0c7cli5gzs.cloudfront.net",
        "bantel-cdn1.iptvperu.tv",
    ],
    "globaltv.pe": [
        "cablered.iptvperu.tv",
        "live-evg7.tv360.bitel.com.pe",
        "bantel-cdn1.iptvperu.tv",
    ],
    "latele.pe": [
        "cablered.iptvperu.tv",
    ],
    "canalipe.pe": [
        "bantel-cdn1.iptvperu.tv",
    ],
    "tvperunoticias.pe": [
        "bantel-cdn1.iptvperu.tv",
    ],

    # Señales Latina.
    "latinaclasicos.pe": [
        "redirector.rudo.video",
    ],
    "latinasclasicos.pe": [
        "redirector.rudo.video",
    ],
    "latinanoticias247.pe": [
        "dai.google.com",
        "redirector.rudo.video",
    ],

    # Arequipa.
    "atvsur.pe": [
        "dnhmqt6n0lkaq.cloudfront.net",
        "bantel-cdn1.iptvperu.tv",
    ],
}

PREFERRED_HOST_SUFFIXES = (
    "tv360.bitel.com.pe",
    "iptvperu.tv",
    "cloudfront.net",
    "rudo.video",
    "iblups.com",
    "google.com",
)

# No se bloquean: quedan como fallback cuando no existe una fuente mejor.
LOW_PRIORITY_IPS = {
    "45.171.108.253",
    "190.93.224.42",
    "177.234.249.178",
    "187.102.210.46",
}


def extinf_comma_index(line: str) -> int:
    """Encuentra la coma fuera de comillas (User-Agent puede contener comas)."""
    quoted = False
    for idx, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ',' and not quoted:
            return idx
    return -1


@dataclass
class Entry:
    extinf: str
    extra_lines: list[str]
    url: str
    origins: set[str] = field(default_factory=set)

    @property
    def tvg_id(self) -> str:
        match = re.search(r'tvg-id="([^"]*)"', self.extinf, re.I)
        return match.group(1).strip() if match else ""

    @property
    def base_tvg_id(self) -> str:
        return self.tvg_id.split("@", 1)[0].lower()

    @property
    def display_name(self) -> str:
        comma = extinf_comma_index(self.extinf)
        return self.extinf[comma + 1:].strip() if comma >= 0 else ""

    @property
    def country(self) -> str:
        base = self.tvg_id.split("@", 1)[0]
        match = re.search(r"\.([a-z]{2})$", base, re.I)
        return match.group(1).lower() if match else ""


def download_text(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 IPTV-Personalizer/3.0",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        return response.read().decode("utf-8-sig", errors="replace")


def parse_m3u(text: str, origin: str) -> list[Entry]:
    lines = [line.strip() for line in text.splitlines()]
    entries: list[Entry] = []
    i = 0

    while i < len(lines):
        if not lines[i].startswith("#EXTINF:"):
            i += 1
            continue

        extinf = lines[i]
        i += 1
        extra: list[str] = []

        while (
            i < len(lines)
            and lines[i].startswith("#")
            and not lines[i].startswith("#EXTINF:")
        ):
            extra.append(lines[i])
            i += 1

        if i < len(lines) and lines[i] and not lines[i].startswith("#"):
            entries.append(
                Entry(
                    extinf=extinf,
                    extra_lines=extra,
                    url=lines[i],
                    origins={origin},
                )
            )
            i += 1

    return entries


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.lower()

    value = re.sub(r"\[[^\]]+\]", " ", value)
    value = re.sub(
        r"\((?:2160p|1440p|1080p|1080i|720p|576p|576i|540p|480p|480i|360p|240p|"
        r"4k|uhd|fhd|hd|sd)\)",
        " ",
        value,
        flags=re.I,
    )
    value = re.sub(r"\b(?:4k|uhd|fhd|hd|sd)\b", " ", value)
    value = re.sub(r"[^a-z0-9]+", "", value)
    return value


def canonical_key(entry: Entry) -> str:
    if entry.base_tvg_id:
        return "id:" + entry.base_tvg_id

    name = normalize_text(entry.display_name)
    if name:
        return "name:" + entry.country + ":" + name

    return "url:" + entry.url.strip().lower()


def is_blocked_or_unstable(entry: Entry) -> bool:
    text = (entry.extinf + " " + " ".join(entry.extra_lines)).lower()
    return any(marker in text for marker in BLOCKED_MARKERS)


def resolution_score(text: str) -> int:
    text = text.lower()

    scores = {
        "2160p": 600,
        "4k": 600,
        "uhd": 590,
        "1440p": 520,
        "1080p": 500,
        "1080i": 460,
        "fhd": 450,
        "720p": 400,
        "hd": 380,
        "576p": 320,
        "576i": 300,
        "540p": 280,
        "480p": 250,
        "480i": 230,
        "sd": 200,
        "360p": 150,
        "240p": 100,
    }

    best = 0
    for token, score in scores.items():
        if token in text:
            best = max(best, score)
    return best


def is_ip_host(url: str) -> bool:
    try:
        host = urllib.parse.urlsplit(url).hostname
        if not host:
            return False
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def url_preference_score(entry: Entry) -> int:
    """Puntua la probabilidad de que una URL sea una buena opcion para IPTV."""
    parsed = urllib.parse.urlsplit(entry.url)
    host = (parsed.hostname or "").lower()
    score = 0

    preferred_hosts = CHANNEL_HOST_PREFERENCES.get(entry.base_tvg_id, [])
    for index, preferred in enumerate(preferred_hosts):
        if host == preferred or host.endswith("." + preferred):
            score += 1200 - (index * 80)
            break

    # HTTPS > HTTP.
    if parsed.scheme.lower() == "https":
        score += 350

    # Dominio > IP directa.
    if host and not is_ip_host(entry.url):
        score += 180

    if any(
        host == suffix or host.endswith("." + suffix)
        for suffix in PREFERRED_HOST_SUFFIXES
    ):
        score += 120

    # Mirrors por IP quedan como ultimo recurso.
    if host in LOW_PRIORITY_IPS:
        score -= 180

    return score


def quality_score(entry: Entry) -> int:
    """
    Ranking base de una alternativa.

    La estructura de la URL pesa mas que una pequena diferencia de resolucion.
    """
    text = " ".join([entry.extinf, *entry.extra_lines, entry.url]).lower()
    score = resolution_score(text) // 2

    if re.search(r"@hd(?:$|\")", entry.tvg_id, re.I):
        score += 20

    score += url_preference_score(entry)
    return score


def stream_request_headers(entry: Entry) -> dict[str, str]:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/vnd.apple.mpegurl, application/x-mpegURL, */*",
        "Connection": "close",
    }

    for line in entry.extra_lines:
        lower = line.lower()
        if lower.startswith("#extvlcopt:http-user-agent="):
            headers["User-Agent"] = line.split("=", 1)[1].strip()
        elif lower.startswith("#extvlcopt:http-referrer="):
            headers["Referer"] = line.split("=", 1)[1].strip()
        elif lower.startswith("#extvlcopt:http-referer="):
            headers["Referer"] = line.split("=", 1)[1].strip()

    return headers


def _fetch_piece(url: str, headers: dict[str, str], limit: int, timeout: int):
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("Solo se admite HTTP o HTTPS")
    request = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        code = getattr(response, "status", 200) or 200
        return code, response.geturl(), response.read(limit)


def decode_sample(chunk: bytes, audio: bytes = b"") -> str:
    """Decodifica muestras locales, incluidas las de HLS con audio por separado."""
    if len(chunk) < 564 or not shutil.which("ffmpeg"):
        return "sin_medicion"
    try:
        with tempfile.TemporaryDirectory() as folder:
            args = ["ffmpeg", "-hide_banner", "-nostats", "-nostdin"]
            for i, data in enumerate([chunk, audio] if audio else [chunk]):
                path = os.path.join(folder, str(i))
                with open(path, "wb") as stream:
                    stream.write(data)
                args += ["-protocol_whitelist", "file", "-format_whitelist", "mpegts,mov,aac,mp3",
                         "-threads", "1", "-i", path]
            result = subprocess.run(args + [
                "-map", "0:v:0", "-map", "1:a:0?" if audio else "0:a:0?",
                "-threads", "1", "-t", "4", "-af", "volumedetect", "-f", "null", "-"
            ], capture_output=True, timeout=12)
        log = result.stderr.decode(errors="replace")
        frames = re.search(r"frame=\s*(\d+)", log)
        if result.returncode or not frames or int(frames[1]) < 5:
            return "sin_video_decodificable"
        codec = re.search(r"Audio: (\w+)", log)
        peak = re.search(r"max_volume: ([-.\d]+) dB", log)
        samples = re.findall(r"n_samples: (\d+)", log)
        if not codec:
            return "sin_pista_en_muestra"
        if not peak or not samples or int(samples[-1]) < 8000:
            return "sin_medicion"
        state = "con_sonido" if float(peak[1]) > -65 else "muestra_silenciosa"
        return state + "_" + codec[1]
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return "sin_medicion"


def manifest(url, headers):
    _, base, body = _fetch_piece(url, headers, 131072, PROBE_TIMEOUT)
    text = body.decode("utf-8-sig", errors="replace").strip()
    if not text.startswith("#EXTM3U"):
        raise ValueError("No es HLS")
    return base, [line.strip() for line in text.splitlines() if line.strip()]


def hls_attribute(line, name):
    match = re.search(r'(?:^|[:,])' + name + r'="([^"]+)"', line)
    return match[1] if match else ""


def segment_data(base, lines, offset, headers):
    items = [x for x in lines if not x.startswith("#")]
    if len(items) < offset or not any(x.startswith("#EXTINF:") for x in lines):
        return b""
    init = next((hls_attribute(x, "URI") for x in lines if x.startswith("#EXT-X-MAP:")), "")
    def read(path, limit):
        return _fetch_piece(urllib.parse.urljoin(base, path), headers, limit, PROBE_TIMEOUT)[2]
    head = read(init, 400000) if init else b""
    body = read(items[-offset], 4000000)
    if body.lstrip().lower().startswith((b"<", b"{", b"#extm3u")):
        return b""
    return head + body


def probe_stream(entry: Entry) -> tuple[bool, str]:
    headers = stream_request_headers(entry)
    url = entry.url
    separate = None
    for _ in range(3):
        base, lines = manifest(url, headers)
        variants = [(line, lines[i+1]) for i,line in enumerate(lines[:-1])
                    if line.startswith("#EXT-X-STREAM-INF:") and not lines[i+1].startswith("#")]
        if not variants:
            break
        # Una variante moderada evita medir solo la representación de mayor peso.
        def distance(variant):
            m = re.search(r"RESOLUTION=\d+x(\d+)", variant[0])
            return abs(int(m[1])-720) if m else 1000
        info, path = min(variants, key=distance)
        url = urllib.parse.urljoin(base, path)
        group = hls_attribute(info, "AUDIO")
        tracks = [x for x in lines if x.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in x
                  and group and hls_attribute(x,"GROUP-ID") == group and hls_attribute(x,"URI")]
        if tracks:
            track = max(tracks, key=lambda x: "DEFAULT=YES" in x)
            separate = manifest(urllib.parse.urljoin(base, hls_attribute(track,"URI")), headers)
    else:
        return False, "sin_segmento"

    result = "sin_segmento"
    for offset in (1, 2):
        try:
            data = segment_data(base, lines, offset, headers)
            audio = segment_data(*separate, offset, headers) if separate else b""
        except (OSError, http.client.HTTPException):
            continue
        if not data or (separate and not audio):
            continue
        result = decode_sample(data, audio)
        if result.startswith("con_sonido_"):
            return True, result
    return False, result


def timed_probe(entry):
    start = time.monotonic()
    try:
        ok, audio = probe_stream(entry)
    except (ValueError, OSError, EOFError, http.client.HTTPException) as exc:
        ok, audio = False, "error_" + type(exc).__name__
    return ok, audio, round(time.monotonic()-start, 2)


def apparently_wrong_channel(entry: Entry) -> bool:
    path = urllib.parse.urlsplit(entry.url).path.lower()
    return ((entry.base_tvg_id == "atvplus.pe" and path.startswith("/atv/"))
            or (entry.base_tvg_id == "tvperu.pe" and path.startswith("/viva-tv/")))


def sports_alternatives(sports: list[Entry]) -> list[Entry]:
    # Respetar los IDs elegidos, sus logos y las exclusiones de la lista original.
    by_id = {e.tvg_id.lower(): e for e in sports if e.tvg_id}
    seen = {(e.tvg_id.lower(), e.url) for e in sports}
    extras = []
    for country in EXTRA_COUNTRIES:
        try:
            text = download_text(PERU_URL.rsplit("/", 1)[0] + "/" + country + ".m3u")
        except (OSError, http.client.HTTPException) as exc:
            print("No se pudieron revisar alternativas de", country, exc)
            continue
        for entry in parse_m3u(text, "sports"):
            key = entry.tvg_id.lower()
            if key not in by_id or (key, entry.url) in seen or is_blocked_or_unstable(entry):
                continue
            if not entry.url.startswith(("http://", "https://")):
                continue
            seen.add((key, entry.url))
            entry.extinf = by_id[key].extinf
            extras.append(entry)
    return extras


def clean_visible_name(name: str) -> str:
    name = re.sub(
        r"\s*\((?:2160p|1440p|1080p|1080i|720p|576p|576i|540p|480p|480i|360p|240p|"
        r"4k|uhd|fhd|hd|sd)\)",
        "",
        name,
        flags=re.I,
    )
    name = re.sub(
        r"\s+\[(?:Geo-blocked|Not 24/7|Offline)\]",
        "",
        name,
        flags=re.I,
    )
    return re.sub(r"\s{2,}", " ", name).strip()


def replace_group_title(extinf: str, group: str) -> str:
    if re.search(r'group-title="[^"]*"', extinf, re.I):
        return re.sub(
            r'group-title="[^"]*"',
            f'group-title="{group}"',
            extinf,
            count=1,
            flags=re.I,
        )

    comma = extinf_comma_index(extinf)
    if comma == -1:
        return extinf + f' group-title="{group}"'

    return extinf[:comma] + f' group-title="{group}"' + extinf[comma:]


def clean_extinf(extinf: str, group: str) -> str:
    extinf = replace_group_title(extinf, group)

    comma = extinf_comma_index(extinf)
    if comma >= 0:
        return extinf[:comma] + "," + clean_visible_name(extinf[comma + 1:])

    return extinf


def smarters_extra_lines(entry: Entry) -> list[str]:
    """
    Mantiene solo directivas extra que no suelen romper parsers simples.
    Para overrides de compatibilidad no se usa esta función: allí se emite
    únicamente EXTINF + URL.
    """
    if not SMARTERS_COMPATIBILITY_MODE:
        return entry.extra_lines

    # IPTV Smarters puede ignorar estas directivas específicas de VLC/Kodi.
    # No las eliminamos de canales ya seleccionados que dependan de ellas
    # salvo que haya un override explícito, para no romper canales que ya funcionan.
    return entry.extra_lines


def sports_region(entry: Entry) -> str | None:
    if entry.base_tvg_id in PERU_SPORTS_IDS or entry.country == "pe":
        return "Deportes Peru"

    if entry.country == "es":
        return "Deportes Espana"

    if entry.country in LATAM_COUNTRIES:
        return "Deportes Latinoamerica"

    return None


def choose_best(entries: list[Entry]) -> list[Entry]:
    grouped: dict[str, list[Entry]] = {}
    for entry in entries:
        grouped.setdefault(canonical_key(entry), []).append(entry)

    # La señal anterior solo desempata si vuelve a entregar video y audio.
    previous: dict[str, str] = {}
    if os.path.isfile(OUTPUT):
        try:
            with open(OUTPUT, "r", encoding="utf-8-sig") as file:
                for e in parse_m3u(file.read(), "anterior"):
                    previous[canonical_key(e)] = e.url
        except Exception as exc:
            print("Aviso: no se pudo leer playlist anterior:", exc)

    candidates_to_probe = {e.url: e for e in entries if not apparently_wrong_channel(e)}
    print(f"Verificando audio y video de {len(candidates_to_probe)} fuentes...")
    workers = min(PROBE_WORKERS, max(2, (os.cpu_count() or 2) + 2))
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        def run(urls):
            futures = {pool.submit(timed_probe, candidates_to_probe[url]): url for url in urls}
            for future in concurrent.futures.as_completed(futures):
                results[futures[future]] = future.result()
        run(candidates_to_probe)
        # Segundo intento si ninguna fuente del canal pasó la primera ronda.
        retry = {e.url for rows in grouped.values()
                 if not any(results.get(r.url, (False,))[0] for r in rows)
                 for e in rows if e.url in candidates_to_probe}
        run(retry)
    selection_rows: list[dict[str, str]] = []
    selected: list[Entry] = []
    for key, candidates in grouped.items():
        origins = set().union(*(entry.origins for entry in candidates))
        verified = [e for e in candidates if not apparently_wrong_channel(e)
                    and results[e.url][0] and results[e.url][1].startswith("con_sonido_")]

        def score(e: Entry) -> tuple:
            _, audio, seconds = results[e.url]
            # Evitar cambios diarios por diferencias pequeñas en la red del servidor.
            return (seconds < 10, audio == "con_sonido_aac",
                    e.url not in REPORTED_SILENT_STREAMS.get(e.base_tvg_id, set()),
                    seconds < 5, e.url == previous.get(key),
                    e.url == RECENTLY_VERIFIED.get(e.base_tvg_id), quality_score(e), -seconds)

        chosen = max(verified, key=score, default=None)
        if chosen:
            chosen.origins = origins
            chosen.extra_lines = [line for line in chosen.extra_lines
                                  if not line.startswith(("#ALETV-ALT-URL:", "#ALETV-AUDIO:"))]
            chosen.extra_lines.append("#ALETV-AUDIO:" + results[chosen.url][1][len("con_sonido_"):])
            selected.append(chosen)
        for entry in candidates:
            ok, audio, seconds = results.get(entry.url, (False, "identidad_dudosa", 0))
            status = "video_audio_ok" if ok else "sin_validar"
            reason = "mejor_senal_con_audio" if chosen else "omitido_hasta_proxima_revision"
            selection_rows.append({
                "canal": clean_visible_name(entry.display_name),
                "grupo": group_of(entry),
                "url": entry.url,
                "resultado_github": status,
                "audio_github": audio,
                "segundos": seconds,
                "seleccionada": "SI" if entry is chosen else "NO",
                "criterio": reason if not chosen or entry is chosen else "descartada",
            })

    with open(SELECTION_REPORT, "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=["canal", "grupo", "url", "resultado_github", "audio_github", "segundos", "seleccionada", "criterio"])
        writer.writeheader()
        writer.writerows(selection_rows)
    return selected


def group_of(entry: Entry) -> str:
    # Los deportes peruanos tienen prioridad sobre la procedencia geografica.
    if entry.base_tvg_id in PERU_SPORTS_IDS:
        return "Deportes Peru"

    # Si viene de la playlist especifica de Arequipa, se mantiene como local.
    if "arequipa" in entry.origins:
        return "TV Arequipa"

    if entry.base_tvg_id in NATIONAL_TV_IDS:
        return "TV Peru"

    region = sports_region(entry)
    if region:
        return region

    return "TV Peru"


def peru_priority_key(entry: Entry) -> tuple[int, str]:
    rank = PRIORITY_RANK.get(entry.base_tvg_id, 10_000)
    return rank, normalize_text(clean_visible_name(entry.display_name))


def alphabetical_key(entry: Entry) -> str:
    return normalize_text(clean_visible_name(entry.display_name))


def latam_sports_priority_key(entry: Entry) -> tuple[int, int, str]:
    """
    Ordena Deportes Latinoamerica de forma mas util:

    1. IDs conocidos y confirmados.
    2. Marcas deportivas conocidas detectadas por nombre.
    3. Resto de canales en orden alfabetico.

    Si una marca no esta presente en iptv-org, simplemente no afecta nada.
    """
    name = normalize_text(clean_visible_name(entry.display_name))
    channel_id = entry.base_tvg_id

    if channel_id in LATAM_SPORTS_ID_RANK:
        return (0, LATAM_SPORTS_ID_RANK[channel_id], name)

    for position, term in enumerate(LATAM_SPORTS_PRIORITY_TERMS):
        normalized_term = normalize_text(term)
        if normalized_term and normalized_term in name:
            return (1, position, name)

    return (2, 10_000, name)


def main() -> None:
    print("Descargando canales del Peru...")
    peru_all = parse_m3u(download_text(PERU_URL), "peru")

    print("Descargando canales de Arequipa...")
    arequipa_all = parse_m3u(download_text(AREQUIPA_URL), "arequipa")

    print("Descargando categoria Deportes...")
    sports_all = parse_m3u(download_text(SPORTS_URL), "sports")

    peru_clean = [e for e in peru_all if not is_blocked_or_unstable(e)]
    arequipa_clean = [
        e for e in arequipa_all
        if not is_blocked_or_unstable(e)
    ]
    sports_clean = [e for e in sports_all if not is_blocked_or_unstable(e)]

    # Solo TV nacional de la lista Peru.
    national_tv = [
        e for e in peru_clean
        if e.base_tvg_id in NATIONAL_TV_IDS
    ]

    # Deportes peruanos tomados tambien desde PE por si no aparecen
    # temporalmente dentro de la categoria Sports.
    peru_sports_from_pe = [
        e for e in peru_clean
        if e.base_tvg_id in PERU_SPORTS_IDS
    ]

    sports_selected = [
        e for e in sports_clean
        if sports_region(e) is not None
    ]

    # Arequipa entra desde su propia playlist. Asi quedan fuera los canales
    # regionales de Junin, Lima, Moquegua, San Martin, etc.
    sports_selected.extend(sports_alternatives(sports_selected))
    combined = choose_best(
        national_tv
        + peru_sports_from_pe
        + arequipa_clean
        + sports_selected
    )

    groups: dict[str, list[Entry]] = {
        "TV Peru": [],
        "Deportes Peru": [],
        "TV Arequipa": [],
        "Deportes Latinoamerica": [],
        "Deportes Espana": [],
    }

    for entry in combined:
        group = group_of(entry)
        if group in groups:
            groups[group].append(entry)

    # Nacionales y deportes peruanos: prioridad manual por popularidad.
    groups["TV Peru"].sort(key=peru_priority_key)
    groups["Deportes Peru"].sort(key=peru_priority_key)

    # Arequipa y deportes extranjeros: alfabetico.
    groups["TV Arequipa"].sort(key=alphabetical_key)

    # En Latinoamerica primero aparecen TyC Sports, ESPN, TNT Sports,
    # FOX Sports, DSports, Claro Sports, Win Sports, GolTV, Tigo Sports,
    # SporTV, Premiere, BandSports, etc. si estan disponibles.
    groups["Deportes Latinoamerica"].sort(key=latam_sports_priority_key)

    groups["Deportes Espana"].sort(key=alphabetical_key)

    # Para que al abrir la lista primero aparezcan los canales peruanos
    # mas habituales, mezclamos TV Peru + Deportes Peru por COMMON_PRIORITY.
    peru_featured = groups["TV Peru"] + groups["Deportes Peru"]
    peru_featured.sort(key=peru_priority_key)

    output_lines = ["#EXTM3U"]
    emitted: set[str] = set()

    def emit(entry: Entry) -> None:
        key = canonical_key(entry)
        if key in emitted:
            return

        emitted.add(key)
        group = group_of(entry)
        output_lines.append(clean_extinf(entry.extinf, group))
        # Emitir exactamente la fuente elegida, sin reemplazarla por una URL
        # fija al final. Las directivas HTTP del stream se conservan.
        output_lines.extend(smarters_extra_lines(entry))
        output_lines.append(entry.url)

    # 1) America, Latina, ATV, Panamericana, TV Peru, L1, L1 Max, etc.
    for entry in peru_featured:
        emit(entry)

    # 2) Solo regionales de Arequipa.
    for entry in groups["TV Arequipa"]:
        emit(entry)

    # 3) Deportes del resto de Latinoamerica.
    for entry in groups["Deportes Latinoamerica"]:
        emit(entry)

    # 4) Deportes de Espana.
    for entry in groups["Deportes Espana"]:
        emit(entry)

    if len(emitted) < 10 or not groups["TV Peru"]:
        raise RuntimeError("Faltan los canales nacionales. Se conserva la lista anterior.")
    with open(OUTPUT, "w", encoding="utf-8", newline="\n") as file:
        file.write("\n".join(output_lines) + "\n")

    print()
    print("Lista generada correctamente.")
    print(f"Archivo: {OUTPUT}")
    print()
    print(f"TV Peru:                  {len(groups['TV Peru'])}")
    print(f"Deportes Peru:            {len(groups['Deportes Peru'])}")
    print(f"TV Arequipa:              {len(groups['TV Arequipa'])}")
    print(f"Deportes Latinoamerica:   {len(groups['Deportes Latinoamerica'])}")
    print(f"Deportes Espana:          {len(groups['Deportes Espana'])}")
    print(f"TOTAL UNICO:              {len(emitted)}")
    print()
    print("Se excluyeron canales regionales fuera de Arequipa.")
    print("Tambien se excluyeron Geo-blocked, Not 24/7 y Offline.")


if __name__ == "__main__":
    main()

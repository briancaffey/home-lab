"""piper-tts server: Piper (OHF-Voice/piper1-gpl) VITS voices on CPU, Norwegian first.

Three API shapes on one port (same contract as services/nano-edge-tts):
  - Riva-shaped   POST /v1/audio/synthesize (multipart), GET /v1/audio/list_voices
                  -- what inference.club's backend speaks to a `tts` service.
  - OpenAI-shaped POST /v1/audio/speech (JSON), GET /v1/models
  - health        GET /health, GET /v1/health/ready

Voices are the .onnx files baked into VOICES_DIR. A multi-speaker Piper voice
is listed once per speaker as "<voice>:<speaker>", e.g. "no_NO-nvcc-medium:KNN".
An unknown voice name falls back to DEFAULT_VOICE, so a client still configured
for another TTS model (the club's default voice is a Magpie one) gets Norwegian
speech instead of an error.

Optional extras: speed (0.5 .. 2.0), noise_scale, noise_w_scale.
"""
import asyncio
import io
import json
import logging
import os
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from piper import PiperVoice, SynthesisConfig

log = logging.getLogger("piper-tts")
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))

MODEL_ID = os.environ.get("MODEL_ID", "piper-tts")
VOICES_DIR = Path(os.environ.get("VOICES_DIR", "/voices"))
DEFAULT_VOICE = os.environ.get("DEFAULT_VOICE", "no_NO-talesyntese-medium")
MAX_CHARS = int(os.environ.get("MAX_INPUT_CHARS", "20000"))
SENTENCE_SILENCE = float(os.environ.get("SENTENCE_SILENCE", "0.25"))  # seconds between sentences


class Engine:
    def __init__(self):
        t0 = time.monotonic()
        self.lock = threading.Lock()  # one synthesis at a time; onnxruntime uses all cores
        self.models: dict[str, PiperVoice] = {}
        self.voices: dict[str, tuple[str, int | None]] = {}  # listed name -> (model, speaker id)
        self.langs: dict[str, str] = {}  # listed name -> language tag ("nb-NO")
        self.default_speaker: dict[str, int] = {}
        for onnx in sorted(VOICES_DIR.glob("*.onnx")):
            name = onnx.name[: -len(".onnx")]
            cfg = json.loads(Path(f"{onnx}.json").read_text())
            self.models[name] = PiperVoice.load(onnx)
            # Piper says no_NO; the Riva-style tag for what these voices speak is nb-NO.
            code = cfg.get("language", {}).get("code", name.split("-")[0])
            tag = "nb-NO" if code == "no_NO" else code.replace("_", "-")
            speakers = cfg.get("speaker_id_map") or {}
            self.default_speaker[name] = cfg.get("default_speaker_id") or 0
            if len(speakers) > 1:
                for spk, sid in sorted(speakers.items(), key=lambda kv: kv[1]):
                    self.voices[f"{name}:{spk}"] = (name, sid)
                    self.langs[f"{name}:{spk}"] = tag
            else:
                self.voices[name] = (name, None)
                self.langs[name] = tag
        if not self.voices:
            raise RuntimeError(f"no voices in {VOICES_DIR}")
        self.render("Klar.", DEFAULT_VOICE)  # warm-up
        log.info("loaded %d models / %d voices in %.1fs", len(self.models), len(self.voices), time.monotonic() - t0)

    def resolve(self, spec):
        """'no_NO-nvcc-medium:KNN' | 'no_NO-nvcc-medium' | anything else -> listed voice name."""
        spec = (spec or "").strip()
        if spec in self.voices:
            return spec
        if spec in self.models:  # bare multi-speaker voice -> the config's default speaker
            return next(v for v, (m, sid) in self.voices.items() if m == spec and sid == self.default_speaker[spec])
        return DEFAULT_VOICE if DEFAULT_VOICE in self.voices else next(iter(self.voices))

    def render(self, text, voice, speed=1.0, noise_scale=None, noise_w_scale=None):
        """-> (float32 mono audio, sample rate). One chunk per sentence, joined with a short pause."""
        model_name, sid = self.voices[self.resolve(voice)]
        model = self.models[model_name]
        rate = model.config.sample_rate
        base = model.config.length_scale or 1.0
        syn = SynthesisConfig(speaker_id=sid, length_scale=base / speed,
                              noise_scale=noise_scale, noise_w_scale=noise_w_scale)
        gap = np.zeros(int(rate * SENTENCE_SILENCE), np.float32)
        parts = []
        with self.lock:
            for chunk in model.synthesize(text, syn_config=syn):
                if parts:
                    parts.append(gap)
                parts.append(chunk.audio_int16_array.astype(np.float32) / 32768.0)
        return (np.concatenate(parts) if parts else np.zeros(0, np.float32)), rate


app = FastAPI(title="piper-tts")
engine: Engine | None = None


@app.on_event("startup")
def _startup():
    global engine
    engine = Engine()


def _ready():
    if engine is None:
        raise HTTPException(503, "loading")
    return {"status": "ready", "model": MODEL_ID}


app.get("/health")(_ready)
app.get("/v1/health/ready")(_ready)


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>piper-tts</title>
<style>body{font:16px/1.5 system-ui;max-width:42rem;margin:2rem auto;padding:0 1rem;color-scheme:light dark}
textarea,select,input,button{font:inherit;width:100%;box-sizing:border-box;margin:.25rem 0 .75rem;padding:.5rem}
audio{width:100%}small{opacity:.7}</style>
<h1>piper-tts</h1>
<p><small>Piper voices on CPU. <a href=/docs>API docs</a></small></p>
<label>Text<textarea id=t rows=5>Hei! Dette er en norsk stemme som kjører på en gammel bærbar datamaskin.</textarea></label>
<label>Voice<select id=v></select></label>
<label>Speed <span id=sv>1.0</span><input id=s type=range min=0.5 max=2 step=0.1 value=1></label>
<button id=go>Speak</button><audio id=a controls></audio><p><small id=m></small></p>
<script>
const $=i=>document.getElementById(i);
fetch('/v1/audio/voices').then(r=>r.json()).then(j=>{for(const x of j.voices)$('v').add(new Option(x,x))});
$('s').oninput=()=>$('sv').textContent=(+$('s').value).toFixed(1);
$('go').onclick=async()=>{$('m').textContent='rendering';
 const r=await fetch('/v1/audio/speech',{method:'POST',headers:{'content-type':'application/json'},
  body:JSON.stringify({input:$('t').value,voice:$('v').value,speed:+$('s').value})});
 if(!r.ok){$('m').textContent=(await r.json()).error.message;return}
 $('a').src=URL.createObjectURL(await r.blob());$('a').play();
 $('m').textContent=r.headers.get('x-audio-seconds')+' s of audio in '+r.headers.get('x-gen-seconds')+' s (RTF '+r.headers.get('x-rtf')+'), voice '+r.headers.get('x-voice')};
</script>"""


@app.get("/", include_in_schema=False)
def index():
    return Response(PAGE, media_type="text/html")


@app.get("/v1/models")
def models():
    _ready()
    return {"object": "list", "data": [{"id": MODEL_ID, "object": "model", "owned_by": "OHF-Voice"}]}


@app.get("/v1/audio/list_voices")
def list_voices():
    """Riva shape: {"<language tag>": {"voices": [...]}}."""
    _ready()
    out = {}
    for v in engine.voices:
        out.setdefault(engine.langs[v], {"voices": []})["voices"].append(v)
    return out


@app.get("/v1/audio/voices")
def voices():
    _ready()
    return {"voices": list(engine.voices)}


FORMATS = {
    # name -> (soundfile format, subtype, content type)
    "wav": ("WAV", "PCM_16", "audio/wav"),
    "linear_pcm": ("WAV", "PCM_16", "audio/wav"),
    "flac": ("FLAC", "PCM_16", "audio/flac"),
    "mp3": ("MP3", None, "audio/mpeg"),
    "opus": ("OGG", "OPUS", "audio/ogg"),
    "ogg_opus": ("OGG", "OPUS", "audio/ogg"),
    "pcm": (None, None, "audio/pcm"),
}


def _encode(audio, native, fmt, rate):
    """The voices are 22.05 kHz native; other rates (the club asks for 44.1 kHz) go through soxr."""
    if rate != native and len(audio):
        audio = soxr.resample(audio, native, rate, quality="HQ").astype(np.float32)
    sf_fmt, subtype, ctype = FORMATS[fmt]
    if sf_fmt is None:
        return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes(), ctype
    buf = io.BytesIO()
    sf.write(buf, audio, rate, format=sf_fmt, subtype=subtype)
    return buf.getvalue(), ctype


def _float(v, name):
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{name} must be a number")


async def _speak(text, voice, fmt, rate, speed, noise_scale, noise_w_scale):
    _ready()
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(400, "text is required")
    if len(text) > MAX_CHARS:
        raise HTTPException(413, f"text longer than {MAX_CHARS} characters")
    fmt = (fmt or "wav").lower()
    if fmt not in FORMATS:
        raise HTTPException(400, f"format must be one of {sorted(FORMATS)}")
    speed = min(2.0, max(0.5, _float(speed, "speed") or 1.0))
    canonical = engine.resolve(voice)
    t0 = time.monotonic()
    audio, native = await asyncio.to_thread(
        engine.render, text, canonical, speed,
        _float(noise_scale, "noise_scale"), _float(noise_w_scale, "noise_w_scale"))
    gen_s = time.monotonic() - t0
    rate = int(_float(rate, "sample rate") or native)
    if not 8000 <= rate <= 48000:
        raise HTTPException(400, "sample rate must be 8000..48000")
    secs = len(audio) / native
    body, ctype = await asyncio.to_thread(_encode, audio, native, fmt, rate)
    log.info("chars=%d voice=%s audio=%.2fs gen=%.3fs rtf=%.4f", len(text), canonical, secs, gen_s, gen_s / max(secs, 1e-6))
    return Response(body, media_type=ctype, headers={
        "X-Voice": canonical, "X-Sample-Rate": str(rate),
        "X-Audio-Seconds": f"{secs:.3f}", "X-Gen-Seconds": f"{gen_s:.3f}",
        "X-RTF": f"{gen_s / max(secs, 1e-6):.4f}",
    })


@app.post("/v1/audio/synthesize")
async def synthesize(request: Request):
    """Riva-shaped: multipart (or urlencoded) text, language, voice, sample_rate_hz, encoding."""
    f = await request.form()
    enc = (f.get("encoding") or "LINEAR_PCM").lower()
    return await _speak(f.get("text"), f.get("voice"), {"linear_pcm": "wav", "oggopus": "opus"}.get(enc, enc),
                        f.get("sample_rate_hz"), f.get("speed"), f.get("noise_scale"), f.get("noise_w_scale"))


@app.post("/v1/audio/speech")
async def speech(request: Request):
    """OpenAI-shaped: {model, input, voice, response_format, speed}."""
    try:
        b = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "JSON body required")
    return await _speak(b.get("input"), b.get("voice"), b.get("response_format"), b.get("sample_rate_hz"),
                        b.get("speed"), b.get("noise_scale"), b.get("noise_w_scale"))


@app.exception_handler(HTTPException)
async def _err(_, exc):
    return JSONResponse({"error": {"message": exc.detail, "type": "invalid_request"}}, status_code=exc.status_code)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8890")))

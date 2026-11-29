# piper-tts: Piper (github.com/OHF-Voice/piper1-gpl, GPL-3.0-or-later) on CPU,
# with the Norwegian and Japanese voices baked in so the pod runs with no network and no
# volume. Multi-arch (amd64 + arm64); build from this directory:
#   docker buildx build --platform linux/amd64,linux/arm64 \
#     -t harbor.lan/apps/piper-tts:<tag> --push .
FROM python:3.12-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1

# The piper-tts wheel carries espeak-ng (phonemizer) and pulls onnxruntime (CPU).
# The [ja] extra adds pyopenjtalk-plus, the phonemizer the Japanese voice needs.
RUN pip install "piper-tts[ja]==1.8.0" soundfile==0.14.0 soxr==1.1.0 \
      fastapi==0.163.1 "uvicorn[standard]==0.54.0" python-multipart==0.0.33

# Voices come from Hugging Face rhasspy/piper-voices, pinned to one revision.
# Both Norwegian voices are Bokmål, trained on Språkbanken data (CC0):
#   no_NO-talesyntese-medium  one speaker, ~63 MB
#   no_NO-nvcc-medium         ten speakers, ~77 MB
# Japanese: ja_JP-hi_fi_captain-medium, two speakers (female, male), ~77 MB,
# trained on NICT Hi-Fi-CAPTAIN, which is CC BY-NC-SA 4.0: non-commercial only.
# The MODEL_CARD travels with each voice (upstream asks for that when voices
# are redistributed). Add a voice by adding its path to VOICES.
ARG VOICES_REV=7d1912925c997866f80a3948d2122926c87a6058
ARG VOICES="no/no_NO/talesyntese/medium/no_NO-talesyntese-medium no/no_NO/nvcc/medium/no_NO-nvcc-medium ja/ja_JP/hi_fi_captain/medium/ja_JP-hi_fi_captain-medium"
RUN python - <<PY
import os, urllib.request
base = "https://huggingface.co/rhasspy/piper-voices/resolve/${VOICES_REV}/"
os.makedirs("/voices", exist_ok=True)
for path in "${VOICES}".split():
    name = os.path.basename(path)
    for src, dst in ((path + ".onnx", name + ".onnx"), (path + ".onnx.json", name + ".onnx.json"),
                     (os.path.dirname(path) + "/MODEL_CARD", name + ".MODEL_CARD")):
        urllib.request.urlretrieve(base + src, "/voices/" + dst)
        print(dst, os.path.getsize("/voices/" + dst))
PY

WORKDIR /app
COPY server.py /app/

ENV PORT=8890 VOICES_DIR=/voices
USER 65534
EXPOSE 8890
CMD ["python", "server.py"]

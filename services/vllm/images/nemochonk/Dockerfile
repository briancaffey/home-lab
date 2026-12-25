# vLLM for Mistral 5 Nano (NemoChonk) on DGX Spark, driver 580. arm64 only.
#
# Why this exists: upstream vLLM's CUDA 13.2 MoE kernels for this model need
# driver R595+, and DGX OS ships R580. This is Mistral's own vLLM fork plus a
# community GB10 patch that routes the experts to kernels that load on R580.
#   fork:  github.com/mistral/Mistral5-NemoChonk-Preview
#   patch: github.com/tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark @ 340d87d
#          (Apache-2.0, LICENSE.recipe). Read in full on 2026-12-24: it only
#          changes quantization, kernel selection and warmup; no I/O.
# Drop this once a released vLLM runs the model on the installed driver.
FROM vllm/vllm-omni@sha256:1d7eac304a83716f29254befd22426305bc4b34cec471f865507982d070014fe
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
WORKDIR /opt/nemochonk
COPY gb10.patch constraints.txt /opt/nemochonk/
RUN git init -q src && cd src \
 && git remote add origin https://github.com/mistral/Mistral5-NemoChonk-Preview.git \
 && git fetch -q --depth 1 origin 16916ca8d880553d3fa46e40715654c1b6d2f2c3 \
 && git checkout -q FETCH_HEAD && git apply ../gb10.patch
RUN if command -v uv >/dev/null; then uv venv --seed --system-site-packages --python /usr/bin/python3 venv; \
    else python3 -m venv --system-site-packages venv; fi
# The shallow clone has no tags, so setuptools-scm needs a version handed to it.
RUN cd src && export VLLM_USE_PRECOMPILED=1 VLLM_MAIN_CUDA_VERSION=13.2 \
      VLLM_PRECOMPILED_WHEEL_COMMIT=5443de9e975463966b139b7d0432f074b3f0cfc2 \
      SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0+nemochonk PIP_NO_CACHE_DIR=1 \
 && ../venv/bin/pip install "setuptools>=78.1.1,<81.0.0" "setuptools-rust>=1.9.0,<1.14" "setuptools-scm>=8" \
 && ../venv/bin/pip install -e . --no-build-isolation -c ../constraints.txt
# PYTHONPATH: otherwise the base image's own vLLM wins over the editable one.
ENV PYTHONPATH=/opt/nemochonk/src VLLM_PLUGINS="" PATH=/opt/nemochonk/venv/bin:$PATH
RUN python -c "import vllm, torch; print(vllm.__file__, torch.__version__)"
ENTRYPOINT []

FROM python:3.12-slim-bookworm
WORKDIR /worker
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
RUN pip install --no-cache-dir UnityPy==1.25.4
# External runtime dependency only. Do not install the desktop app or serve its web UI.
ARG SOURCE=https://raw.githubusercontent.com/sxc4real/crosscore-dynamic-wallpaper/2b415fe7f36d17992103442e39372a798b7271fe
ADD --checksum=sha256:b80b0c85cc3de3c9c1cee509d37dd9501305609b9a5839e39147a6e564b435c4 ${SOURCE}/core/registry.py core/
ADD --checksum=sha256:35067bb0f2aa9df56ddb4f4238019d9db2efee9d7c0ca622d2ec354ff2509030 ${SOURCE}/core/unityfs.py core/
ADD --checksum=sha256:cf47c51646bb364b558fb14904cbe6fef151d5d612d24794941c4426190db8cf ${SOURCE}/plugins/sources/crosscore_cdn.py plugins/sources/
ADD --checksum=sha256:44bebe88dae9a87fc30a24f50f696c32f05649511a73d75d5cfa568b187adca4 ${SOURCE}/plugins/extractors/crosscore_spine.py plugins/extractors/
ADD --checksum=sha256:4444cfd2f4c668f6d8576073161adf0884a418d530f0d61856cd8251bb518922 ${SOURCE}/resources/metadata/skins.json resources/metadata/
ADD --checksum=sha256:2cfe73c229e274bc1239175e46d7c9802d458b1744cd675d2e3223fcfb765a7b ${SOURCE}/core/voice.py core/
# The Linux mini-host is amd64. Keep the CLI inside the importer only.
ADD --checksum=sha256:2dfdfddda68e0e36e62f20dc050a4e45f4bc3318c7efeadf8a063df646d57c84 https://github.com/vgmstream/vgmstream/releases/download/r2168/vgmstream-linux.zip /tmp/vgmstream.zip
RUN python -m zipfile -e /tmp/vgmstream.zip . && chmod 755 vgmstream-cli && chmod -R a+rX /worker
USER 1000:1000
RUN python -c 'from plugins.sources.crosscore_cdn import CrossCoreSource; from plugins.extractors.crosscore_spine import CrossCoreSpineExtractor'
ADD --checksum=sha256:36bb97a0151e34b51cd92d13e26f490a61fc24a328b03ad620f69d2907ea9af8 --chmod=644 https://assets-crosscore.arthub.skin/crosscore-interaction/catalog/catalog.json resources/metadata/interactions.json
COPY scenes.py worker.py .
CMD ["python", "worker.py"]

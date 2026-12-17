# Third-party notices

Watermark AI's own extension, backend source and synthetic test fixtures are
released under the MIT License (see `LICENSE`). The following third-party
components are used at runtime or during development. They are not relicensed
by our MIT license. Versions are the tested versions in `backend/requirements.txt`
(common), `backend/requirements-cpu.txt`, `backend/requirements-gpu.txt` and
`backend/requirements-dev.txt`; see the upstream projects for full license texts
and source offers.

> This is an engineering notice, not legal advice. Before commercial or public
> distribution, review the obligations that apply to the files you actually
> redistribute (especially FFmpeg, which is a separate GPL build).

## Learned model and inference

| Component | Version / artifact | License | Source / notes |
| --- | --- | --- | --- |
| LaMa (big-lama) | `lama_fp32.onnx`, 208,044,816 bytes, sha256 `1faef530…a4eb68d6` | Apache-2.0 | Original: https://github.com/advimman/lama (Samsung Research). ONNX port: https://huggingface.co/Carve/LaMa-ONNX (model card metadata: `license: apache-2.0`). Downloaded unchanged via https://hf-mirror.com. The weights are data, not linked source; their Apache-2.0 notice should accompany redistribution. |
| Real-ESRGAN x4plus anime 6B (optional 4× upscaler) | `RealESRGAN_x4plus_anime_6B.onnx`, 17,906,556 bytes, sha256 `2648cab4…12cb6b7f7` | BSD-3-Clause, Copyright (c) 2021 Xintao Wang | Upstream project/weights: https://github.com/xinntao/Real-ESRGAN (release v0.2.2.4, `RealESRGAN_x4plus_anime_6B.pth`). ONNX conversion used: https://hf-mirror.com/deepghs/imgutils-models/resolve/main/real_esrgan/RealESRGAN_x4plus_anime_6B.onnx (deepghs/imgutils-models repo metadata: MIT). Used only by the optional `scripts/upscale_image.py`; not used in extension inpainting jobs. See `backend/models/real-esrgan-manifest.json`. |
| ONNX Runtime (CPU wheel) | `onnxruntime` 1.32.0 | MIT | https://github.com/microsoft/onnxruntime |
| ONNX Runtime GPU | `onnxruntime-gpu` 1.32.0 | MIT | https://github.com/microsoft/onnxruntime ; optional Windows CUDA runtime path |
| RapidOCR | `rapidocr-onnxruntime` 1.4.4 | Apache-2.0 (package); PP-OCR models from PaddleOCR are Apache-2.0 | https://github.com/RapidAI/RapidOCR ; https://github.com/PaddlePaddle/PaddleOCR . Models are bundled in the Python wheel and run locally. Auto-detector is used as a candidate generator only. |

## Image / video processing

| Component | Version | License | Source |
| --- | --- | --- | --- |
| OpenCV (`opencv-python`) | 5.1.0.95 | Apache-2.0 | https://github.com/opencv/opencv-python (wheels bundle third-party codecs/libraries under their own licenses) |
| Pillow | 13.0.0 | MIT-CMU (HPND-style) | https://python-pillow.org/ |
| NumPy | 2.5.5 | BSD-3-Clause (with additional 0BSD/MIT/Zlib/CC0 components) | https://numpy.org/ |
| FFmpeg (Gyan.dev essentials build invoked through `imageio-ffmpeg`) | 9.0.2 essentials build (`ffmpeg-win-x86_64-v9.0.2.exe`) | **GPLv3** for this build (`--enable-gpl --enable-version3 --enable-libx264` etc.) | https://ffmpeg.org/ ; build: https://www.gyan.dev/ffmpeg/builds/ ; wrapper: `imageio-ffmpeg` 0.8.2 (BSD-2-Clause), https://github.com/imageio/imageio-ffmpeg |
| Python standard library / CPython | 3.12 | PSF-2.0 | python.org |

FFmpeg is installed as part of the `imageio-ffmpeg` wheel and is invoked as a
**separate executable** via `subprocess` for decoding/encoding/delogo. It is not
linked into our Python code. If you redistribute an installer or archive that
contains this binary, comply with the GPLv3 (including source availability) or
have installation fetch it from the package source; `WATERMARK_FFMPEG` can point
to a different build. The extension package itself contains no FFmpeg binary.

## Web backend Python packages

| Package | Version | License |
| --- | --- | --- |
| FastAPI | 0.168.1 | MIT |
| Starlette | 1.10.0 | BSD-3-Clause |
| Uvicorn | 0.57.0 | BSD-3-Clause |
| Pydantic / pydantic-core | 2.14.4 / 2.50.5 | MIT |
| python-multipart | 0.0.34 | Apache-2.0 |
| Requests | 2.34.2 | Apache-2.0 |
| AnyIO, h11, httpcore, httpx, idna, certifi, urllib3, charset-normalizer, click, colorama, packaging, typing_extensions, annotated-types, typing-inspection, Pygments, opentelemetry-api, protobuf, flatbuffers | see `pip freeze` in the venv | under their respective licenses as declared in installed package metadata |
| Shapely | 2.2.0 | BSD-3-Clause |
| PyClipper | 1.4.0 | MIT |
| PyYAML | 6.0.5 | MIT |
| tqdm | 4.70.2 | MPL-2.0 AND MIT |
| six | 1.17.0 | MIT |

All are installed from PyPI-compatible mirrors; see `backend/requirements*.txt`
for the direct dependency pins and the package metadata for full license texts.

## Optional NVIDIA GPU runtime (Windows, installed by `setup-gpu.ps1`)

The following are separate NVIDIA distributions pulled from PyPI-compatible mirrors.
They are **not** open-source under our MIT license; use, redistribution and commercial
terms are governed by NVIDIA's CUDA Toolkit / cuDNN license agreements shipped with
the wheels. Review them before redistributing `.venv` or creating an installer. They
are installed only for the GPU mode; CPU mode does not require them.

| Component (PyPI distribution) | Tested version | Terms / notes |
| --- | --- | --- |
| `onnxruntime-gpu` | 1.32.0 | MIT; provider DLL dynamically loads CUDA/cuDNN libraries |
| `nvidia-cublas` (cuBLAS / cuBLASLt 13) | 13.11.0.59 | NVIDIA proprietary terms; `cublasLt64_13.dll` etc. |
| `nvidia-cuda-runtime` (CUDA runtime 13) | 13.5.76 | NVIDIA proprietary terms |
| `nvidia-cuda-nvrtc` (NVRTC 13) | 13.5.79 | NVIDIA proprietary terms |
| `nvidia-cudnn-cu13` (cuDNN 9) | 9.29.0.40 | NVIDIA proprietary terms |

`inpaint.py` adds the DLL directories of these wheels to the Windows search path
before importing onnxruntime. `onnxruntime-directml` was evaluated but removed
after its provider failed on a LaMa MatMul node; it is not part of the delivered
runtime requirements. TensorRT EP was not installed or used.

## Development / tests only (not shipped in `extension/`)

| Component | Version | License | Notes |
| --- | --- | --- | --- |
| pytest | 9.2.0 | MIT | test runner |
| httpx | 0.29.0 | BSD-3-Clause | test tooling |
| Playwright for Python | 1.66.0 | Apache-2.0 | browser smoke tests only |
| Playwright-bundled Chromium / Chrome for Testing 160 | downloaded by Playwright | Chromium/Chrome third-party licenses | only for automated tests; not included in project or extension |
| Windows Edge 159 | system browser | Microsoft/Chromium terms | used for an extra capability probe; final browser tests use Playwright Chromium |

## Extension artwork and text

`extension/icons/icon16.png`, `icon32.png`, `icon48.png`, `icon128.png` and
`icon-source-512.png` are original programmatic drawings generated by
`scripts/make_icons.py` from this project. No third-party image, logo or icon
was copied. UI copy, legal templates and README are original text; replace
placeholder contact details before public distribution.

## Trademarks

Chrome and Edge are trademarks of their respective owners. This is an
independent project and is not endorsed by Google, Microsoft, Samsung or the
LaMa authors.

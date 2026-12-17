# Models

`lama_fp32.onnx` is not committed to source control (`.gitignore`) but is included
in the delivered working directory after running `scripts/fetch-model.ps1` or
`.venv\Scripts\python.exe scripts\fetch_model.py`.

- Verified file: `lama_fp32.onnx`
- Size: **208,044,816 bytes**
- SHA-256: `1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6`
- Source: <https://huggingface.co/Carve/LaMa-ONNX> (mirror used:
  <https://hf-mirror.com/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx>)
- Original model: LaMa / big-lama by Samsung Research, <https://github.com/advimman/lama>
- License: **Apache-2.0** (per the Hugging Face model card metadata and the
  original LaMa repository)
- Export: Carve-Photos fixed-512×512 ONNX port (`image` + `mask` float32 inputs,
  `output` RGB float32 0..255). The project uses the file unmodified.

The file is NOT part of our MIT-licensed source. Redistribution of the weights
must retain the Apache-2.0 license/notice. See `THIRD_PARTY_NOTICES.md`.

## Offline / mirror download

```powershell
# from project root; first run setup.ps1 once to create .venv
powershell -ExecutionPolicy Bypass -File scripts\fetch-model.ps1

# choose a specific reachable mirror / more workers
.\.venv\Scripts\python.exe scripts\fetch_model.py --url https://your-mirror/lama_fp32.onnx --workers 12

# verify only
.\.venv\Scripts\python.exe -c "import hashlib; print(hashlib.sha256(open(r'backend/models/lama_fp32.onnx','rb').read()).hexdigest())"
```

If your machine is offline, copy a previously verified `lama_fp32.onnx` to
`backend/models/` or set `WATERMARK_MODEL_PATH` to its absolute path. The hash
above must match; the backend refuses mismatched files and tells you how to fix it.

## Optional 4× upscaler: Real-ESRGAN anime 6B (ONNX)

This is a separate optional helper for anime/illustration images; it is **not**
used by the extension's watermark inpainting jobs and does not change their
results. `scripts/upscale_image.py` uses it to enlarge an already exported
watermark-removed image 4× with overlapping tiled inference and seam blending.

- Included file: `RealESRGAN_x4plus_anime_6B.onnx`
- Size: **17,906,556 bytes**
- SHA-256: `2648cab4c4343541c1aa291c6754e9e8edbe7a813fffc2a677423dd12cb6b7f7`
- Downloaded ONNX conversion: <https://hf-mirror.com/deepghs/imgutils-models/resolve/main/real_esrgan/RealESRGAN_x4plus_anime_6B.onnx>
  (mirror repo metadata license MIT; converter: deepghs/imgutils-models)
- Upstream weights/project: `RealESRGAN_x4plus_anime_6B.pth` from
  <https://github.com/xinntao/Real-ESRGAN> release v0.2.2.4,
  **BSD-3-Clause, Copyright (c) 2021 Xintao Wang**
- Input/output: NCHW float32 RGB 0..1, dynamic H/W; output 4×, clip to 0..1.
- Metadata/manifest: `real-esrgan-manifest.json`; full notice: `THIRD_PARTY_NOTICES.md`.

Example (from the project root):

```powershell
.\.venv\Scripts\python.exe scripts\upscale_image.py `
  --input outputs\watermark_removed_1024x1536.png `
  --output outputs\watermark_removed_4x_4096x6144.png `
  --jpeg outputs\watermark_removed_4x_4096x6144.jpg
```

The tool uses 256px tiles, 64px overlap and 48px real-image context, with
complementary linear weights in both axes to remove seams. On the RTX 4060
Laptop 8GB + CUDA path 40 tiles take about 14–17 seconds; CPU is supported but
much slower. **Upscaling synthesizes detail**; it does not restore the artist's
original pixels and may alter fine texture/linework. Check the result before
publishing.

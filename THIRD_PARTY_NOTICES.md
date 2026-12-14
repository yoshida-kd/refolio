# Third-party software

Refolio itself is under the MIT License (`LICENSE`). It ships programs and a font by others in the VS Code extension, and
installs or downloads others when you ask for them. Each keeps its own license.

## Shipped in the VS Code extension

| Software | Version | License | Where |
|---|---|---|---|
| [uv](https://github.com/astral-sh/uv) (Astral Software Inc.) | 0.12.18 | MIT or Apache-2.0 | `bin/uv`; license texts in `third_party/uv/` |
| [PDFium](https://pdfium.googlesource.com/pdfium/) (The PDFium Authors) as WebAssembly, built by [pdfium-lib](https://github.com/paulocoutinhox/pdfium-lib) | chromium/8046 (pdfium-lib 8046d) | BSD-3-Clause; built in: FreeType (FTL), libjpeg-turbo (IJG, BSD-3-Clause, zlib), OpenJPEG (BSD-2-Clause), Little CMS (MIT), zlib, AGG 2.3, fast_float (MIT), dragonbox (BSL-1.0), Abseil (Apache-2.0); pdfium-lib and Emscripten glue MIT | `media/pdfium/`; license texts in `media/pdfium/LICENSES.md` |
| [Noto Sans CJK JP](https://github.com/notofonts/noto-cjk) Regular (Adobe, Google), the JIS / CP932 characters only | 2.004 | SIL Open Font License 1.1 | `media/fonts/NotoSansJP-Regular.otf` (for PDFs whose Japanese fonts are not embedded); license text in `media/fonts/OFL.txt` |

## Installed from PyPI when Refolio is set up (`pip`/`uv`, not shipped)

| Software | License |
|---|---|
| Python (installed by uv, python-build-standalone) | PSF License and the licenses of its bundled libraries |
| [NumPy](https://numpy.org/) | BSD-3-Clause |
| [opencv-python-headless](https://github.com/opencv/opencv-python) | Apache-2.0 (OpenCV); the wheel bundles third-party libraries under their own licenses (FFmpeg: LGPL-2.1) |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) | Apache-2.0 or BSD-3-Clause; PDFium: BSD-3-Clause and others |
| [wgpu-py](https://github.com/pygfx/wgpu-py) with wgpu-native (`refolio[gpu]`, the extension installs it) | BSD-2-Clause (wgpu-py, rendercanvas); MIT or Apache-2.0 (wgpu-native); cffi: MIT-0; pycparser: BSD-3-Clause |

## Downloaded only when you ask for them

| Software | When | License |
|---|---|---|
| [NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite) (National Diet Library, Japan) and its models | `refolio setup --ocr` (the extension's first setup) | CC BY 4.0. Its own dependencies are listed in its `LICENCE_DEPENDENCEIES` |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) (CPU, or onnxruntime-gpu with `--gpu`) | with NDLOCR-Lite | MIT |
| NVIDIA CUDA and cuDNN libraries (`nvidia-*` packages) | `refolio setup --ocr --gpu` only | NVIDIA proprietary licenses: installing them means accepting NVIDIA's terms |
| [Real-ESRGAN ncnn Vulkan](https://github.com/xinntao/Real-ESRGAN) v0.2.5.0 and its models | `refolio setup --sr` (the extension's first setup) | BSD-3-Clause |

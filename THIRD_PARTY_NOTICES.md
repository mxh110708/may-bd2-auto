# Third-Party Notices

This project uses and references third-party open-source projects. This file is
informational and does not replace the upstream license texts.

## Upstream Projects

This tool (`May BD2 Auto`) is a personal customized derivative of
[nobell001/YES-BD2](https://github.com/nobell001/YES-BD2), which itself is
derived from [GodRaymond233/ok-bd2](https://github.com/GodRaymond233/ok-bd2),
released under GPL-3.0 (see `LICENSE`). This repository preserves that license
and its notices.

## Bundled Files From Other Projects

| What | Where | License / notice | Source |
|---|---|---|---|
| LXGW WenKai Screen (霞鹜文楷) | `assets/fonts/` | SIL Open Font License 1.1, see `assets/fonts/OFL.txt` | https://github.com/lxgw/LxgwWenKai-Screen |
| Lucide icons | `assets/ui/icons/` | ISC, see `assets/ui/icons/LICENSE` | https://github.com/lucide-icons/lucide |
| ChildStream (clone-desktop viewer, adapted) | `tools/clone_desktop/` | MIT, see `tools/clone_desktop/LICENSE-childstream.txt` | https://github.com/mattxslv/childstream |
| Dustweave (Soul, LastNight, Fishing, Territory) | `tools/sidecar/` | MIT License, Copyright (c) 2026 MadestSamurai, see `tools/sidecar/LICENSE-dustweave-MIT.txt` | https://cnb.cool/dustweave/Dustweave |
| HiGHS linear/MIP solver (bundled for LastNight) | `tools/sidecar/dustweave/third-party/highs/` | MIT License, Copyright (c) 2026 HiGHS, see `tools/sidecar/dustweave/third-party/highs/LICENSE.txt` | https://github.com/ERGO-Code/HiGHS |
| Lucian UX/UI Prompt #438 ("Loading to done button", ported to Qt) | `src/ui/shell/progress_button.py` | MIT License (c) 2026 Seokwoooo | https://lucianlabs.dev/uxui-prompt/#438 |
| Item icons | `assets/ui/items/` | Game art hosted by BD2DB; rights stay with the game's publisher, see `assets/ui/items/SOURCE.md` | https://browndust2-db.souseha.com/ |

## Data Sources

| What | How it is used | Source |
|---|---|---|
| BD2DB (souseha) | Game names (`tools/i18n/`), item icons, exclusive gear & counseling data | https://browndust2-db.souseha.com/ |
| 「跑商售卖物品」 sheet by 時樂淵 | Trade selling schedule reference | https://space.bilibili.com/14949646 |

## Direct Runtime Dependencies

| Project | Use in this project | License / notice | Source |
|---|---|---|---|
| ok-script | Core GUI, task framework, capture, input, OCR integration | Upstream GitHub repository contains AGPL-3.0 `LICENSE.txt` | https://github.com/ok-oldking/ok-script |
| adbutils | Required by `ok-script` DeviceManager at import time | MIT | https://github.com/openatx/adbutils |
| msvc-runtime | Bundled Microsoft Visual C++ runtime DLLs for portable runtime | Microsoft redistributable components | https://pypi.org/project/msvc-runtime/ |
| numpy | Array processing and image matching | BSD-3-Clause | https://github.com/numpy/numpy |
| onnxocr-ppocrv5 | OCR inference pipeline | Apache-2.0 | https://github.com/ok-oldking/OnnxOCR |
| PP-OCRv6 small recognizer (`assets/ocr/ppocrv6_small_rec`) | Text recognition ONNX model | Apache-2.0 | https://github.com/jingsongliujing/OnnxOCR |
| opencv-python | Image processing and template matching | Apache-2.0 | https://github.com/opencv/opencv-python |
| OpenVINO | OCR/model runtime acceleration | Apache-2.0 | https://github.com/openvinotoolkit/openvino |
| Pillow | Image file handling | MIT-CMU | https://github.com/python-pillow/Pillow |
| psutil | Process inspection | BSD-3-Clause | https://github.com/giampaolo/psutil |
| pynput | Input monitoring/control support | LGPL-3.0 | https://github.com/moses-palmer/pynput |
| PySide6 | Qt UI binding | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | https://code.qt.io/cgit/pyside/pyside-setup.git |
| PySide6-Fluent-Widgets | Fluent UI widgets | GPL-3.0 | https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6 |
| pywin32 | Windows API bindings | PSF License | https://github.com/mhammond/pywin32 |

## Optional .NET 8 Sidecar Dependencies

The Dustweave sidecar uses SharpMonoInjector (vendored with its license in
`tools/sidecar/dustweave/third-party/SharpMonoInjector/`), HiGHS (MIT, vendored
with its license in `tools/sidecar/dustweave/third-party/highs/`), Lib.Harmony
(MIT), Mono.Cecil (MIT), and Microsoft.CodeAnalysis.CSharp (MIT).

## Game And Platform Materials

BrownDust II names, UI screenshots, icons, and template images belong to their
respective rights holders. This project uses them only for image recognition,
testing, and documentation of this automation tool.

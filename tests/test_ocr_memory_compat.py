import unittest
from unittest.mock import patch

from src.compat import ocr_memory
from src.compat.ocr_memory import (
    CACHE_CAPACITY_KEY,
    CPU_RUNTIME_CACHE_CAPACITY,
    patch_core_compile_model,
)


def _fake_core_class():
    class FakeCore:
        def compile_model(self, model, device_name=None, config=None):
            return model, device_name, config

    patch_core_compile_model(FakeCore)
    return FakeCore


class OcrMemoryTest(unittest.TestCase):
    def test_cpu_compile_gets_cache_cap(self):
        core = _fake_core_class()()
        self.assertEqual(
            core.compile_model(model="m", device_name="CPU"),
            ("m", "CPU", {CACHE_CAPACITY_KEY: CPU_RUNTIME_CACHE_CAPACITY}),
        )

    def test_existing_config_is_kept_and_own_cap_wins(self):
        core = _fake_core_class()()
        original = {"A": 1}
        _, _, config = core.compile_model("m", "CPU", original)
        self.assertEqual(config, {"A": 1, CACHE_CAPACITY_KEY: CPU_RUNTIME_CACHE_CAPACITY})
        self.assertEqual(original, {"A": 1})
        _, _, config = core.compile_model("m", "CPU", {"A": 1, CACHE_CAPACITY_KEY: 7})
        self.assertEqual(config, {"A": 1, CACHE_CAPACITY_KEY: 7})

    def test_other_devices_untouched(self):
        core = _fake_core_class()()
        self.assertEqual(core.compile_model(model="m", device_name="NPU"), ("m", "NPU", None))
        self.assertEqual(core.compile_model("m"), ("m", None, None))
        config = {"A": 1}
        self.assertIs(core.compile_model("m", "GPU", config)[2], config)

    def test_patch_is_applied_once(self):
        cls = _fake_core_class()
        patched = cls.compile_model
        patch_core_compile_model(cls)
        self.assertIs(cls.compile_model, patched)

    def test_real_openvino_ocr_compiles_and_reads_with_cap(self):
        import cv2
        import numpy as np
        import openvino
        from onnxocr.onnx_paddleocr import ONNXPaddleOcr

        real_core = openvino.Core
        seen = []

        # Observe the config after the installer injects it, even when another
        # test already imported src.config and patched the real Core.
        class RecordingCore:
            def __init__(self):
                self.core = real_core()

            def __getattr__(self, name):
                return getattr(self.core, name)

            def compile_model(self, model, device_name=None, config=None):
                seen.append((device_name, config))
                return self.core.compile_model(model, device_name, config)

        with patch.object(openvino, "Core", RecordingCore):
            ocr_memory.install_ocr_memory_cap()
            engine = ONNXPaddleOcr(use_angle_cls=False, use_openvino=True, use_npu=False)
            frame = np.full((80, 360, 3), 255, np.uint8)
            cv2.putText(frame, "12345", (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (0, 0, 0), 3)
            texts = [text for _box, (text, _score) in (engine.ocr(frame)[0] or [])]

        self.assertIn("12345", "".join(texts))
        self.assertTrue(seen)
        for device, config in seen:
            self.assertEqual(device, "CPU")
            self.assertEqual(config[CACHE_CAPACITY_KEY], CPU_RUNTIME_CACHE_CAPACITY)

import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import label_studio_server as server


def intent_for(raster: bytes, task_id: str = "test-task-0001") -> dict:
    pbm = server.PBM_HEADER + raster
    return {
        "taskId": task_id,
        "maxAttempts": 1,
        "printerProfileId": server.PROFILE_ID,
        "artifact": {
            "documentId": "label",
            "revision": 4,
            "width": server.WIDTH,
            "height": server.HEIGHT,
            "mimeType": "image/x-portable-bitmap",
            "sha256": hashlib.sha256(pbm).hexdigest(),
            "blackPixelCount": sum(server.BIT_COUNTS[byte] for byte in raster),
            "dataBase64": base64.b64encode(pbm).decode("ascii"),
        },
    }


class PrintIntentTests(unittest.TestCase):
    def test_finds_the_fixed_usb_printer_in_sysfs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            device = Path(directory) / "1-1"
            device.mkdir()
            (device / "idVendor").write_text("2e3c\n", encoding="ascii")
            (device / "idProduct").write_text("5750\n", encoding="ascii")
            self.assertTrue(server.fixed_usb_device_present(Path(directory)))

    def test_rejects_a_different_usb_device(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            device = Path(directory) / "1-1"
            device.mkdir()
            (device / "idVendor").write_text("1d6b\n", encoding="ascii")
            (device / "idProduct").write_text("0002\n", encoding="ascii")
            self.assertFalse(server.fixed_usb_device_present(Path(directory)))

    def test_validates_the_fixed_profile(self) -> None:
        raster = bytes([0x80]) + bytes(server.ROW_BYTES * server.HEIGHT - 1)
        task_id, actual, metadata = server.validate_print_intent(intent_for(raster))
        self.assertEqual(task_id, "test-task-0001")
        self.assertEqual(actual, raster)
        self.assertEqual(metadata["blackPixelCount"], 1)

    def test_rejects_a_blank_label(self) -> None:
        raster = bytes(server.ROW_BYTES * server.HEIGHT)
        with self.assertRaisesRegex(server.RequestError, "blackPixelCount"):
            server.validate_print_intent(intent_for(raster))

    def test_rejects_retry_permission(self) -> None:
        raster = bytes([0x80]) + bytes(server.ROW_BYTES * server.HEIGHT - 1)
        value = intent_for(raster)
        value["maxAttempts"] = 2
        with self.assertRaisesRegex(server.RequestError, "maxAttempts"):
            server.validate_print_intent(value)

    def test_builds_one_raw_tspl_submission(self) -> None:
        raster = bytes([0x80]) + bytes(server.ROW_BYTES * server.HEIGHT - 1)
        tspl = server.build_tspl(raster)
        prefix = b"BITMAP 0,0,100,1200,0,"
        raster_start = tspl.index(prefix) + len(prefix)
        self.assertEqual(tspl[raster_start:raster_start + 2], bytes([0x7F, 0xFF]))
        self.assertTrue(tspl.endswith(b"\r\nPRINT 1,1\r\n"))
        self.assertEqual(tspl.count(b"PRINT 1,1"), 1)


class ArtworkHistoryTests(unittest.TestCase):
    def test_stores_and_lists_the_original_upload_without_a_print_receipt(self) -> None:
        source = b"\x89PNG\r\noriginal-upload"
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            item, created = server.store_artwork_source(
                source,
                "shipping-label.png",
                "image/png",
                state,
                uploaded_at="2026-09-01T01:02:03+00:00",
            )

            self.assertTrue(created)
            self.assertEqual(item["id"], hashlib.sha256(source).hexdigest())
            self.assertEqual((state / "artwork" / f'{item["id"]}.source').read_bytes(), source)
            self.assertEqual(server.list_artwork_sources(state), [item])
            self.assertFalse((state / "receipts").exists())

    def test_deduplicates_the_same_uploaded_file_by_content(self) -> None:
        source = b"%PDF-1.7\noriginal"
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            first, first_created = server.store_artwork_source(
                source,
                "label.pdf",
                "application/pdf",
                state,
                uploaded_at="2026-09-01T01:02:03+00:00",
            )
            second, second_created = server.store_artwork_source(
                source,
                "renamed.pdf",
                "application/pdf",
                state,
                uploaded_at="2026-09-01T02:03:04+00:00",
            )

            self.assertTrue(first_created)
            self.assertFalse(second_created)
            self.assertEqual(second, first)
            metadata_files = list((state / "artwork").glob("*.json"))
            self.assertEqual(len(metadata_files), 1)
            self.assertEqual(json.loads(metadata_files[0].read_text())["name"], "label.pdf")

    def test_rejects_unsupported_or_oversized_uploads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            with self.assertRaisesRegex(server.RequestError, "supported image or PDF"):
                server.store_artwork_source(b"hello", "notes.txt", "text/plain", state)
            with self.assertRaisesRegex(server.RequestError, "too large"):
                server.store_artwork_source(
                    b"x" * (server.MAX_ARTWORK_BYTES + 1),
                    "huge.png",
                    "image/png",
                    state,
                )


if __name__ == "__main__":
    unittest.main()

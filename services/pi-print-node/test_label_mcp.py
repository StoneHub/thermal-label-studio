import base64
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

import label_mcp as mcp
import label_studio_server as server

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    Image = None
try:
    import qrcode
    from pyzbar import pyzbar  # noqa: F401
except ImportError:  # pragma: no cover
    qrcode = None

QR_TEXT = "https://example.com/return/ABC123-RMA"
# A made-up return page (see thermal-label-studio e2e/fixtures/make_return_page.py): a 4x6 UPS-style
# label turned a quarter turn counter-clockwise inside a gray dashed cut box. Its ink spans about
# x 195-1017, y 438-1014, and its address block (x 195-240) stands apart from the bar codes.
RETURN_PAGE = Path(__file__).with_name("fixtures") / "synthetic-return-page.png"
TRACKING = "1Z999AA10123456784"


def screenshot_with_qr(module: int = 5) -> bytes:
    """A phone-sized screenshot with a small QR code among other content."""
    code = qrcode.QRCode(border=0, box_size=module, error_correction=qrcode.constants.ERROR_CORRECT_M)
    code.add_data(QR_TEXT)
    symbol = code.make_image(fill_color="black", back_color="white").get_image().convert("RGB")
    shot = Image.new("RGBA", (1080, 2340), (255, 255, 255, 255))
    draw = ImageDraw.Draw(shot)
    draw.rectangle((0, 0, 1080, 220), fill=(255, 102, 0, 255))
    draw.rectangle((60, 1900, 1020, 2000), outline=(0, 0, 0, 255), width=4)
    draw.text((100, 900), "Drop off at any UPS", fill=(0, 0, 0, 255))
    shot.paste(symbol, (420, 1100))
    buffer = io.BytesIO()
    shot.save(buffer, format="PNG")
    return buffer.getvalue()


class FakeNode:
    def __init__(self, directory: Path, ready: bool = True) -> None:
        self.directory = directory
        self.ready = ready
        self.submitted: list[tuple[str, bytes, dict]] = []

    def node(self) -> mcp.PrintNode:
        return mcp.PrintNode(
            state_dir=self.directory,
            store_artwork=lambda source, name, mime: server.store_artwork_source(source, name, mime, self.directory),
            load_artwork=lambda artwork_id: server.load_artwork_source(artwork_id, self.directory),
            list_artwork=lambda: server.list_artwork_sources(self.directory),
            label_status=lambda: {"ready": self.ready, "detail": "ready" if self.ready else "USB device missing"},
            submit_label=self.submit,
        )

    def submit(self, task_id: str, raster: bytes, metadata: dict) -> str:
        if any(task == task_id for task, _, _ in self.submitted):
            raise server.RequestError(409, "This taskId was already consumed. The label was not submitted again.")
        self.submitted.append((task_id, raster, metadata))
        return "OFFNOVA_N-6140-42"


def rpc(endpoint: mcp.McpEndpoint, method: str, params: dict | None = None, request_id: int = 1):
    body = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        body["params"] = params
    return endpoint.handle(json.dumps(body).encode("utf-8"))


def call(endpoint: mcp.McpEndpoint, name: str, arguments: dict) -> dict:
    return rpc(endpoint, "tools/call", {"name": name, "arguments": arguments})["result"]


class ProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.fake = FakeNode(Path(self.temp.name))
        self.endpoint = mcp.McpEndpoint(mcp.LabelTools(self.fake.node()),
                                        lambda error: error.detail if isinstance(error, server.RequestError) else None)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_initialize_negotiates_a_supported_version(self) -> None:
        result = rpc(self.endpoint, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                   "clientInfo": {"name": "test", "version": "1"}})["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertIn("tools", result["capabilities"])
        unknown = rpc(self.endpoint, "initialize", {"protocolVersion": "1999-01-01"})["result"]
        self.assertEqual(unknown["protocolVersion"], mcp.SUPPORTED_PROTOCOL_VERSIONS[0])

    def test_notifications_get_no_response(self) -> None:
        body = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
        self.assertIsNone(self.endpoint.handle(body))

    def test_lists_the_fixed_tools(self) -> None:
        names = [tool["name"] for tool in rpc(self.endpoint, "tools/list")["result"]["tools"]]
        self.assertEqual(names, ["printer_status", "artwork_list", "artwork_upload", "artwork_find_qr",
                                 "artwork_find_label", "label_prepare", "label_print"])

    def test_unknown_method_and_tool(self) -> None:
        self.assertEqual(rpc(self.endpoint, "resources/list")["error"]["code"], -32601)
        self.assertEqual(rpc(self.endpoint, "tools/call", {"name": "shell", "arguments": {}})["error"]["code"], -32602)

    def test_parse_error(self) -> None:
        self.assertEqual(self.endpoint.handle(b"{")["error"]["code"], -32700)

    def test_status_reports_the_label_queue(self) -> None:
        result = call(self.endpoint, "printer_status", {})
        self.assertTrue(result["structuredContent"]["label"]["ready"])

    def test_same_origin_guard(self) -> None:
        self.assertTrue(server.same_origin(None, "pi.example.ts.net"))
        self.assertTrue(server.same_origin("https://pi.example.ts.net", "pi.example.ts.net"))
        self.assertFalse(server.same_origin("https://evil.example", "pi.example.ts.net"))


@unittest.skipIf(Image is None or qrcode is None, "Pillow, qrcode and pyzbar are needed for image tests")
class LabelToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.fake = FakeNode(Path(self.temp.name))
        self.endpoint = mcp.McpEndpoint(mcp.LabelTools(self.fake.node()),
                                        lambda error: error.detail if isinstance(error, server.RequestError) else None)
        upload = call(self.endpoint, "artwork_upload", {
            "name": "return.png", "mimeType": "image/png",
            "dataBase64": base64.b64encode(screenshot_with_qr()).decode("ascii")})
        self.assertNotIn("isError", upload)
        self.artwork_id = upload["structuredContent"]["artworkId"]

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_upload_appears_in_the_list(self) -> None:
        items = call(self.endpoint, "artwork_list", {})["structuredContent"]["items"]
        self.assertEqual(items[0]["id"], self.artwork_id)

    def test_finds_the_qr_code_with_its_quiet_zone(self) -> None:
        codes = call(self.endpoint, "artwork_find_qr", {"artworkId": self.artwork_id})["structuredContent"]["codes"]
        self.assertEqual(len(codes), 1)
        code = codes[0]
        self.assertEqual(code["data"], QR_TEXT)
        self.assertAlmostEqual(code["modulePixels"], 5, delta=0.5)
        # Four 5 px modules of white around the symbol.
        self.assertAlmostEqual(code["box"]["x"] - code["crop"]["x"], 20, delta=3)
        self.assertAlmostEqual(code["crop"]["width"] - code["box"]["width"], 40, delta=6)

    def test_prepares_a_scannable_enlarged_qr_label(self) -> None:
        result = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id, "crop": "qr"})
        self.assertNotIn("isError", result)
        prepared = result["structuredContent"]
        self.assertTrue(prepared["codeCheck"]["readable"])
        self.assertEqual(prepared["rotation"], 0)
        self.assertGreater(prepared["printedInches"]["width"], 3.8)  # Nearly the whole 4 inch label width.
        self.assertGreater(prepared["codeCheck"]["printedModuleDots"], 15)
        image = result["content"][1]
        self.assertEqual(image["type"], "image")
        preview = Image.open(io.BytesIO(base64.b64decode(image["data"])))
        self.assertEqual(preview.size, (800, 1200))
        pbm = (Path(self.temp.name) / "prepared" / f"{prepared['preparedId']}.pbm").read_bytes()
        self.assertEqual(hashlib.sha256(pbm).hexdigest(), prepared["preparedId"])
        self.assertTrue(pbm.startswith(server.PBM_HEADER))

    def test_scale_percent_shrinks_the_label_content(self) -> None:
        full = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id, "crop": "qr"})["structuredContent"]
        half = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id, "crop": "qr", "scalePercent": 50})["structuredContent"]
        self.assertAlmostEqual(half["printedInches"]["width"], full["printedInches"]["width"] / 2, delta=0.02)
        self.assertTrue(half["codeCheck"]["readable"])

    def test_explicit_crop_and_auto_rotation(self) -> None:
        wide = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id,
                                                     "crop": {"x": 0, "y": 1880, "width": 1080, "height": 140}})
        self.assertEqual(wide["structuredContent"]["rotation"], 90)
        upright = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id, "rotation": 0,
                                                        "crop": {"x": 0, "y": 1880, "width": 1080, "height": 140}})
        self.assertEqual(upright["structuredContent"]["rotation"], 0)

    def test_rejects_a_crop_outside_the_image(self) -> None:
        result = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id,
                                                       "crop": {"x": 1000, "y": 0, "width": 200, "height": 10}})
        self.assertTrue(result["isError"])
        self.assertIn("inside", result["content"][0]["text"])

    def test_prints_the_prepared_label_once(self) -> None:
        prepared = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id, "crop": "qr"})["structuredContent"]
        receipt = call(self.endpoint, "label_print", {"preparedId": prepared["preparedId"], "taskId": "mcp-test-0001"})
        self.assertEqual(receipt["structuredContent"]["status"], "started")
        self.assertEqual(receipt["structuredContent"]["physicalCompletion"], "unknown")
        task, raster, metadata = self.fake.submitted[0]
        self.assertEqual(metadata["sha256"], prepared["preparedId"])
        self.assertEqual(server.PBM_HEADER + raster,
                         (Path(self.temp.name) / "prepared" / f"{prepared['preparedId']}.pbm").read_bytes())
        again = call(self.endpoint, "label_print", {"preparedId": prepared["preparedId"], "taskId": "mcp-test-0001"})
        self.assertTrue(again["isError"])
        self.assertIn("already consumed", again["content"][0]["text"])
        self.assertEqual(len(self.fake.submitted), 1)

    def test_does_not_print_when_the_printer_is_not_ready(self) -> None:
        prepared = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id, "crop": "qr"})["structuredContent"]
        self.fake.ready = False
        result = call(self.endpoint, "label_print", {"preparedId": prepared["preparedId"], "taskId": "mcp-test-0002"})
        self.assertTrue(result["isError"])
        self.assertEqual(self.fake.submitted, [])

    def test_an_uncertain_submission_is_never_presented_as_retryable(self) -> None:
        prepared = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id, "crop": "qr"})["structuredContent"]

        def lost(task_id, raster, metadata):
            raise TimeoutError("lp timed out")

        self.endpoint.tools.node = mcp.PrintNode(**{**self.fake.node().__dict__, "submit_label": lost})
        result = call(self.endpoint, "label_print", {"preparedId": prepared["preparedId"], "taskId": "mcp-test-0004"})
        self.assertTrue(result["isError"])
        self.assertIn("Do not retry", result["content"][0]["text"])

    def test_exif_rotation_is_applied(self) -> None:
        source = Image.new("L", (300, 100), 255)
        ImageDraw.Draw(source).rectangle((0, 0, 49, 99), fill=0)  # Black stripe on the left.
        exif = Image.Exif()
        exif[0x0112] = 6  # Stored sideways; display turned 90 degrees clockwise.
        path = Path(self.temp.name) / "photo.jpg"
        source.convert("RGB").save(path, format="JPEG", exif=exif.tobytes())
        gray = mcp.load_gray(path, "image/jpeg")
        self.assertEqual(gray.size, (100, 300))
        self.assertLess(gray.getpixel((50, 10)), 64)  # The stripe is now along the top.
        self.assertGreater(gray.getpixel((50, 290)), 192)

    def test_transparent_pixels_become_white_paper(self) -> None:
        path = Path(self.temp.name) / "clear.png"
        image = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
        image.putpixel((5, 5), (0, 0, 0, 255))
        image.save(path)
        gray = mcp.load_gray(path, "image/png")
        self.assertEqual(gray.getpixel((0, 0)), 255)
        self.assertEqual(gray.getpixel((5, 5)), 0)

    def test_unknown_prepared_label(self) -> None:
        result = call(self.endpoint, "label_print", {"preparedId": "0" * 64, "taskId": "mcp-test-0003"})
        self.assertTrue(result["isError"])

    def test_raster_matches_the_receiver_contract(self) -> None:
        prepared = call(self.endpoint, "label_prepare", {"artworkId": self.artwork_id, "crop": "qr"})["structuredContent"]
        pbm = (Path(self.temp.name) / "prepared" / f"{prepared['preparedId']}.pbm").read_bytes()
        intent = {"taskId": "contract-0001", "maxAttempts": 1, "printerProfileId": server.PROFILE_ID, "artifact": {
            "width": 800, "height": 1200, "mimeType": "image/x-portable-bitmap", "sha256": prepared["preparedId"],
            "blackPixelCount": prepared["blackPixelCount"], "dataBase64": base64.b64encode(pbm).decode("ascii")}}
        self.assertEqual(server.validate_print_intent(intent)[0], "contract-0001")


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(Image is None or qrcode is None, "Pillow, qrcode and pyzbar are needed for image tests")
class ShippingLabelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.fake = FakeNode(Path(self.temp.name))
        self.endpoint = mcp.McpEndpoint(mcp.LabelTools(self.fake.node()))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def upload(self, name: str, mime_type: str, data: bytes) -> str:
        result = call(self.endpoint, "artwork_upload", {"name": name, "mimeType": mime_type,
                                                        "dataBase64": base64.b64encode(data).decode("ascii")})
        self.assertNotIn("isError", result)
        return result["structuredContent"]["artworkId"]

    def test_finds_the_sideways_label_between_cut_lines(self) -> None:
        artwork_id = self.upload("return.png", "image/png", RETURN_PAGE.read_bytes())
        label = call(self.endpoint, "artwork_find_label", {"artworkId": artwork_id})["structuredContent"]["label"]
        self.assertEqual(label["rotation"], 90)
        self.assertTrue(label["rotationFromBarcodes"])
        self.assertIn(TRACKING, [code["data"] for code in label["barcodes"]])
        self.assertNotIn("RMA0001TEST", [code["data"] for code in label["barcodes"]])  # The slip below the cut line.
        crop = label["crop"]
        for actual, expected in ((crop["x"], 186), (crop["y"], 429), (crop["x"] + crop["width"], 1026),
                                 (crop["y"] + crop["height"], 1023)):
            self.assertAlmostEqual(actual, expected, delta=6)

    def test_prepares_an_upright_label_whose_codes_still_read(self) -> None:
        artwork_id = self.upload("return.png", "image/png", RETURN_PAGE.read_bytes())
        prepared = call(self.endpoint, "label_prepare", {"artworkId": artwork_id, "crop": "label"})["structuredContent"]
        self.assertEqual(prepared["rotation"], 90)
        self.assertTrue(prepared["codeCheck"]["readable"], prepared["codeCheck"])
        self.assertTrue(prepared["codeCheck"]["upright"])
        self.assertEqual(prepared["threshold"], mcp.SCAN_THRESHOLD)
        self.assertGreater(prepared["printedInches"]["height"], 5.5)

    def test_a_page_without_bar_codes_has_no_label(self) -> None:
        artwork_id = self.upload("qr.png", "image/png", screenshot_with_qr())
        self.assertIsNone(call(self.endpoint, "artwork_find_label", {"artworkId": artwork_id})["structuredContent"]["label"])
        refused = call(self.endpoint, "label_prepare", {"artworkId": artwork_id, "crop": "label"})
        self.assertTrue(refused["isError"])

    @unittest.skipIf(shutil.which("pdftoppm") is None or shutil.which("pdfinfo") is None, "poppler-utils is needed for PDF tests")
    def test_searches_pdf_pages_for_the_label(self) -> None:
        cover = Image.new("L", (1224, 1584), 255)
        ImageDraw.Draw(cover).text((72, 72), "Order summary (made up)", fill=0)
        page = Image.open(RETURN_PAGE).convert("L")
        buffer = io.BytesIO()
        cover.save(buffer, format="PDF", resolution=144, save_all=True, append_images=[page])
        artwork_id = self.upload("return.pdf", "application/pdf", buffer.getvalue())
        found = call(self.endpoint, "artwork_find_label", {"artworkId": artwork_id})["structuredContent"]
        self.assertEqual(found["page"], 2)
        self.assertEqual(found["imageSize"], {"width": 1836, "height": 2376})  # 8.5 x 11 in at 216 dpi.
        self.assertEqual(found["label"]["rotation"], 90)
        prepared = call(self.endpoint, "label_prepare", {"artworkId": artwork_id, "crop": "label"})["structuredContent"]
        self.assertEqual(prepared["page"], 2)
        self.assertTrue(prepared["codeCheck"]["readable"], prepared["codeCheck"])
        first = call(self.endpoint, "label_prepare", {"artworkId": artwork_id, "page": 1})["structuredContent"]
        self.assertEqual(first["page"], 1)
        too_far = call(self.endpoint, "label_prepare", {"artworkId": artwork_id, "page": 3})
        self.assertTrue(too_far["isError"])
        self.assertIn("2 page", too_far["content"][0]["text"])

    @unittest.skipIf(shutil.which("pdftoppm") is None or shutil.which("pdfinfo") is None, "poppler-utils is needed for PDF tests")
    def test_refuses_an_oversized_pdf_page_without_rendering_it(self) -> None:
        buffer = io.BytesIO()
        Image.new("L", (100, 100), 255).save(buffer, format="PDF", resolution=1)  # 100 x 100 inches: 466 MP at 216 dpi.
        artwork_id = self.upload("huge.pdf", "application/pdf", buffer.getvalue())
        with mock.patch.object(mcp, "_poppler", wraps=mcp._poppler) as poppler:
            refused = call(self.endpoint, "label_prepare", {"artworkId": artwork_id})
        self.assertTrue(refused["isError"])
        self.assertIn("megapixels", refused["content"][0]["text"])
        self.assertNotIn("pdftoppm", [called.args[0] for called in poppler.call_args_list])

    @unittest.skipIf(shutil.which("pdftoppm") is None or shutil.which("pdfinfo") is None, "poppler-utils is needed for PDF tests")
    def test_renders_a_turned_pdf_page_at_its_checked_size(self) -> None:
        buffer = io.BytesIO()
        Image.new("L", (300, 200), 255).save(buffer, format="PDF", resolution=72)
        turned = buffer.getvalue().replace(b"/Type /Page\n", b"/Type /Page /Rotate 90\n", 1)
        path = Path(self.temp.name) / "turned.pdf"
        path.write_bytes(turned)
        self.assertEqual(mcp.pdf_page_pixels(path, 1), (900, 600))  # 300 x 200 pt at 216 dpi, before the turn.
        self.assertEqual(mcp.render_pdf_page(path, 1).size, (600, 900))

    @unittest.skipIf(shutil.which("pdftoppm") is None or shutil.which("pdfinfo") is None, "poppler-utils is needed for PDF tests")
    def test_a_pdf_search_stops_at_its_overall_time_limit(self) -> None:
        buffer = io.BytesIO()
        pages = [Image.new("L", (612, 792), 255) for _ in range(3)]
        pages[0].save(buffer, format="PDF", resolution=72, save_all=True, append_images=pages[1:])
        artwork_id = self.upload("slow.pdf", "application/pdf", buffer.getvalue())
        clock = [1000.0]
        real_load = mcp.load_gray

        def slow_load(*arguments, **keywords):
            # Each page seems to take most of the search's time.
            clock[0] += mcp.PDF_SEARCH_SECONDS * .6
            return real_load(*arguments, **keywords)

        with mock.patch.object(mcp.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(mcp, "load_gray", side_effect=slow_load) as load:
            refused = call(self.endpoint, "artwork_find_qr", {"artworkId": artwork_id})
        self.assertTrue(refused["isError"])
        self.assertIn("took too long. Pass page", refused["content"][0]["text"])
        self.assertEqual(load.call_count, 2)  # The third page is never started.

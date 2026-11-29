import io
import os
import shutil
import unittest
from unittest.mock import patch

import pypdfium2 as pdf
from PIL import Image, ImageDraw, ImageFont

from contract_reader import app
import test_library


def mixed_pdf():
    image = Image.new("RGB", (1600, 400), "white")
    font = ImageFont.truetype(os.environ.get("OCR_TEST_FONT", "Arial.ttf"), 46)
    ImageDraw.Draw(image).text((40, 60), "Χρέωση 50 ευρώ. Notice period: 30 days.", font=font, fill="black")
    image_pdf, output = io.BytesIO(), io.BytesIO()
    image.save(image_pdf, format="PDF", resolution=144)
    with pdf.PdfDocument.new() as doc:
        page = doc.new_page(612, 792)
        font = pdf.raw.FPDFText_LoadStandardFont(doc, b"Helvetica")
        obj = pdf.raw.FPDFPageObj_CreateTextObj(doc, font, 12)
        import ctypes
        text = ctypes.create_string_buffer("Customer pays monthly.".encode("utf-16-le") + b"\x00\x00")
        pdf.raw.FPDFText_SetText(obj, ctypes.cast(text, pdf.raw.FPDF_WIDESTRING))
        pdf.raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 40, 650)
        pdf.raw.FPDFPage_InsertObject(page, obj)
        page.gen_content()
        with pdf.PdfDocument(image_pdf.getvalue()) as scanned:
            doc.import_pages(scanned)
            doc.save(output)
    return output.getvalue()


class MixedPDFTest(unittest.TestCase):
    setUp = test_library.LibraryTest.setUp

    def test_pdf_page_and_render_limits(self):
        original = io.BytesIO()
        with pdf.PdfDocument.new() as doc:
            doc.new_page(612, 792)
            doc.new_page(612, 792)
            doc.save(original)
        files = {"file": ("limits.pdf", original.getvalue())}
        with patch.object(app, "MAX_PDF_PAGES", 1):
            self.assertEqual(self.client.post("/library", files=files).status_code, 413)

        with patch.object(app, "MAX_RENDER_PIXELS", 100):
            upload = self.client.post("/library", files=files)
            upload.raise_for_status()
            route = f"/library/{upload.json()}"
            self.assertIn("exceeds the render limit", self.client.get(route).json()["pages"][0][1])
            self.assertEqual(self.client.get(route + "/page/0").status_code, 413)

    def test_ocr_times_out_without_holding_pdf_lock(self):
        original = io.BytesIO()
        with pdf.PdfDocument.new() as doc:
            doc.new_page(612, 792)
            doc.save(original)

        def timed_out(image, lang, timeout):
            self.assertFalse(app.pdf_lock.locked())
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, app.OCR_PAGE_TIMEOUT)
            raise RuntimeError("Tesseract timeout")

        with patch.object(app.pytesseract, "get_languages", return_value=["eng", "ell"]), patch.object(
            app.pytesseract, "image_to_string", timed_out
        ):
            pages = app.read_pdf(original.getvalue())
        self.assertIn("timed out", pages[0][1])

    @unittest.skipUnless(os.environ.get("OCR_TEST_FONT"), "Set OCR_TEST_FONT to a Greek-capable TTF")
    def test_mixed_pages_and_original_image(self):
        raw = mixed_pdf()
        path = "/library/" + str(self.client.post("/library", files={"file":("mixed.pdf", raw)}).json())
        pages = self.client.get(path).json()["pages"]
        self.assertIn("Customer pays monthly.", pages[0][0])
        self.assertEqual(pages[0][1], "digital")
        self.assertEqual(self.client.get(path+"/page/1").headers["content-type"], "image/png")
        digital = self.client.post(path+"/page/0/preview", data={"quote":"Customer pays monthly."})
        self.assertEqual(digital.headers.get("X-Source-Highlight"), "matched")
        if os.environ.get("CONTRACT_READER_REQUIRE_OCR") or shutil.which(app.pytesseract.pytesseract.tesseract_cmd):
            self.assertIn("OCR — check against original", pages[1][1])
            self.assertIn("50 ευρώ", pages[1][0])
            self.assertIn("30 days", pages[1][0])
            scanned = self.client.post(path+"/page/1/preview", data={"quote":"50 ευρώ"})
            self.assertEqual(scanned.headers.get("X-Source-Highlight"), "matched")
            missing = self.client.post(path+"/page/1/preview", data={"quote":"Never present"})
            self.assertEqual(missing.headers.get("X-Source-Highlight"), "unavailable")
        with patch.object(app.pytesseract, "image_to_string", side_effect=OSError()):
            other = self.client.post("/library", files={"file":("partial.pdf", raw)}).json()
            self.assertIn("Incomplete OCR", self.client.get(f"/library/{other}").json()["pages"][1][1])

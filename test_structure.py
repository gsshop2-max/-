"""Run with python -m unittest test_structure after installing the app dependencies."""
import tempfile
import unittest
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from structure import grids, cells_for, table_text, rings, save_image, chart


class GeometryTest(unittest.TestCase):
    def setUp(self):
        self.img = Image.new("L", (780, 610), 255)
        self.pen = ImageDraw.Draw(self.img)

    def table(self, merge=False):
        for x in (70, 260, 450, 640):
            self.pen.line((x, 230 if merge and x == 260 else 90, x, 510), 55, 2)
        for y in (90, 230, 370, 510):
            self.pen.line((260 if merge and y == 370 else 70, y, 640, y), 55, 2)
        gray = np.asarray(self.img)
        result = list(grids(gray))
        self.assertEqual(len(result), 1)
        return cells_for(gray, *result[0])

    def test_empty_cells_and_pipe(self):
        cells = self.table()
        self.assertEqual(len(cells), 9)
        words = [(110, 150, 60, 18, "A|B", 1), (340, 150, 24, 18, "C", 1),
                 (520, 150, 60, 18, "D", 1), (340, 285, 50, 18, "15%", 1)]
        out = table_text(cells, words, self.img, None, None, words)
        self.assertIn(r"A\|B", out)
        self.assertIn("|  | 15% |  |", out)

    def test_spans_and_html(self):
        cells = self.table(True)
        self.assertEqual(len(cells), 7)
        words = [(110, 150, 66, 18, "<가>", 1)]
        out = table_text(cells, words, self.img, None, None, words)
        self.assertIn('colspan="2"', out)
        self.assertIn('rowspan="2"', out)
        self.assertIn('&lt;가&gt;', out)

    def test_paragraph(self):
        for y in range(50, 500, 45):
            self.pen.text((80, y), "ordinary paragraph and numbers 20%", fill=0)
        self.assertFalse(list(grids(np.asarray(self.img))))

    def test_missing_percentage_not_inferred(self):
        self.pen.ellipse((100, 100, 500, 500), fill=120)
        self.pen.ellipse((200, 200, 400, 400), fill=255)
        gray = np.asarray(self.img)
        ring = next(rings(gray))
        self.assertIsNone(chart(gray, self.img, *ring, [], [(300, 150, 40, 20, "70%", 1)], None))

    def test_relative_image(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "a b"
            link = save_image(self.img, dest, 5)
            self.assertIn("a%20b/page-0005.png", link)
            self.assertTrue((dest / 'page-0005.png').is_file())

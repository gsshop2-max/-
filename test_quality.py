"""Run python -m unittest discover after installing the converter."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from quality import Checkpoints, InterruptedConversion, check_table, inspect_page, rates
import guide_markdown as guide


class NumericTests(unittest.TestCase):
    def test_repeated_rates_and_bad_percent(self):
        findings = inspect_page("15% 15% 2.5%", "1596 15% 2.5％")
        self.assertEqual(len(findings['issues']), 1)
        self.assertIn('15%', findings['issues'][0])
        self.assertTrue(inspect_page('', '물가 1~20/0')['issues'])
        self.assertTrue(check_table([['유형','반영비율'],['가','1596'],['나','85%'],['계','100%']]))

    def test_sum_and_exceptions(self):
        data = [['전형','모집인원'],['가','20명'],['나','12명'],['합계','33명']]
        self.assertIn('32',check_table(data)[0])
        data[-1][1]='32명'
        self.assertFalse(check_table(data))
        data[-1]=['다','90명']
        self.assertFalse(check_table(data))
        self.assertFalse(check_table([['1','비율'],['A','15%'],['B','10%'],['C','3%']]))

    def test_ocr_only_value(self):
        info=inspect_page('원본','본문',[[0,0,1,1,'7%',.97]])
        self.assertIn('7%',info['issues'][0])
        self.assertEqual(rates('20.8% 20.8％')['20.8%'],2)

    def test_html_total(self):
        html = '<table>' + ''.join('<tr><td>'+name+'</td><td>'+count+'</td></tr>'
            for name,count in [('유형','인원'),('가','10'),('나','20'),('합계','31')]) + '</table>'
        self.assertIn('30',inspect_page('',html)['issues'][0])
        self.assertFalse(inspect_page('',html.replace('<td>가','<td colspan="2">가'))['issues'])

    def test_grade(self):
        rows=[['구분','내신등급'],['A','12.5'],['B','3.2'],['C','2.1']]
        self.assertEqual(len(check_table(rows)),1)


class ResumeTests(unittest.TestCase):
    def test_file_mode_and_asset_invalidation(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            src=root/'document'
            src.write_bytes(b'original')
            img=root/'page-0001.png'
            img.write_bytes(b'one')
            def open_cache(scan=False):
                return Checkpoints(root,src,root,dict(paddle=False,scan=scan))
            db=open_cache()
            db.write(1,{'text':'test'},True)
            self.assertEqual(db.read(1)['text'],'test')
            img.write_bytes(b'two')
            self.assertIsNone(db.read(1))
            db.write(1,{},False)
            db.close()
            db=open_cache(True)
            self.assertIsNone(db.read(1))
            db.close()
            src.write_bytes(b'changed')
            db=open_cache()
            self.assertIsNone(db.read(1))
            db.close()

    def test_real_pdf_resume(self):
        import pypdfium2 as pdf
        with TemporaryDirectory() as d:
            p=Path(d)/'sample.pdf'
            doc=pdf.PdfDocument.new()
            for _ in range(3):
                page=doc.new_page(200,300)
                page.close()
            doc.save(str(p))
            doc.close()
            stop=Event()
            def halt(*args):
                stop.set()
                return '첫 쪽'
            with patch('spread_ocr.spread_ocr',side_effect=halt):
                with self.assertRaises(InterruptedConversion):
                    guide.convert(p,cache_dir=d,stop=stop)
            with patch('spread_ocr.spread_ocr',return_value='다음 쪽') as mock:
                resumed=guide.convert(p,cache_dir=d)[1]
                self.assertEqual(mock.call_count,2)
                self.assertIn('첫 쪽',resumed)
                self.assertEqual(resumed,guide.convert(p,cache_dir=d)[1])
                self.assertEqual(mock.call_count,2)

class GridRecoveryTests(unittest.TestCase):
    def test_ignore_drawing_inside_cell(self):
        import numpy as np
        from structure import outer_grid
        h=np.zeros((600,800),np.uint8)
        v=np.zeros_like(h)
        for y in [50,230,540]:h[y,50:751]=1
        for x in [50,210,750]:v[50:541,x]=1
        h[125,300:640]=1
        v[80:170,300]=1
        cells=outer_grid([50,210,300,750],[50,125,230,540],h,v)
        self.assertEqual(len(cells),4)
        self.assertEqual(cells[1][-1],(210,50,750,230))

    def test_no_retry_for_agreeing_text(self):
        from structure import table_text
        from unittest.mock import Mock
        from PIL import Image
        words=[(20,25,20,22,'15%',1)]
        img=Image.new('L',(120,120),0)
        ocr=Mock()
        text=table_text([(1,0,1,1,(0,0,100,100))],words,img,ocr,None,words)
        self.assertIn('15%',text)
        ocr.read_image.assert_not_called()

    def test_comparison(self):
        from benchmark_v8 import compare
        first="## 제목 · PDF 1쪽\n\n15%\n\n## PDF 2쪽\n\n본문"
        second="## 제목 · PDF 1쪽\n\n1596\n\n> 숫자·구조 검토 · 15%"
        diff=compare(first,second)
        self.assertEqual(diff['missing_rates'],{'1':{'15%':1}})
        self.assertEqual(diff['missing_pages'],[2])

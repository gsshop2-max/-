"""PDF guidebooks to Markdown, with local Korean OCR for low-text pages."""
import base64
from collections import Counter
from contextlib import ExitStack
from html import escape
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from document_layout import damaged, reading_order, embedded_scans
import pdfplumber
import pypdfium2 as pdfium


class KoreanOCR:
    def __init__(self, stack):
        self.stack = stack
        self.worker = None

    def read(self, page):
        scale = min(2.6, 2900 / max(page.get_size()))
        return self.read_image(page.render(scale=scale).to_pil())

    def read_boxes(self, image):
        return json.loads(self.read_image(image, boxes=True))

    def read_image(self, image, boxes=False):
        if self.worker is None:
            self.folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
            script = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "ocr.ps1"
            self.worker = self.stack.enter_context(subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            ))
            self.stack.callback(self.worker.stdin.close)
        path = self.folder / "page.png"
        image.convert("RGB").save(path)
        self.worker.stdin.write((b"BOX " if boxes else b"")+base64.b64encode(str(path.resolve()).encode()) + b"\n")
        self.worker.stdin.flush()
        line = self.worker.stdout.readline()
        if not line.startswith(b"OK "):
            raise ValueError("OCR 응답 오류")
        return base64.b64decode(line[3:]).decode().replace("\r\n", "\n").strip()


def cell_text(value, html):
    value = (value or "").strip()
    parts = value.splitlines()
    if len(parts) > 1 and all(re.fullmatch("[가-힣]", s) for s in parts):
        value = "".join(parts)
    value = escape(value, quote=False)
    if not html:
        value = value.replace("\\", "\\\\").replace("|", "\\|")
    return value.replace("\n", "<br>")


def table_block(table):
    values = table.extract(x_tolerance=2, y_tolerance=2)
    if len(values) < 2 or len(values[0]) < 2:
        return ""
    cells = table.cells
    xs = sorted({n for cell in cells for n in (cell[0], cell[2])})
    ys = sorted({n for cell in cells for n in (cell[1], cell[3])})
    if len(cells) == (len(xs)-1) * (len(ys)-1):
        lines = ["| " + " | ".join(cell_text(v, False) for v in row) + " |" for row in values]
        lines.insert(1, "| " + " | ".join("---" for _ in xs[:-1]) + " |")
        return "\n".join(lines)
    # Coordinates distinguish actual merged cells from unruled holes.
    text_by_cell = {cell: value for row, texts in zip(table.rows, values)
                    for cell, value in zip(row.cells, texts) if cell is not None}
    occupied = set()
    rows = []
    by_start = {(c[0], c[1]): c for c in cells}
    for i, y in enumerate(ys[:-1]):
        row = []
        for j, x in enumerate(xs[:-1]):
            if (i, j) in occupied:
                continue
            cell = by_start.get((x, y))
            if cell is None:
                row.append("<td></td>")
                continue
            height, width = ys.index(cell[3])-i, xs.index(cell[2])-j
            occupied.update((r, k) for r in range(i, i+height) for k in range(j, j+width))
            attrs = (f' rowspan="{height}"' if height > 1 else "") + (f' colspan="{width}"' if width > 1 else "")
            row.append(f"<td{attrs}>{cell_text(text_by_cell[cell], True)}</td>")
        rows.append("<tr>" + "".join(row) + "</tr>")
    return "<table>\n" + "\n".join(rows) + "\n</table>"


def layout(page, *, inferred_only=False, inserts=()):
    words = page.extract_words(extra_attrs=["size"], x_tolerance=2)
    if not words:
        return ""
    sizes = Counter()
    for w in words:
        sizes[round(w["size"])] += len(w["text"])
    typical = sizes.most_common(1)[0][0]
    blocks = list(inserts)
    cells = []
    numeric_words = [(w, (w["x0"]+w["x1"])/2, (w["top"]+w["bottom"])/2)
                     for w in words if re.search(r"\d",w["text"])]
    for t in page.find_tables():
        if len(t.rows) >= 2 and len(t.columns) >= 2:
            # Booklet tables commonly omit the two outside vertical rules.
            x0, top, x1, bottom = t.bbox
            region = page.crop(t.bbox, strict=False)
            candidates = region.find_tables({"explicit_vertical_lines": [x0, x1]})
            for candidate in candidates:
                if (len(candidate.cells) > len(t.cells)
                        and all(abs(a-b) < 2 for a,b in zip(candidate.bbox,t.bbox))):
                    t = candidate
                    break
        if len(t.cells)<3:
            continue
        grid = table_block(t)
        if grid:
            # A numeric token straddling a ruled cell boundary may have
            # been assigned by its midpoint even though it belongs elsewhere.
            suspect = False
            for w,x,y in numeric_words:
                if not (t.bbox[0]<=x<t.bbox[2] and t.bbox[1]<=y<t.bbox[3]):
                    continue
                cell = next((c for c in t.cells if c[0]<=x<c[2] and c[1]<=y<c[3]),None)
                if cell and (w["x0"]<cell[0]-2 or w["x1"]>cell[2]+2):
                    suspect = True
                    break
            if suspect:
                grid = "> 표 검토 필요 · 숫자가 셀 경계에 걸칩니다. 원본에서 해당 열을 확인하세요.\n\n"+grid
            blocks.append((*t.bbox, grid))
            cells.extend(t.cells)
    # Only suppress characters represented in a real cell. Open outer borders
    # can otherwise cause complete columns to disappear from the result.
    def outside(c):
        if c.get("object_type") != "char":
            return False
        x, y = (c["x0"]+c["x1"])/2, (c["top"]+c["bottom"])/2
        return not any(a <= x < b and top <= y < bottom for a, top, b, bottom in cells)
    if cells:
        words = page.filter(outside).extract_words(extra_attrs=["size"], x_tolerance=2)
    from table_layout import infer_tables
    words, candidates = infer_tables(words, page.width, barriers=[y for b in blocks for y in (b[1],b[3])])
    if inferred_only and not candidates:
        return ""
    if candidates and any(re.search(r"\d",w["text"]) and (w["x0"] < -2 or w["x1"] > page.width+2)
                          for w in page.extract_words()):
        x,y,r,b,table = candidates[0]
        candidates[0]=(x,y,r,b,"> 표 검토 필요 · 페이지 밖에 기록된 숫자 좌표가 있습니다.\n\n"+table)
    blocks.extend(candidates)
    for w in words:
        blocks.append((w["x0"], w["top"], w["x1"], w["bottom"], w))
    return reading_order(blocks,page.width,typical)


def convert(path, max_pages=None, first=0, progress=None, recheck=False, full_ocr=False, paddle=False, assets=None, structure=True,
            cache_dir=None, report_path=None, stop=None):
    import time
    from quality import Checkpoints, InterruptedConversion, inspect_page, report
    started=time.monotonic()
    hits=0
    records=[]
    with ExitStack() as stack:
        cache=None
        if cache_dir and max_pages is None:
            cache=Checkpoints(cache_dir,path,assets,dict(paddle=paddle,structure=structure,
                                                       full_ocr=full_ocr,recheck=recheck))
            stack.callback(cache.close)
        document = pdfium.PdfDocument(path)
        stack.callback(document.close)
        pages = None
        titles = {}
        for mark in document.get_toc():
            dest = mark.get_dest()
            if dest and dest.get_index() is not None:
                titles[dest.get_index()] = mark.get_title()
        label = next((titles[k] for k in sorted(titles, reverse=True) if k <= first), "")
        ocr = KoreanOCR(stack)
        if paddle:
            from paddle_mode import Paddle, restore
            engine=None
        result, raw_preview, review = [], [], []
        end = min(len(document), first + max_pages) if max_pages is not None else len(document)
        for i in range(first, end):
            if stop is not None and stop.is_set():
                raise InterruptedConversion()
            if progress and (paddle or i == first or (i+1)%10 == 0):
                progress(f"{Path(path).name} · {i+1}/{len(document)}쪽")
            label = titles.get(i, label)
            cached=cache.read(i+1) if cache else None
            if cached:
                hits+=1
                result.append(cached['text'])
                records.append(cached['info'])
                if cached['info']['review']:review.append(str(i+1))
                continue
            if paddle and engine is None:engine=Paddle(stack)
            if pages is None:
                pages=stack.enter_context(pdfplumber.open(path)).pages
            page = document[i]
            textpage = page.get_textpage()
            raw = textpage.get_text_bounded().strip()
            textpage.close()
            heading = f"## {label + ' · ' if label else ''}PDF {i+1}쪽"
            if max_pages is not None:
                raw_preview.append(f"{heading}\n\n{raw}")
            short_layer=len(re.sub(r"\s","",raw))<20
            visual=None
            source=pages[i]
            try:
                source=pages[i].dedupe_chars(tolerance=0,extra_attrs=("fontname","size","x1","bottom"))
            except Exception:
                source=pages[i]
            try:
                broken = damaged(raw) or any("(cid:" in c["text"] for c in source.chars)
            except Exception:
                broken = damaged(raw)
            structured=""
            flagged=False
            img=None
            scan=structure and any(im["width"]*im["height"]>.18*source.width*source.height for im in source.images)
            if scan or paddle:
                scale=min(2.6,2900/max(page.get_size()))
                img=page.render(scale=scale).to_pil().convert("RGB")
            boxes=engine.infer(img) if paddle else None
            if scan:
                from structure import analyze,save_image
                try:
                    # Prefer the dedicated admissions layout over a generic grid.
                    if paddle and boxes:
                        from scan_forms import admissions
                        try:
                            structured=admissions(img,boxes)
                        except (ValueError,TypeError,IndexError):
                            structured=""
                    if structured:
                        flagged=True
                    else:
                        structured,flagged=analyze(source,img,ocr,boxes,engine if paddle else None,broken)
                except Exception as exc:
                    flagged=True
                    if progress:progress(f"{i+1}쪽 구조 분석 실패 · {exc}")
            if structured:
                body=structured
            elif paddle:
                body=restore(source,img,boxes,raw,broken,layout,engine)
            elif short_layer or broken:
                try:
                    from table_layout import spatial_ocr
                    try:
                        if full_ocr or (recheck and raw):
                            from ocr_review import read_visual
                            visual=read_visual(page,ocr)
                        from spread_ocr import spread_ocr
                        recognized = spread_ocr(page,ocr) or spatial_ocr(page,ocr,visual)
                    except (OSError,ValueError,AttributeError):
                        recognized = ocr.read(page)
                    body = ("> 한국어 OCR · 표와 숫자는 원문 대조 권장\n\n"+recognized if recognized else
                            "> OCR로 인식된 글자 없음\n\n"+raw)
                    if broken:
                        body="> OCR 재인식 · PDF 글꼴 문자 매핑 오류 감지\n\n"+body
                except Exception:
                    body = "> OCR 사용 불가 · 원문 이미지 확인 필요\n\n"+raw
            else:
                try:
                    scanned = any(im["width"]*im["height"] > .85*source.width*source.height for im in source.images)
                    if scanned and not source.lines and not source.rects:
                        from scan_tables import scan_layout
                        if "지원대학" in raw and "내신등급" in raw:
                            body = scan_layout(page, ocr) or layout(source) or raw
                        else:
                            body = layout(source, inferred_only=True) or scan_layout(page,ocr) or layout(source) or raw
                    else:
                        try:
                            inserts=embedded_scans(page,source,ocr)
                        except Exception:
                            inserts=[(0,0,0,0,"> OCR 삽입 이미지 대조 필요 · 이미지 인식 실패")]
                        body = layout(source, inserts=inserts) or raw
                except Exception:
                    body = "> 표 배치 복원 실패 · 추출된 원문 순서로 표시\n\n" + raw
            discrepancy=paddle and ("〔검토〕" in body or not boxes or any(b[5]<.80 for b in boxes))
            if not paddle and (full_ocr or recheck) and raw:
                try:
                    from ocr_review import compare_page
                    note,discrepancy=compare_page(page,source,ocr,visual,whole=full_ocr)
                except Exception:
                    note,discrepancy="> 재OCR 대조 필요 · 대조를 완료하지 못했습니다. 원본 이미지를 확인하세요.",True
                if note:
                    if short_layer:
                        body+="\n\n기존 PDF 텍스트층\n\n"+raw
                    body+="\n\n"+note
            if flagged:
                discrepancy=True
                body+="\n\n> 〔검토〕 "+("이미지에서 복원한 표·그래프의 항목과 수치를 확인하세요." if structured else "표·도형의 구조를 확정하지 못했습니다.")
                if assets:body+=save_image(img,assets,i+1)
            info=inspect_page(raw,body,boxes)
            if info['issues']:
                discrepancy=True
                body+="\n\n> 숫자·구조 검토 · "+" / ".join(info['issues'])
            pages[i].close()
            if discrepancy or any(tag in body for tag in ("> 표 검토 필요","> 한국어 OCR","> OCR","> 표 배치 복원 실패","〔원문 확인〕","〔행 위치 확인〕","〔셀 OCR〕","원문 표 대조 필요")):
                review.append(str(i+1))
            page.close()
            result.append(heading+"\n\n"+body)
            info.update(page=i+1,review=bool(review and review[-1]==str(i+1)))
            records.append(info)
            if cache and '일부 처리 실패' not in info['issues'] and 'OCR로 인식된 글자 없음' not in body and '이미지 인식 실패' not in body:
                cache.write(i+1,dict(text=result[-1],info=info),flagged)
        if report_path:report(report_path,records,hits,time.monotonic()-started)
        if hits and progress:progress(f"저장된 결과 {hits}쪽 재사용")
        if paddle:
            result.insert(0,"> PaddleOCR 한국어 · 전체 페이지 재인식 및 PDF 원문 결합 · 숫자와 표는 원본 확인 권장")
        if review:
            result.insert(0,"> 표·OCR 원문 대조 권장 (PDF 쪽번호) · "+", ".join(review))
        return "\n\n".join(raw_preview), "\n\n".join(result), Counter(), len(document)

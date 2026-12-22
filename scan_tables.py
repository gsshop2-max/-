"""Recover application and school-grade tables from searchable Korean scans."""
from dataclasses import dataclass
from bisect import bisect_right
import re

import numpy as np
from pypdfium2 import raw


@dataclass(eq=False)
class Run:
    x: float
    y: float
    end: float
    text: str


def runs_on_page(page):
    textpage = page.get_textpage()
    runs = []
    try:
        for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT], textpage=textpage):
            text = obj.extract().strip()
            if text:
                matrix = obj.get_matrix()
                runs.append(Run(matrix.e, page.get_height()-matrix.f, obj.get_bounds()[2], text))
    finally:
        textpage.close()
    return runs


def plain(runs):
    rows = []
    for run in sorted(runs, key=lambda r: (r.y, r.x)):
        if not rows or run.y - rows[-1][0].y > 3:
            rows.append([])
        rows[-1].append(run)
    return "\n".join(" ".join(r.text for r in sorted(row, key=lambda r: r.x)) for row in rows)


def scanned_prose(page, runs):
    # In a school record, a vertically centered activity label can be level
    # with the middle of a sentence in the wide right-hand cell.
    long_lines = [r for r in runs if len(r.text) >= 35 and .10*page.get_width() < r.x < .36*page.get_width()]
    if len(long_lines) < 5:
        return ""
    left = float(np.median([r.x for r in long_lines]))
    def side(r):
        return r.x < left-8 and r.end < left+5 and len(r.text) <= 12
    if not any(side(r) for r in runs):
        return plain(runs)
    scale = 1.4
    bitmap = np.asarray(page.render(scale=scale).to_pil().convert("L"))
    region = bitmap[:,round(left*scale):round(bitmap.shape[1]*.90)]
    ink = np.minimum.reduce([np.roll(region,k,axis=0) for k in (-1,0,1)])
    lines = np.flatnonzero((ink<200).mean(axis=1)>.78)
    boundaries = [float(np.mean(group))/scale for group in np.split(lines,np.where(np.diff(lines)>2)[0]+1) if len(group)]
    groups = {}
    for r in runs:
        groups.setdefault(bisect_right(boundaries,r.y-3),[]).append(r)
    text = []
    for _, group in sorted(groups.items()):
        labels = [r for r in group if side(r)]
        body = [r for r in group if not side(r)]
        if labels and sum(len(r.text)>=30 for r in body)>=3:
            text.extend([plain(labels), plain(body)])
        else:
            text.append(plain(group))
    return "\n\n".join(text)


def pipe_table(headers, rows):
    def line(cells):
        return "| " + " | ".join(str(c).replace("\\", "\\\\").replace("|", "\\|").replace("\n","<br>") for c in cells) + " |"
    return "\n".join([line(headers),line(["---"]*len(headers)),*(line(row) for row in rows)])


def image_bounds(profile, lo, hi, scale, fallback):
    a, b = max(0,round(lo*scale)), min(len(profile),round(hi*scale)+1)
    if b<=a or max(profile[a:b]) < 9:
        return fallback
    return (a+int(np.argmax(profile[a:b])))/scale


def trend_table(runs, top):
    section=[r for r in runs if r.y >= top and r.y < top+115]
    labels=sorted([r for r in section if re.sub(r"\s","",r.text) in
                  ("1학년","2학년","3학년1학기","3년전체")],key=lambda r:r.x)
    if len(labels)!=4 or max(r.y for r in labels)-min(r.y for r in labels)>9:
        return None
    year_y=max(r.y for r in labels)
    headers=sorted([r for r in section if year_y+1 < r.y < year_y+49 and
                    r.text.replace(" ","") in ("국영수","전과목")],key=lambda r:r.x)
    if len(headers)<4:
        return None
    end_headers=max(r.y for r in headers)
    numbers=[r for r in section if end_headers<r.y<end_headers+42 and
             re.fullmatch(r"[\d./~–()\-\s]+",r.text)]
    if not numbers:
        return None
    y=min(r.y for r in numbers)
    vals=sorted([r for r in numbers if r.y<y+7],key=lambda r:r.x)
    if len(vals)!=8 or (len(headers)==8 and any(abs(h.x-v.x)>36 for h,v in zip(headers,vals))):
        return None
    rows=[[label.text,vals[i*2].text,vals[i*2+1].text] for i,label in enumerate(labels)]
    for row in rows:
        for col in (1,2):
            if re.fullmatch(r"\\d{2,}",row[col]):
                row[col]+=" 〔원문 확인〕"
    return max(r.y for r in vals)+3,pipe_table(["학년별 성적추이","국영수사(과)","전과목"],rows)


def scan_layout(page, ocr):
    runs=runs_on_page(page)
    if not runs:
        return ""
    wanted=["지원대학","지원학과(부)","전형유형/세부전형명","내신등급","합/불","수능등급"]
    compact=lambda s:re.sub(r"\s","",s)
    lookup={compact(r.text):r for r in runs if r.y < page.get_height()*.35}
    heads=[lookup.get(h) for h in wanted]
    if not all(heads) or any(a.x>=b.x for a,b in zip(heads,heads[1:])):
        return scanned_prose(page, runs)
    header_y=heads[0].y
    next_section=[r.y for r in runs if compact(r.text)=="1학년" and r.y>header_y+30]
    if not next_section:
        next_section=[r.y for r in runs if r.y>header_y+30 and
                      (compact(r.text).startswith("1학년(") or compact(r.text)=="3년전체")]
    if not next_section:
        return plain(runs)
    year_y=min(next_section)
    scale=2.5
    image=page.render(scale=scale).to_pil().convert("L")
    ink=255-np.asarray(image)
    # Read long faint rules across the body. A small horizontal tolerance
    # follows slightly slanted vertical rules in photocopies.
    strip=ink[round((header_y+12)*scale):round((year_y-22)*scale)]
    if len(strip)<12:
        return plain(runs)
    blurred=np.maximum.reduce([np.roll(strip,i,axis=1) for i in (-2,-1,0,1,2)])
    vertical=np.percentile(blurred,20,axis=0)+.25*blurred.mean(axis=0)
    centers=[(r.x+min(r.end,r.x+len(r.text)*10))/2 for r in heads]
    borders=[image_bounds(vertical,a+.24*(b-a),b-.24*(b-a),scale,(a+b)/2)
             for a,b in zip(centers,centers[1:])]
    # Exam subject and grade share one printed heading.
    last=centers[-1]
    edge_exam=image_bounds(vertical,last+6,min(page.get_width()-10,last+35),scale,last+17)
    columns=[max(0,heads[0].x-29),*borders,edge_exam,min(page.get_width(),edge_exam+29)]
    body=[r for r in runs if header_y+11<r.y<year_y-9]
    campuses=sorted([r for r in body if r.x < borders[0]-1 and
                     re.search(r"대|과학기술원",r.text)],key=lambda r:r.y)
    grade_anchors=[r for r in body if centers[3]-50 < r.x < centers[3]+20 and
                   re.match(r"^\d+[.,]\d",r.text)]
    for r in grade_anchors:
        if not any(abs(r.y-c.y)<12 for c in campuses):
            campuses.append(r)
    campuses.sort(key=lambda r:r.y)
    anchors=[]
    for r in campuses:
        if not anchors or r.y-anchors[-1]>10:
            anchors.append(r.y)
    if not anchors:
        return plain(runs)
    horizontal=ink[:,round(columns[0]*scale):round(columns[-1]*scale)].mean(axis=1)
    # Boundaries between baselines are searched below the previous text
    # and above the ink of the next text, in image coordinates.
    ys=[header_y+9]
    for a,b in zip(anchors,anchors[1:]):
        midpoint=(a+b)/2-3
        ys.append(image_bounds(horizontal,a+2,b-8,scale,midpoint))
    end=image_bounds(horizontal,anchors[-1]+3,year_y-13,scale,(anchors[-1]+year_y)/2)
    ys.append(end)
    # PDF text is sometimes offset relative to the underlying raster. Use
    # intact seven-field rows as column references in the OCR coordinates.
    bands=[[] for _ in anchors]
    for r in body:
        i=min(range(len(anchors)),key=lambda n:abs(anchors[n]-r.y))
        if ys[0] < r.y < year_y-9:
            bands[i].append(r)
    intact={}
    for i,band in enumerate(bands):
        ordered=sorted(band,key=lambda r:r.x)
        if (len(ordered)==7 and re.search(r"대|기술원",ordered[0].text)
                and re.match(r"[0-9.-]",ordered[3].text)
                and len(ordered[4].text)<22 and len(ordered[6].text)<12):
            intact[i]=ordered
    text_columns=list(columns)
    if intact:
        # Use the gap between typical starting positions; allow long names
        # to start left of the column's typical centered entry.
        ref=np.median([[r.x for r in row] for row in intact.values()],axis=0)
        for j in range(1,7):
            text_columns[j]=ref[j-1]+.70*(ref[j]-ref[j-1])
    cells=[[[] for _ in range(7)] for _ in anchors]
    reread=set()
    for r in body:
        i=min(range(len(anchors)),key=lambda n:abs(anchors[n]-r.y))
        if i in intact:
            continue
        j=bisect_right(text_columns,r.x+1)-1
        if 0<j<4 and re.match(r"^(?:학생부|교과[/ (]|종합[/ (])",r.text):
            j=2
        if re.fullmatch(r"(?:최초|충원|추가)?(?:추합|합격|합|불합격|불|예비)(?:\d+|\([^)]*\))?",r.text):
            j=4
        if re.fullmatch(r"\d+[.,]\d+(?:\([^)]*\))?",r.text) and centers[2]<r.x<centers[4]:
            j=3
        if not(0<=i<len(cells) and 0<=j<7):
            continue
        # An intact department and admission name can be fused into one
        # searchable string. The admission prefix gives an unambiguous split.
        if j==1:
            match=re.search(r"(?<=.)(?=학생부(?:종합|교과)|종합/|교과/)",r.text)
            if match:
                cells[i][1].append(Run(r.x,r.y,columns[2],r.text[:match.start()].strip()))
                cells[i][2].append(Run(columns[2],r.y,r.end,r.text[match.start():].strip()))
                continue
        cells[i][j].append(r)
        # An OCR text object can combine adjacent textual cells. Extremely
        # stretched numeric glyphs still carry a complete scalar as one run.
        if j<6 and r.end>columns[j+1]+4 and not re.fullmatch(r"[\d.,/%~\s-]+",r.text):
            if r.end<columns[-1]+8 and len(r.text)>4:
                for k in range(j,7):
                    if k==j or columns[k]+4<r.end:
                        reread.add((i,k))
    grade_pattern=r"[\d.,/~%()\s가-힣A-Za-z+\-]+"
    rows=[]
    for i,row in enumerate(cells):
        if i in intact:
            rows.append([r.text for r in intact[i]])
            continue
        values=[]
        for j,group in enumerate(row):
            value=plain(group).replace("\n"," ")
            scalar = j in (3,6) and re.fullmatch(r"\d+(?:\.\d+)?(?:\([^)]*\))?",value)
            needs_split=(i,j) in reread and len(group)==1 and group[0].end>columns[j+1]+12
            if (needs_split and not scalar) or not value:
                # Re-read the actual raster cell, keeping uncertain cells explicit.
                box=(round((columns[j]+1)*scale),round((ys[i]+1)*scale),
                     round((columns[j+1]-1)*scale),round((ys[i+1]-1)*scale))
                if box[2]>box[0] and box[3]>box[1]:
                    tile=image.crop(box)
                    if np.mean(np.asarray(tile)<130)>.012:
                        try:
                            from PIL import ImageOps
                            result=ocr.read_image(ImageOps.expand(tile,border=13,fill=255))
                        except (OSError,ValueError,AttributeError):
                            result=""
                        value=(result.replace("\n"," ")+" 〔셀 OCR〕") if result else (value+" 〔원문 확인〕").strip()
                    elif (i,j) in reread:
                        value=""
            if j==3 and value and "〔" not in value and not re.fullmatch(grade_pattern,value):
                value+=" 〔원문 확인〕"
            values.append(value)
        rows.append(values)
    grade=trend_table(runs, year_y-4)
    before=plain([r for r in runs if r.y<header_y-9])
    method=next((r.text for r in runs if header_y < r.y <=header_y+13 and "반영" in r.text),"")
    labels=[*wanted[:3],wanted[3]+(" "+method if method else ""),wanted[4],"수능 과목","수능등급"]
    overlap = any(len(group[6])>1 and len(group[3])>1 and
                  all(re.fullmatch(r"[1-9]",r.text) for r in group[6]) for group in cells)
    pieces = [before]
    if overlap:
        pieces.append("> 텍스트층에서 서로 다른 등급이 같은 행에 겹칩니다. 내신·합불·수능은 원본 표에서 확인하세요.")
        rows = [row[:3]+["〔행 위치 확인〕"]*4 for row in rows]
    pieces.append(pipe_table(labels,rows))
    if grade:
        grade_end,table=grade
        pieces.extend([plain([r for r in runs if end+2<r.y<year_y-5]),table])
        end=grade_end
    if not grade:
        pieces.append("> 학년별 성적추이 · 원문 표 대조 필요")
    tail = [r for r in runs if r.y>end+2]
    pieces.append(scanned_prose(page, tail) or plain(tail))
    return "\n\n".join(p for p in pieces if p)


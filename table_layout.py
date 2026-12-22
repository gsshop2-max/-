"""Spatial checks for unruled numeric tables and rectangular scanned grids."""
from collections import Counter
from html import escape
from statistics import median
import re

import numpy as np
from PIL import ImageOps

REVIEW = "> 표 검토 필요 · "
NUM = re.compile(r"^(?:[₩$€£¥+\-−(]?\d[\d,.:/\-]*(?:[%％원명개건점배]|[)])?|[—–-])$")
def number(text):
    return bool(NUM.fullmatch(text.strip()))


def markdown(rows):
    def line(values):
        return "| " + " | ".join(escape(x,quote=False).replace("\\","\\\\").replace("|","\\|").replace("\n","<br>") for x in values) + " |"
    return "\n".join([line(rows[0]),line(["---"]*len(rows[0])),*(line(r) for r in rows[1:])])


def grouped_lines(words):
    lines=[]
    for w in sorted(words,key=lambda w:(w["top"],w["x0"])):
        if not lines or abs(w["top"]-lines[-1][0]["top"]) > .45*min(w["size"],lines[-1][0]["size"]):
            lines.append([])
        lines[-1].append(w)
    return [sorted(line,key=lambda w:w["x0"]) for line in lines]


def chunks(line):
    cells=[]
    for word in line:
        if not cells or word["x0"]-cells[-1][-1]["x1"] > max(5,.82*word["size"]):
            cells.append([])
        cells[-1].append(word)
    return [(c[0]["x0"],max(w["x1"] for w in c)," ".join(w["text"] for w in c)) for c in cells]


def infer_tables(words, width, barriers=()):
    """Return (remaining words, replacement blocks); never consume a subset of a row."""
    used=set()
    blocks=[]
    group=[]
    def finish():
        if len(group)<2:
            return
        columns=[c for _,c in group]
        counts=Counter(map(len,columns))
        n=counts.most_common(1)[0][0]
        numeric=sum(any(number(c[2]) for c in r) for r in columns)
        # Two prose columns may have matching baselines. Require quantitative
        # entries or, for review only, at least three short aligned text columns.
        short_text=(n>=3 and len(columns)>=3 and all(len(c[2])<=16 for r in columns for c in r))
        if not numeric and not short_text:
            return
        if n==2 and any(len(c[2])>32 for r in columns for c in r):
            return
        heights=[w["size"] for line,_ in group for w in line]
        tol=max(4,median(heights)*.85)
        # A cropped scan can lose one or more short headers. Retain an
        # explicit empty header only when its column is unambiguous.
        repaired=False
        if (len(columns)>=4 and len(columns[0])<n and all(len(r)==n for r in columns[1:])
                and not any(number(c[2]) for c in columns[0])):
            centers=[median((r[j][0]+r[j][1])/2 for r in columns[1:]) for j in range(n)]
            slots=[(x,x,"〔열 제목 확인〕") for x in centers]
            assigned=set()
            for c in columns[0]:
                mid=(c[0]+c[1])/2
                j=min(range(n),key=lambda k:abs(centers[k]-mid))
                if j in assigned or abs(centers[j]-mid)>tol*2:
                    break
                slots[j]=c
                assigned.add(j)
            else:
                columns[0]=slots
                repaired=True
        consistent=len(counts)==1 or repaired
        data_rows=columns[1:]
        if consistent:
            for j in range(n):
                # The header may be left-aligned over right-aligned numbers.
                left=[row[j][0] for row in data_rows]
                right=[row[j][1] for row in data_rows]
                if min(max(left)-min(left),max(right)-min(right))>tol:
                    consistent=False
                if j and max(r[j-1][1] for r in columns) >= min(r[j][0] for r in columns)-1:
                    consistent=False
        label_header=all(not number(c[2]) for c in columns[0])
        numeric_columns=({j for j in range(n) if all(number(row[j][2]) for row in data_rows)}
                         if consistent else set())
        values=[[c[2] for c in row] for row in columns]
        if consistent and short_text and not numeric and label_header:
            body=REVIEW+"정렬된 문구를 표로 추정했습니다. 첫 행과 열 구분을 확인하세요.\n\n"+markdown(values)
        elif consistent and numeric_columns and label_header and len(columns)>=3:
            body=markdown(values)
            if repaired:
                body=REVIEW+"일부 열 제목을 읽지 못했습니다. 원문에서 확인하세요.\n\n"+body
        else:
            body=REVIEW+"열 수, 정렬 또는 제목을 확정하기 어렵습니다. 아래는 원문 줄 순서입니다.\n\n"
            body+="\n".join("　".join(row) for row in values)
        flat=[w for line,_ in group for w in line]
        used.update(map(id,flat))
        blocks.append((min(w["x0"] for w in flat),min(w["top"] for w in flat),
                       max(w["x1"] for w in flat),max(w["bottom"] for w in flat),body))
    for line in grouped_lines(words):
        cells=chunks(line)
        if group:
            prev=group[-1][0]
            gap=line[0]["top"]-max(w["bottom"] for w in prev)
            if (gap>max(18,4*median(w["size"] for w in line)) or
                any(prev[0]["top"]<b<line[0]["top"] for b in barriers)):
                finish()
                group=[]
        if len(cells)>=2:
            group.append((line,cells))
        else:
            finish()
            group=[]
    finish()
    return [w for w in words if id(w) not in used],blocks


def intervals(mask):
    return np.flatnonzero(np.diff(np.r_[False,mask,False])).reshape(-1,2)


def raster_grids(im):
    # Require full-width horizontal rules and continuous vertical rules. A
    # broken grid is a review candidate; do not invent rectangular cells.
    ink=np.asarray(im.convert("L"))<170
    h,w=ink.shape
    families=[]
    for y,row in enumerate(ink):
        if row.sum()<w*.16:
            continue
        for a,b in intervals(row):
            if b-a<w*.16:continue
            family=next((f for f in reversed(families) if abs(f[0]-a)<=4 and abs(f[1]-b)<=4 and y-f[2][-1]<h*.18),None)
            if family is None:
                families.append((int(a),int(b),[y]))
            else:
                family[2].append(y)
    boxes=[]
    for a,b,lines in families:
        bands=np.split(np.asarray(lines),np.where(np.diff(lines)>3)[0]+1)
        ys=[int(np.median(band)) for band in bands]
        if not 3<=len(ys)<=150 or min(np.diff(ys))<7:
            continue
        lo=max(0,a-3)
        strip=ink[ys[0]:ys[-1]+1,lo:min(w,b+4)]
        cols=intervals(strip.mean(axis=0)>.94)
        xs=[lo+(l+r-1)//2 for l,r in cols]
        valid=(2<len(xs)<=35 and abs(xs[0]-a)<6 and abs(xs[-1]-b)<6
               and min(np.diff(xs))>=7 and (len(xs)-1)*(len(ys)-1)<=850)
        # Interior partial rules can denote merged cells.
        partial=(strip.mean(axis=0)>.32)&(strip.mean(axis=0)<.94)
        for x in xs:
            partial[max(0,x-lo-4):x-lo+5]=False
        if valid and not partial.any():
            boxes.append((xs,ys,True))
        else:
            boxes.append(([a,b],ys,False))
    return boxes


def spatial_ocr(page,ocr,visual=None):
    scale=min(2.6,2900/max(page.get_size()))
    if visual is None:
        im=page.render(scale=scale).to_pil()
        lines=ocr.read_boxes(im)
    else:
        im,lines=visual
    return image_ocr(im,lines,ocr)


def image_ocr(im,lines,ocr):
    words=[]
    for line in lines:
        for token in line:
            x,y,w,h,txt=token
            words.append(dict(x0=x,x1=x+w,top=y,bottom=y+h,size=max(h,1),text=txt))
    blocks=[]
    warned=False
    for xs,ys,valid in raster_grids(im):
        if not valid:
            if warned:
                continue
            warned=True
            blocks.append((xs[0],ys[0],xs[-1],ys[-1],REVIEW+"끊긴 선 또는 병합 셀이 있는 이미지 표입니다."))
            continue
        inside=[w for w in words if xs[0]<=.5*(w["x0"]+w["x1"])<=xs[-1] and ys[0]<=.5*(w["top"]+w["bottom"])<=ys[-1]]
        consumed=set(map(id,inside))
        words=[w for w in words if id(w) not in consumed]
        rows=[]
        for top,bottom in zip(ys,ys[1:]):
            row=[]
            for left,right in zip(xs,xs[1:]):
                assigned=[w for w in inside if left<=(w["x0"]+w["x1"])/2<right and top<=(w["top"]+w["bottom"])/2<bottom]
                value=" ".join(w["text"] for ln in grouped_lines(assigned) for w in ln)
                crossing=any(w["x0"]<left-2 or w["x1"]>right+2 or w["top"]<top-2 or w["bottom"]>bottom+2 for w in assigned)
                if not value or crossing:
                    tile=im.crop((left+3,top+3,right-2,bottom-2)).convert("L")
                    pixels=np.asarray(tile)<150
                    if pixels.sum()>10:
                        yy,xx=np.nonzero(pixels)
                        tight=tile.crop((int(xx.min()),int(yy.min()),int(xx.max())+1,int(yy.max())+1))
                        read=ocr.read_image(ImageOps.expand(tight,border=18,fill=255))
                        value=read.strip() or "〔원문 확인〕"
                row.append(value)
            rows.append(row)
        # A rectangular grid alone does not prove the first row is a header.
        if any(number(v) or not v or "〔" in v for v in rows[0]):
            rows.insert(0,[f"열 {j+1}" for j in range(len(xs)-1)])
        blocks.append((xs[0],ys[0],xs[-1],ys[-1],markdown(rows)))
    words, inferred=infer_tables(words,im.width,barriers=[b[1] for b in blocks])
    blocks.extend(inferred)
    if words:
        from document_layout import reading_order
        blocks.extend((w["x0"],w["top"],w["x1"],w["bottom"],w) for w in words)
        return reading_order(blocks,im.width,median(w["size"] for w in words))
    if not blocks:return ""
    return "\n\n".join(b[4] for b in sorted(blocks,key=lambda b:(b[1],b[0])))


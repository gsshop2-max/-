"""Reading order, Markdown paragraphs and scanned inserts for mixed documents."""
import re
from statistics import median
from table_layout import grouped_lines, chunks


def damaged(text):
    return bool(re.search(r"\(cid:\d+\)",text) or text.count("\ufffd")>=3 or
                len(re.findall(r"[\x00-\x08\x0e-\x1f]",text))>max(3,len(text)*.03))


def divide_columns(words,width,depth=0):
    """Find uninterrupted gutters, including asymmetric sidebars."""
    if len(words)<6 or depth>=2:
        return [words]
    spans=sorted((w["x0"],w["x1"]) for w in words)
    edge=spans[0][1]
    gaps=[]
    for start,end in spans[1:]:
        if start-edge>=max(10,width*.017):
            gaps.append((start-edge,(edge+start)/2))
        edge=max(edge,end)
    for _,cut in sorted(gaps,reverse=True):
        left=[w for w in words if w["x0"]<cut]
        right=[w for w in words if w["x0"]>=cut]
        a,b=grouped_lines(left),grouped_lines(right)
        if min(len(a),len(b))<2 or max(len(a),len(b))<4:
            continue
        if min(a[-1][0]["bottom"],b[-1][0]["bottom"])<=max(a[0][0]["top"],b[0][0]["top"]):
            continue
        # Protect aligned lists and tables. A text column has long lines.
        if max(sum(len(w["text"]) for w in line) for line in a+b)<14:
            continue
        if max(w["x1"] for w in left)-min(w["x0"] for w in left)<width*.18 and len(a)<len(b):
            labels=[]
            for ln in a:
                if not labels or ln[0]["top"]-labels[-1][-1]["bottom"]>ln[0]["size"]*1.5:
                    labels.append([])
                labels[-1].extend(ln)
            bands=[]
            rest=list(right)
            for i,tag in enumerate(labels):
                if i+1==len(labels):
                    bands.extend([tag,rest])
                else:
                    stop=labels[i+1][0]["top"]-tag[0]["size"]*.65
                    bands.extend([tag,[w for w in rest if w["top"]<stop]])
                    rest=[w for w in rest if w["top"]>=stop]
            return [band for band in bands if band]
        return divide_columns(left,width,depth+1)+divide_columns(right,width,depth+1)
    return [words]


def prose(words,typical):
    lines=grouped_lines(words)
    parts=[]
    previous=None
    for line in lines:
        text=" ".join(w["text"] for w in line).strip()
        if not text:
            continue
        size=median(w["size"] for w in line)
        heading=size>=max(typical*1.28,12) and len(text)<130
        bullet=bool(re.match(r"^[●○•▪■◆▶‣]\s*",text))
        if bullet:
            text=re.sub(r"^[●○•▪■◆▶‣]\s*","- ",text)
        if heading:
            text=("### " if size>=typical*1.65 else "#### ")+text
        if previous:
            gap=line[0]["top"]-previous
            if gap>typical*.68 or heading or parts[-1].startswith("#"):
                parts.append("")
        # Preserve angle-bracketed field names in Markdown viewers.
        text=re.sub(r"<([^<>\n]{1,60})>",r"&lt;\1&gt;",text)
        parts.append(text)
        previous=max(w["bottom"] for w in line)
    return "\n".join(parts)


def reading_order(blocks,width,typical):
    fixed=sorted([b for b in blocks if isinstance(b[4],str)],key=lambda b:(b[1],b[0]))
    words=[b[4] for b in blocks if not isinstance(b[4],str)]
    out=[]
    def write_band(band):
        lines=grouped_lines(band)
        run=[]
        def flush():
            if run:
                out.extend(prose(col,typical) for col in divide_columns(run,width))
                run.clear()
        for line in lines:
            if min(w["size"] for w in line)>typical*1.28 and len(chunks(line))==1:
                flush()
                out.append(prose(line,typical))
            else:
                run.extend(line)
        flush()
    for block in fixed:
        above=[w for w in words if w["top"]<block[1]-1]
        write_band(above)
        words=[w for w in words if w["top"]>=block[1]-1]
        out.append(block[4])
    write_band(words)
    return "\n\n".join(s for s in out if s)


def embedded_scans(page,source,ocr):
    """Read large image-only rectangles on otherwise searchable pages."""
    from table_layout import image_ocr
    from ocr_review import image_regions
    regions=image_regions(source)
    if not regions:
        return []
    words=source.extract_words()
    rendered=None
    inserts=[]
    for left,top,right,bottom in regions:
        if any(left < (w["x0"]+w["x1"])/2-source.bbox[0] < right and
               top < (w["top"]+w["bottom"])/2-source.bbox[1] < bottom for w in words):
            continue
        if rendered is None:
            scale=min(2.6,2900/max(page.get_size()))
            rendered=page.render(scale=scale).to_pil()
        area=rendered.crop(tuple(round(v*scale) for v in (left,top,right,bottom)))
        lines=ocr.read_boxes(area)
        if sum(len(t[-1]) for line in lines for t in line)<8:
            continue
        text=image_ocr(area,lines,ocr)
        if text:
            inserts.append((left,top,right,bottom,"> 한국어 OCR · 삽입 이미지의 글자와 표를 원문과 대조하세요.\n\n"+text))
    return inserts


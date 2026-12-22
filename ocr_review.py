"""Compare an embedded text layer with an independent local OCR of the visible pixels."""
from collections import defaultdict
from dataclasses import dataclass
from html import escape
import re
import unicodedata


@dataclass(frozen=True)
class Token:
    left: float
    top: float
    right: float
    bottom: float
    text: str

    @property
    def center(self):
        return (self.left+self.right)/2, (self.top+self.bottom)/2


def image_regions(page):
    # Clip to the displayed page. A photo must have overlapping text from
    # the existing PDF layer before it can yield a text comparison.
    x0,y0,x1,y1 = page.bbox
    regions=[]
    for im in page.images:
        left, top=max(x0,im["x0"]),max(y0,im["top"])
        right,bottom=min(x1,im["x1"]),min(y1,im["bottom"])
        if right>left and bottom>top and (right-left)*(bottom-top)>=.15*page.width*page.height:
            regions.append((left-x0,top-y0,right-x0,bottom-y0))
    return regions


def in_regions(t,regions):
    x,y=t.center
    return any(l<=x<=r and top<=y<=b for l,top,r,b in regions)


def native_words(page,regions):
    x0,y0,_,_=page.bbox
    tokens=[]
    for w in page.extract_words(x_tolerance=2,y_tolerance=2):
        t=Token(w["x0"]-x0,w["top"]-y0,w["x1"]-x0,w["bottom"]-y0,w["text"])
        if in_regions(t,regions) or any(l<=t.left<=r and top<=t.center[1]<=b for l,top,r,b in regions):
            tokens.append(t)
    return tokens


def overlap(a,b):
    height=min(a.bottom-a.top,b.bottom-b.top)
    width=min(a.right-a.left,b.right-b.left)
    if min(height,width)<=0:
        return False
    return (min(a.bottom,b.bottom)-max(a.top,b.top)>=height*.40 and
            min(a.right,b.right)-max(a.left,b.left)>=width*.35)


def sorted_text(tokens):
    # A component usually consists of one word and one or more OCR fragments
    # on the same baseline. Separate genuinely different rows before sorting x.
    lines=[]
    for token in sorted(tokens,key=lambda t:t.center[1]):
        if not lines or token.center[1]-lines[-1][0].center[1] > max(2,(token.bottom-token.top)*.52):
            lines.append([])
        lines[-1].append(token)
    return " ".join(t.text for line in lines for t in sorted(line,key=lambda t:t.left))


def normalized(text):
    return "".join(unicodedata.normalize("NFKC",text).split())


def compare_words(original, recognized, page_width, page_height):
    tokens=original+recognized
    n=len(original)
    roots=list(range(len(tokens)))
    def root(i):
        while i!=roots[i]:
            roots[i]=roots[roots[i]]
            i=roots[i]
        return i
    def bins(t):
        return range(int(t.top//20),int(t.bottom//20)+1)
    buckets=defaultdict(list)
    for j,t in enumerate(recognized,n):
        for band in bins(t):
            buckets[band].append(j)
    for i,t in enumerate(original):
        for j in {j for b in bins(t) for j in buckets[b]}:
            if overlap(t,tokens[j]):
                roots[root(j)]=root(i)
    groups=defaultdict(lambda:([],[]))
    for i,t in enumerate(tokens):
        groups[root(i)][int(i>=n)].append(t)
    diffs=[]
    for old,new in groups.values():
        a,b=sorted_text(old),sorted_text(new)
        if normalized(a)==normalized(b):
            continue
        pos=min(old or new,key=lambda t:(t.top,t.left))
        x,y=pos.center
        diffs.append((y,x,a,b))
    if not diffs:
        return "> 재OCR 대조 · 비교한 이미지 영역에서 숫자·문구 차이가 검출되지 않았습니다.",False
    rows=["| 위치 (왼쪽·위에서) | PDF 텍스트층 | 이미지 재OCR |",
          "|---|---|---|"]
    def cell(s):
        return escape(s,quote=False).replace("\\","\\\\").replace("|","\\|") if s else "〔대응값 없음〕"
    for y,x,a,b in sorted(diffs):
        rows.append(f"| 가로 {100*x/page_width:.0f}% · 세로 {100*y/page_height:.0f}% | {cell(a)} | {cell(b)} |")
    intro=(f"> 재OCR 대조 필요 · {len(diffs)}곳에서 읽힌 값 또는 위치가 다릅니다. "
           "아래 두 값은 판독 후보입니다. 원본 PDF 이미지에서 확인하세요.")
    return intro+"\n\n"+"\n".join(rows),True


def read_visual(page,ocr):
    scale=min(2.6,2900/max(page.get_size()))
    image=page.render(scale=scale).to_pil()
    return image,ocr.read_boxes(image)


def compare_page(page,plumber_page,ocr,visual=None,whole=False):
    regions=[(0,0,*page.get_size())] if whole else image_regions(plumber_page)
    if not regions:return "",False
    original=native_words(plumber_page,regions)
    if not original:
        if whole:
            image,lines=visual if visual is not None else read_visual(page,ocr)
            text="\n".join(" ".join(t[-1] for t in line) for line in lines)
            return "> 재OCR 대조 필요 · 기존 글자 좌표를 찾을 수 없습니다.\n\n"+text,True
        return "",False
    regions=[box for box in regions if any(in_regions(t,[box]) or
             (box[0]<=t.left<=box[2] and box[1]<=t.center[1]<=box[3]) for t in original)]
    image,lines=visual if visual is not None else read_visual(page,ocr)
    width,height=page.get_size()
    sx,sy=width/image.width,height/image.height
    recognized=[Token(x*sx,y*sy,(x+w)*sx,(y+h)*sy,text)
                for line in lines for x,y,w,h,text in line if text.strip()]
    recognized=[t for t in recognized if in_regions(t,regions)]
    if not recognized:
        return "> 재OCR 대조 필요 · 이미지 영역에서 글자를 다시 인식하지 못했습니다.",True
    return compare_words(original,recognized,width,height)


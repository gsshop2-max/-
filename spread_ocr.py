"""Local OCR for scanned spreads with a clear gutter and ruled evaluation tables."""
import re
import numpy as np
from collections import Counter
from table_layout import intervals, markdown, grouped_lines


def horizontal_rules(gray):
    ink = gray < 205
    width = gray.shape[1]
    candidates = np.flatnonzero(ink.mean(axis=1) > .48)
    for group in np.split(candidates, np.where(np.diff(candidates)>2)[0]+1):
        if not len(group) or len(group)>10:
            continue
        y = int(np.median(group))
        start,end = max(intervals(ink[group].any(axis=0)), key=lambda pair:pair[1]-pair[0])
        if end-start > .48*width:
            yield int(start),y,int(end)


def grids(gray):
    rules=list(horizontal_rules(gray))
    i=0
    while i+3<len(rules):
        left,top,right=rules[i]
        matches=[]
        for k in range(i+1,len(rules)):
            a,y,b=rules[k]
            if abs(b-right)>6 or a<left-6 or y-top>gray.shape[0]*.8:
                break
            if y-top<25:
                continue
            if abs(a-left)>6:
                continue
            profile=(gray[top+3:y-3,left+8:right-8]<210).mean(axis=0)
            divisions=[left+8+int((lo+hi)//2) for lo,hi in intervals(profile>.94)]
            if len(divisions)!=2 or min(np.diff([left,*divisions,right]))<38:
                break
            if k>=i+3 and all(min(abs(x-v) for v in (left,*divisions))<=6 for x,_,_ in rules[i:k+1]):
                matches.append((k,[left,*divisions,right]))
        if not matches:
            i+=1
            continue
        k,xs=matches[-1]
        yield xs,rules[i:k+1]
        i=k+1


def weight(text):
    found=re.findall(r"(?<!\d)(\d{1,3})\s*[%％]",text)
    return int(found[0]) if len(found)==1 and int(found[0])<=100 else None


def read_label(tile,ocr):
    readings=[]
    for scale in (1,1.5,.85,.7):
        im=tile.resize((round(tile.width*scale),round(tile.height*scale)))
        text=ocr.read_image(im).strip()
        if text:
            readings.append(text)

    if not readings:
        return "〔원문 확인〕",None
    values=[weight(t) for t in readings]
    best=max(readings,key=lambda t:(weight(t) is not None,len(re.findall("[가-힣]",t))))
    best=re.sub(r"^[0-9Oo]\s*\n","",best)
    value=weight(best)
    if value is None or values.count(value)<2 or any(v!=value for v in values if v is not None):
        return best+" 〔원문 확인〕",None
    # Rank the label independently of the percentage. An OCR pass with a
    # legible label may itself have lost the percent sign.
    names=[re.sub(r"\s*[\(（]\s*[\d%％.°/ ]+\s*[\)）]\s*$","",re.sub(r"^[0-9Oo]\s*\n","",t)) for t in readings]
    names=[n for n in names if re.fullmatch(r"[가-힣()\s·]+",n)]
    if names:
        counts=Counter("".join(n.split()) for n in names)
        name=max(names,key=lambda n:(n.endswith("역량"),counts["".join(n.split())],len(n.strip())))
        best=name.strip()+"\n("+str(value)+"%)"
    return best,value


def render_grid(image,ocr,xs,rules):
    def crop(j,first,last):
        return image.crop((xs[j]+4,rules[first][1]+4,xs[j+1]-4,rules[last][1]-4))
    header=[ocr.read_image(crop(j,0,1)).replace("\n"," ") for j in range(3)]
    if not any(key in "".join(header).replace(" ","") for key in ("평가요소","반영비율","세부항목","평가항목","평가지표")):
        return ""
    rows=[]
    group_weights=[]
    issues=[]
    starts=[i for i,(x,_,_) in enumerate(rules) if i and abs(x-xs[0])<=6]
    if not starts or starts[0]!=1:
        return ""
    for first,last in zip(starts,starts[1:]):
        label,percent=read_label(crop(0,first,last),ocr)
        group_weights.append(percent)
        sub=[]
        for i in range(first,last):
            name,w=read_label(crop(1,i,i+1),ocr)
            sub.append(w)
            detail=ocr.read_image(crop(2,i,i+1)).strip() or "〔원문 확인〕"
            rows.append([label,name,detail])
        if percent is None or None in sub or sum(sub)!=percent:
            issues.append(f"{first}번째 세부항목부터 상위 비율과 세부 합계 확인 필요")
    if None in group_weights or sum(group_weights)!=100:
        issues.append("평가요소 합계 확인 필요")
    note=("> 표 검토 필요 · "+", ".join(issues)) if issues else "> 평가요소 합계 100% · 각 세부항목 합계 일치"
    return note+"\n\n"+markdown([header]+rows)


def read_half(image,ocr):
    gray=np.asarray(image.convert("L"))
    tables=[]
    for xs,rules in grids(gray):
        if min(np.diff([r[1] for r in rules]))<20:
            continue
        text=render_grid(image,ocr,xs,rules)
        if text:
            tables.append((xs[0],rules[0][1],xs[-1],rules[-1][1],text))
    words=[]
    for line in ocr.read_boxes(image):
        for x,y,w,h,txt in line:
            if not any(a<=x+w/2<=b and top<=y+h/2<=bottom for a,top,b,bottom,_ in tables):
                words.append(dict(x0=x,x1=x+w,top=y,bottom=y+h,size=max(h,1),text=txt))
    blocks=[(top,"\n"+text+"\n") for _,top,_,_,text in tables]
    for ln in grouped_lines(words):
        blocks.append((ln[0]["top"]," ".join(w["text"] for w in ln)))
    return "\n".join(text for _,text in sorted(blocks))


def spread_ocr(page,ocr):
    width,height=page.get_size()
    if width/height<1.25:
        return ""
    scale=min(4000/width,3000/height)
    image=page.render(scale=scale).to_pil()
    w,h=image.size
    gray=np.asarray(image.convert("L"))
    coverage=(gray[round(.10*h):round(.90*h)]<185).mean(axis=0)
    clear=intervals(coverage<.006)
    if not any(a<w*.49 and b>w*.51 for a,b in clear):
        return ""
    if min(coverage[:w//2].mean(),coverage[w//2:].mean())<.008:
        return ""
    sides=[]
    for name,l,r in (("왼쪽",0,w//2),("오른쪽",w//2,w)):
        side=read_half(image.crop((l,0,r,h)),ocr)
        if not side.strip():
            return ""
        sides.append(f"### {name} 지면\n\n"+side)
    return "\n\n".join(sides)



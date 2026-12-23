import cv2
import numpy as np
from html import escape
from pathlib import Path
from urllib.parse import quote
import re
from paddle_mode import rows_text
from table_layout import markdown
cv2.setNumThreads(1)

def strokes(gray):
    masks=[]
    for axis in (0,1):
        def op(a,kind,w,h):
            return cv2.morphologyEx(a,kind,np.ones((h,w) if not axis else (w,h),np.uint8))
        dark=op(gray,cv2.MORPH_BLACKHAT,1,13)
        ink=(dark>23).astype('uint8')
        mask=op(op(ink,cv2.MORPH_CLOSE,4,1),cv2.MORPH_OPEN,78,1)
        masks.append(cv2.dilate(mask,np.ones((5,5),np.uint8)))
    return masks
def centers(mask,axis,n):
    indices=np.where(mask.sum(axis=axis)>n)[0]
    return [int(np.mean(s)) for s in np.split(indices,np.where(np.diff(indices)>5)[0]+1) if len(s)]
def grids(gray):
    h,v=strokes(gray)
    contours,_=cv2.findContours(h|v,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    for c in contours:
        x,y,w,t=cv2.boundingRect(c)
        if w<gray.shape[1]*.28 or t<85:continue
        xs=[x+k for k in centers(v[y:y+t,x:x+w],0,max(45,t*.06))]
        ys=[y+k for k in centers(h[y:y+t,x:x+w],1,max(85,w*.32))]
        if not (3<=len(xs)<=24 and 3<=len(ys)<=60):continue
        if xs[-1]-xs[0]<gray.shape[1]*.26 or min(np.diff(ys))<17:continue
        if len(xs)*len(ys)>520:continue
        # Require outer rules and at least three long crossbars.
        if min(v[ys[0]:ys[-1],max(0,k-4):k+5].max(1).mean() for k in (xs[0],xs[-1]))<.70:continue
        if sum(h[max(0,k-4):k+5,xs[0]:xs[-1]].max(0).mean()>.82 for k in ys)<3:continue
        yield xs,ys,h,v

def cells_for(gray,xs,ys,h,v):
    # Recover short separators that only occur in a single narrow header.
    extra=[]
    for a,b in zip(ys,ys[1:]):
        if not 32<b-a<84:continue
        strip=gray[a+4:b-4,xs[0]:xs[-1]]
        ink=cv2.morphologyEx(strip,cv2.MORPH_BLACKHAT,np.ones((1,13),'uint8'))>23
        for dx in centers(ink.astype('uint8'),0,len(strip)*.88):
            x=dx+xs[0]
            if min(abs(x-k) for k in xs+extra)>30 and strip[:,max(0,dx-2):dx+3].min(1).mean()>50:
                extra.append(x)
            v[a:b,x]=1
    xs=sorted(xs+extra)
    if len(xs)>28 or min(np.diff(xs))<16:return []
    cols=len(xs)-1
    slots={(i,j) for i in range(len(ys)-1) for j in range(cols)}
    result=[]
    while slots:
        i,j=min(slots)
        todo=[(i,j)]
        group=set()
        while todo:
            r,c=todo.pop()
            if (r,c) not in slots:continue
            slots.remove((r,c));group.add((r,c))
            l,u=xs[c]+5,xs[c+1]-5
            t,b=ys[r]+5,ys[r+1]-5
            for k in (0,1):
                x,y=xs[c+k],ys[r+k]
                if v[t:b,max(0,x-4):x+5].max(1).mean()<.52:todo.append((r,c+2*k-1))
                if h[max(0,y-4):y+5,l:u].max(0).mean()<.52:todo.append((r+2*k-1,c))
        end=max(r for r,c in group)+1
        right=max(c for r,c in group)+1
        if group!={(r,c) for r in range(i,end) for c in range(j,right)}:return []
        result.append((i,j,end-i,right-j,(xs[j],ys[i],xs[right],ys[end])))
    return result

def inside(t,rect):
    x,y,w,h=t[:4];l,a,r,b=rect
    return l<=x+w/2<r and a<=y+h/2<b

def scanned_words(page,img):
    sx,sy=img.width/page.width,img.height/page.height
    return [(w['x0']*sx,w['top']*sy,(w['x1']-w['x0'])*sx,(w['bottom']-w['top'])*sy,w['text'],1)
            for w in page.extract_words(x_tolerance=2,y_tolerance=2)]

def table_text(cells,tokens,img,ocr,engine,native):
    rows={}
    merged=False
    for i,j,n,m,rect in cells:
        l,t,r,b=rect
        words=[w for w in tokens if inside(w,rect)]
        text=' '.join(rows_text(words))
        crossed=any(w[0]<l-5 or w[0]+w[2]>r+5 for w in words)
        existing=[w for w in native if inside(w,rect)]
        short=' '.join(rows_text(existing))
        agree=bool(text and re.sub(r'\s','',text)==re.sub(r'\s','',short))
        if agree:text=short
        if not agree and (crossed or not text or (not engine and (i>0 or len(text)>18))):
            tile=img.crop((l+4,t+4,r-4,b-4))
            ink=np.asarray(tile.convert('L'))<140
            if ink.sum()>30 and ink.mean()<.48:
                try:
                    from PIL import ImageOps
                    tile=ImageOps.expand(tile,border=24,fill='white')
                    candidate=' '.join(rows_text(engine.infer(tile))) if engine else ocr.read_image(tile).replace('\n',' ')
                    if not engine and not candidate and max(tile.size)<620:
                        candidate=ocr.read_image(tile.resize((tile.width*2,tile.height*2))).replace('\n',' ')
                    if candidate.strip() and (crossed or len(candidate)>=.65*len(text)):text=candidate.strip()
                except Exception:
                    if not text:text='〔검토〕'
        if short and len(short)<19 and all(w[0]>=l-2 and w[0]+w[2]<=r+2 for w in existing):
            if len(short)>=len(text)*.72 and (j==0 or i==0 or len(short)==len(text)):text=short
        if n*m>1:merged=True
        rows.setdefault(i,[]).append((n,m,text))
    if not merged:
        values=[[s for _,_,s in row] for row in rows.values()]
        if not all(values[0]) or len(values[0])==2 and len(values)>2 and len(values[0][1])>20:
            values.insert(0,['항목','내용'] if len(values[0])==2 else ['열 '+str(i+1) for i in range(len(values[0]))])
        return markdown(values)
    out=['<table>']
    for row in rows.values():
        out.append('<tr>')
        for n,m,s in row:
            attrs=(f' rowspan="{n}"' if n>1 else '')+(f' colspan="{m}"' if m>1 else '')
            out.append(f'<td{attrs}>{escape(s)}</td>')
        out.append('</tr>')
    return '\n'.join(out+['</table>'])

def rings(gray):
    mask=(cv2.GaussianBlur(gray,(9,9),0)<246).astype('uint8')
    candidates=[]
    for contour in cv2.findContours(mask,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h=cv2.boundingRect(contour)
        if w<gray.shape[1]*.08 or not .93<w/h<1.07:continue
        if not .70<cv2.contourArea(contour)/(w*h)<.84:continue
        candidates.append((x+w/2,y+h/2,(w+h)/4))
    for x,y,r in candidates:
        if r<gray.shape[1]*.11:continue
        if any(abs(x-u)+abs(y-v)<r*.09 and .25<q/r<.76 for u,v,q in candidates):
            yield round(x),round(y),round(r)

def chart(gray,im,cx,cy,r,words,boxes,ocr):
    # Match grayscale legend swatches to label backgrounds. Reject ambiguous
    # matches unless angular coverage agrees with the printed percentages.
    rect=(max(0,cx-r-5),max(0,cy-r-5),cx+r+5,cy+r+5)
    l,t,_,_=rect
    tokens=list(boxes or [])
    if not boxes:
        try:
            for line in ocr.read_boxes(im.crop(rect)):
                tokens.extend((l+x,t+y,w,h,s,1) for x,y,w,h,s in line)
        except Exception:pass
    if not boxes:
        for pad in (6,10,3):
            ext=(cx-r-pad+3,cy-r-pad,cx+r+pad-1,cy+r+pad+2)
            if min(ext)<0:continue
            try:
                for line in ocr.read_boxes(im.crop(ext)):
                    for x,y,w,h,s in line:
                        a,b=x+ext[0],y+ext[1]
                        if not any(abs(a+w/2-j-u/2)<24 and abs(b+h/2-k-v/2)<24 for j,k,u,v,_,_ in tokens):
                            tokens.append((a,b,w,h,s,1))
            except Exception:pass
    data=[]
    for x,y,w,h,s,_ in tokens:
        if not inside((x,y,w,h),rect):continue
        match=re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*(?:%|％|0/0)',s.strip())
        if not match:continue
        a,b=round(x+w/2),round(y+h/2)
        if not .39*r<np.hypot(a-cx,b-cy)<.98*r:continue
        data.append((float(np.median(gray[b-17:b+18,a-17:a+18])),float(match[1].replace(',','.'))))
    if len(data)<2 or abs(sum(q for _,q in data)-100)>.6:return None
    from paddle_mode import lines_of
    labels=[]
    for line in lines_of([w for w in words if cx+r<w[0]<cx+2.9*r and abs(w[1]+w[3]/2-cy)<r]):
        label=' '.join(w[4] for w in line).lstrip('■□●▪ ').strip()
        if not label:continue
        labels.append((line,label))
    if len(labels)!=len(data):return None
    start=min(w[0] for line,_ in labels for w in line if w[4].strip('■□●▪ '))
    swatches=[]
    for line,label in labels:
        y=int(np.median([w[1]+w[3]/2 for w in line]))
        strip=gray[y-6:y+7,int(start)-39:int(start)-5]
        if not strip.size:return None
        swatches.append((float(np.percentile(strip,36)),label))
    tones=sorted(data)
    if min(np.diff([c for c,_ in tones]))<12 or min(np.diff(sorted(c for c,_ in swatches)))<10:return None
    ang=np.linspace(0,2*np.pi,720,endpoint=False)
    samples=np.array([gray[(cy+r*k*np.sin(ang)).astype(int),(cx+r*k*np.cos(ang)).astype(int)] for k in (.58,.64,.72,.78,.86,.91)])
    levels=np.percentile(samples,65,axis=0)
    nearest=np.argmin(abs(levels[:,None]-np.array([c for c,_ in tones])),axis=1)
    mapping={}
    for idx,((shade,val),(legend,label)) in enumerate(zip(tones,sorted(swatches))):
        if abs(shade-legend)>23 or abs((nearest==idx).mean()*100-val)>4:return None
        mapping[label]=f'{val:g}%'
    if len(mapping)!=len(data):return None
    return markdown([['범례','비율']]+[[s,mapping[s]] for _,s in swatches])

def outer_grid(xs,ys,h,v):
    """Recover a large enclosing table independently of rules inside figures."""
    left,right=xs[0],xs[-1]
    top,bottom=ys[0],ys[-1]
    xx=[x for x in xs if v[top:bottom,max(0,x-4):x+5].max(1).mean()>.9]
    yy=[y for y in ys if h[max(0,y-4):y+5,left:right].max(0).mean()>.9]
    if len(xx)<3 or len(yy)<3 or (xx[0],yy[0],xx[-1],yy[-1])!=(left,top,right,bottom):
        return []
    if min(np.diff(xx))<32 or min(np.diff(yy))<22:return []
    return [(i,j,1,1,(l,t,r,b)) for i,(t,b) in enumerate(zip(yy,yy[1:]))
            for j,(l,r) in enumerate(zip(xx,xx[1:]))]


def analyze(source,img,ocr,boxes=None,engine=None,broken=False):
    gray=np.asarray(img.convert('L'))
    grids_found=list(grids(gray))
    circles=list(rings(gray))
    if not grids_found and not circles:return '',False
    words=[] if broken else scanned_words(source,img)
    native=list(words)
    if boxes is None and (len(words)<15 or broken):
        boxes=[(*t,1) for line in ocr.read_boxes(img) for t in line]
    if boxes is not None:
        # Add missing rows and cells without copying duplicated PDF answers.
        for x,y,w,h,s,score in boxes:
            if any(abs(y+h/2-b-d/2)<max(h,d)*.52 and min(a+c,x+w)>max(a,x) for a,b,c,d,_,_ in words):continue
            words.append((x,y,w,h,s,score))
    blocks=[]
    fresh=boxes or []
    for xs,ys,h,v in grids_found:
        rect=(xs[0],ys[0],xs[-1],ys[-1])
        cells=cells_for(gray,xs,ys,h,v)
        fallback=len(cells)<4
        if fallback:cells=outer_grid(xs,ys,h,v)
        if len(cells)<4:continue
        tokens=boxes if boxes is not None else words
        if not engine and not boxes:
            try:
                fresh=fresh or [(*t,1) for line in ocr.read_boxes(img) for t in line]
                if fresh:
                    tokens=[t for t in fresh if t[1]>ys[1] or not any(inside(w,rect) and w[1]<ys[1] for w in words)]
                    tokens.extend(w for w in words if w[1]<ys[1] and inside(w,rect))
            except Exception:pass
        out=table_text(cells,tokens,img,ocr,engine,native)
        if fallback:out="> 〔검토〕 외곽선 기준 복원 · 내부 그림과 세부 셀은 원본 확인\n\n"+out
        blocks.append((rect,out))
    for x,y,r in circles:
        result=chart(gray,img,x,y,r,words,boxes,ocr)
        if result and not blocks:
            # Keep text below the chart. The legend is included in the table.
            blocks.append(((0,y-r-6,img.width,y+r+6),result))
    if not blocks:return '',True
    events=[(rect[1],value) for rect,value in blocks]
    def represented(w):
        if any(inside(w,rect) for rect,_ in blocks):return True
        # Some hidden text layers extend far beyond the rightmost grid line.
        # Keep nearby marginalia if an independent word was seen there.
        if fresh and any(inside(w,(x-125,t,x2+125,b)) for (x,t,x2,b),_ in blocks):
            return not any(abs(t[1]-w[1])<36 and abs(t[0]-w[0])<125 and
                           not any(inside(t,rect) for rect,_ in blocks) for t in fresh)
        return False
    outside=[w for w in words if not represented(w)]
    from paddle_mode import lines_of
    for line in lines_of(outside):
        events.append((line[0][1],' '.join(t[4] for t in line)))
    body='\n\n'.join(s for _,s in sorted(events))
    from collections import Counter
    pattern=r'\d+(?:[.,]\d+)?\s*[%％]'
    def rates(s):
        return Counter(re.sub(r'\s','',v) for v in re.findall(pattern,s))
    missing=rates(' '.join(w[4] for w in native))-rates(body)
    if missing:
        body+='\n\n> 〔검토〕 복원본에서 찾지 못한 PDF 텍스트층 비율 후보 · '+', '.join(missing.elements())
    return remove_echoes(body),True

def save_image(img,folder,number):
    folder=Path(folder)
    folder.mkdir(exist_ok=True,parents=True)
    target=folder/f'page-{number:04d}.png'
    img.save(target,compress_level=2)
    return f'\n\n![PDF {number}쪽 원본]({quote(folder.name)}/{target.name})'

def remove_echoes(body):
    """Suppress isolated fragments repeated after a wide scanned table."""
    import re
    def compact(s):
        return re.sub(r'\s+', '', s)
    parts=body.split('\n\n')
    for index,block in enumerate(parts):
        if not (block.startswith('| ') or block.startswith('<table>')):continue
        if len(block)<150:continue
        content=compact(block)
        end=index+1
        while end<len(parts):
            word=compact(parts[end])
            if not (2<=len(word)<=10 and word in content):break
            end+=1
        if end-index>=4 and any(re.search('[가-힣]',s) for s in parts[index+1:end]):
            for k in range(index+1,end):
                parts[k]=''
    return '\n\n'.join(part for part in parts if part)

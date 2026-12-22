"""Read a searchable scan using its raster rules and the original word coordinates."""
from bisect import bisect_right
from statistics import median
from difflib import SequenceMatcher
import re
from unicodedata import normalize
from scan_tables import pipe_table

def joined(words):
    lines=[]
    for x,y,s in sorted(words,key=lambda v:v[1]):
        if not lines or y-lines[-1][0][1]>7:
            lines.append([])
        lines[-1].append((x,y,s))
    return '\n'.join(' '.join(t for _,_,t in sorted(line)) for line in lines)

def ruled(source,img,boxes):
    if not any(i['width']*i['height']>.84*source.width*source.height for i in source.images):
        return
    try:
        import cv2
        import numpy as np
    except ImportError:
        return
    w,h=img.size
    g=np.asarray(img.convert('L'))
    def segments(mask,length):
        opened=cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((1,length),np.uint8))
        return [(int(a),int(a+c),int(b+d//2)) for a,b,c,d in cv2.connectedComponentsWithStats(opened)[2][1:,:4]
                if c>=length and d<.007*w]
    ink=(g<216).astype('uint8')
    # Quick rejection before angle estimation on pages of ordinary prose.
    if len(segments(cv2.dilate(ink,np.ones((5,1),np.uint8)),int(.2*w)))<2:
        return
    lines=cv2.HoughLinesP(ink,1,np.pi/900,100,minLineLength=int(w*.32),maxLineGap=7)
    if lines is None:
        return
    slope=median([(b-y)/(i-x) for x,y,i,b in lines[:,0] if i-x>w*.32 and abs(b-y)<.03*w] or [0])
    m=cv2.getRotationMatrix2D((w/2,h/2),np.degrees(np.arctan(slope)),1.)
    if slope:
        ink=(cv2.warpAffine(g,m,(w,h),borderValue=255)<216).astype('uint8')
    H=segments(ink,int(.20*w))
    H=[(a,b,y) for a,b,y in H if not any(q-p>b-a+.08*w and abs(z-y)<.014*h for p,q,z in H)]
    V=segments(ink.T,int(.18*w))
    if not V or len(H)<2:
        return
    def transform(x,y):
        return (m[0,0]*x+m[0,1]*y+m[0,2],m[1,0]*x+m[1,1]*y+m[1,2])
    words=[(*transform((b['x0']+b['x1'])*.5*w/source.width,(b['top']+b['bottom'])*.5*h/source.height),b['text'])
           for b in source.extract_words(x_tolerance=2)]
    blocks=[]
    tolerance=.018*w
    # A table is bounded by full-width rules and at least one long inner divider.
    regions=[]
    for top,bot,x in sorted(V):
        near=[(a,b,y) for a,b,y in H if a+.044*w<x<b-.044*w and b-a>.45*w]
        if not near:
            continue
        l,r,t=min(near,key=lambda s:abs(s[2]-top))
        ll,rr,u=min(near,key=lambda s:abs(s[2]-bot))
        if max(abs(top-t),abs(bot-u),abs(l-ll),abs(r-rr))>tolerance or u-t<.14*h:
            continue
        if any(t<b and a<u for a,b in regions):
            continue
        regions.append((t,u))
        cols=sorted({c for start,end,c in V if start<t+tolerance and end>u-tolerance and l+tolerance<c<r-tolerance})
        xs=[l,*cols,r]
        if min(np.diff(xs))<.04*w:
            return
        edges=[]
        nested=segments(ink.T,int(.05*w))
        subcolumns=[]
        for left,right in zip(xs,xs[1:]):
            # Partial horizontal lines split only columns they actually cross.
            marks=[t]
            for a,b,y in sorted(H,key=lambda s:s[2]):
                if not marks[-1]+.011*h<y<u-.011*h or b<=right-.13*(right-left):
                    continue
                sub=next(((p,q,c) for p,q,c in nested if left+.15*(right-left)<c<right-.15*(right-left)
                          and abs(a-c)<.01*w and p<y<q),None)
                if a<left+.13*(right-left) or sub:
                    marks.append(y)
                    if sub and sub not in subcolumns:
                        subcolumns.append(sub)
            edges.append(marks+[u])
        grid=sorted(set(y for marks in edges for y in marks))
        if len(grid)<3 and len(cols)==1 and not any(abs(x-l)<tolerance for a,b,x in V):
            continue
        if min(np.diff(grid))<.009*h:
            return
        inside=[v for v in words if t<=v[1]<u and l-5<=v[0]<=r+5]
        if not inside or any(t<=y<u and not l-5<=x<=r+5 for x,y,s in words):
            return
        by_cell={}
        parent={}
        for x,y,s in inside:
            j=max(0,min(len(cols),bisect_right(cols,x)))
            start=edges[j][bisect_right(edges[j],y)-1]
            sub=next(((p,q,c) for p,q,c in subcolumns if p<y<q and xs[j]<x<c<xs[j+1]),None)
            if sub:
                for a,b in zip(edges[j],edges[j][1:]):
                    if sub[0]<(a+b)/2<sub[1]:
                        parent.setdefault((j,a),[]).append((x,y,s))
            else:
                by_cell.setdefault((j,start),[]).append((x,y,s))
        rows=[]
        for y in grid[:-1]:
            row=[]
            for j,marks in enumerate(edges):
                start=marks[bisect_right(marks,y)-1]
                value=joined(by_cell.get((j,start),[]))
                if (j,start) in parent:
                    value=joined(parent[j,start]).replace('\n','')+' / '+value
                row.append(value)
            rows.append(row)
        if any(not any(row) for row in rows) or any(not any(col) for col in zip(*rows)):
            return
        # Preserve full-width heading bands rather than assigning them to one column.
        pre=[]
        if len(rows)>1 and sum(bool(v) for v in rows[0])==1 and all(y in e for y in grid[:2] for e in edges):
            pre.append('#### '+''.join(rows.pop(0)))
        if not rows:
            return
        if len(rows)>1 and all(rows[0]) and all(grid[len(pre)+1] in e for e in edges) and all(len(v)<32 for v in rows[0]):
            header=rows.pop(0)
        else:
            header=['항목']+['내용' if len(cols)==1 else '항목 '+str(i+1) for i in range(1,len(xs)-1)]
        blocks.append((t,u,'\n\n'.join(pre+[pipe_table(header,rows)])))
    if not blocks:
        return
    parts=[]
    pos=-1
    for t,u,block in sorted(blocks):
        parts.extend([joined([v for v in words if pos<=v[1]<t]),block])
        pos=u
    parts.append(joined([v for v in words if v[1]>=pos]))
    # Preserve extra OCR lines absent from the searchable layer.
    extra=[]
    variants=[]
    def key(s):
        return re.sub(r'[^가-힣a-z0-9]', '',normalize('NFKC',s).lower())
    for x,y,a,b,s,c in boxes:
        cx,cy=transform(x+a/2,y+b/2)
        near=[p for p in words if abs(p[1]-cy)<b*.48 and abs(p[0]-cx)<a*.5+3]
        if c>.65 and len(s)>1 and not near and not any(abs(wy-cy)<b*.6 and abs(wx-cx)<a*.55+8 for wx,wy,_ in words):
            extra.append((cx,cy,s))
        if c<.9 or not near or not any(t<cy<u for t,u,_ in blocks):
            continue
        native=' '.join(v for _,_,v in sorted(near))
        k,j=key(native),key(s)
        if k==j or not k or not j:
            continue
        # Never silently replace an existing number or a proper noun.
        digit=k.isdigit() and j.isdigit()
        if digit or (min(len(k),len(j))>=2 and SequenceMatcher(None,k,j).ratio()>=.62):
            variants.append((cy,cx,native,s))
    if extra:
        parts.append('#### OCR 추가 판독 〔검토〕\n\n'+joined(extra))
    if variants:
        pairs=list(dict.fromkeys((a,b) for _,_,a,b in sorted(variants)))
        parts.append('#### 판독 차이 〔검토〕\n\n'+pipe_table(['PDF 글자 정보','이미지 재판독 후보'],pairs))
    parts.append('> 〔검토〕 스캔 표 복원 · 병합된 항목은 각 행에 반복될 수 있습니다.')
    return '\n\n'.join(s for s in parts if s)

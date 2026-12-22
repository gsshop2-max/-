"""Position-based recovery for Korean admission forms and searchable ruled scans."""
from statistics import median
import re
from scan_tables import pipe_table

def compact(s):
    return re.sub(r'\s+', '', s)

def cell(items):
    return ''.join(v for x,y,v in sorted(items,key=lambda r:(r[1],r[0])))

def admissions(img,boxes):
    # Use the printed headings, not a fixed page size or a fixed university list.
    w,h=img.size
    data=[((x+a/2)/w,(y+b/2)/h,s.strip()) for x,y,a,b,s,c in boxes]
    upper=''.join(compact(s) for x,y,s in data if y<.23)
    if not all(k in upper for k in ('지원대학','내신등급','수능등급','지원학과')):
        return
    def find(label,low=0):
        return next(((x,y) for x,y,s in sorted(data,key=lambda r:r[1])
                     if compact(s).startswith(label) and y>low),None)
    yrs=[find(k,.2) for k in ('1학년','2학년','3학년1학기','3년전체')]
    attendance=find('출결상황',.35)
    record=find('학교생활기록부',.32)
    if not all(yrs) or not attendance or not record or not all(a[0]<b[0] for a,b in zip(yrs,yrs[1:])):
        return
    x0,y0=find('지원대학')
    first=median(y for x,y in yrs)
    if not .23<first<.54 or max(abs(y-first) for x,y in yrs)>.015:
        return
    major,typ,grade,exam=[find(s) for s in ('지원학과','전형유형','내신등급','수능등급')]
    if not all((major,typ,grade,exam)) or not x0<major[0]<typ[0]<grade[0]<exam[0]:
        return
    # Anchor each row on a school and its corresponding GPA, never on a wrapped major.
    top=[r for r in data if y0+.018<r[1]<first-.012]
    anchors=sorted([y for x,y,t in top if abs(x-x0)<.04])
    if not 2<=len(anchors)<=10 or any(b-a<.018 for a,b in zip(anchors,anchors[1:])):
        return
    num=r'[1-9](?:\.\d{1,3})?'
    marks=[(x,y) for x,y,s in top if abs(x-grade[0])<.055 and re.fullmatch(num,s)]
    if len(marks)!=len(anchors):
        return
    slope=median((y-min(anchors,key=lambda a:abs(a-y)))/(x-x0) for x,y in marks)
    if abs(slope)>.038:
        return
    centers=[x0,major[0],typ[0],grade[0],(grade[0]+2*exam[0])/3]
    testx=sorted(x for x,y,s in top if x>exam[0] and re.fullmatch('[1-9]',s))
    if len(testx)!=len(anchors):
        return
    centers.extend([exam[0]-(median(testx)-exam[0])*.47,median(testx)])
    rows=[[[] for _ in centers] for a in anchors]
    for x,y,s in top:
        j=min(range(len(centers)),key=lambda j:abs(x-centers[j]))
        adj=y-slope*(x-x0)
        i=min(range(len(anchors)),key=lambda i:abs(adj-anchors[i]))
        if abs(adj-anchors[i])>.022 or abs(x-centers[j])>.078:
            return
        rows[i][j].append((x,y,s))
    changes=[]
    def correct(s,terms):
        for old,new in terms.items():
            if old in s:
                changes.append(old+' → '+new)
                s=s.replace(old,new)
        return s
    output=[]
    for row in rows:
        if not all(row) or any(len(row[j])!=1 for j in (0,3,6)):
            return
        r=list(map(cell,row))
        if not re.fullmatch(num,r[3]) or not re.fullmatch('[1-9]',r[6]) or not re.search('합|불|예비|대기',r[4]):
            return
        # Corrections are confined to their field and reported. Never alter scores or decisions.
        if r[0]=='승실대학교':
            r[0]=correct(r[0],{'승실대학교':'숭실대학교'})
        r[2]=correct(r[2],{'학애부종합':'학생부종합'})
        r[5]=correct(r[5],{'회법과작문':'화법과작문'})
        for j in (2,5):
            if r[j].count('(')==r[j].count(')')+1:
                r[j]+=')'
                changes.append('닫는 괄호 보완')
        if len(row[5])==2 and '(' not in r[5] and row[5][0][2] in ('국어','수학'):
            r[5]=row[5][0][2]+' ('+row[5][1][2]+')'
        output.append(r)
    title=next((s for x,y,s in data if y<y0-.02 and '수시모집' in compact(s)),'학생별 지원 분석')
    title=re.sub(r'수시모집\s*학생별\s*지원\s*분석','수시모집 학생별 지원 분석',title)
    result=['### '+title,
            pipe_table(['지원대학','지원학과(부)','전형유형/세부전형명','내신등급','합/불','수능 과목','수능등급'],output)]
    middle=[r for r in data if first+.017<r[1]<record[1]-.02]
    vals=sorted((x,y,s) for x,y,s in middle if re.fullmatch(num,s))
    if len(vals)!=8 or max(y for x,y,s in vals)-min(y for x,y,s in vals)>.015:
        return
    if any(abs((vals[2*i][0]+vals[2*i+1][0])/2-yrs[i][0])>.024 for i in range(4)):
        return
    labels=['1학년','2학년','3학년 1학기','3년 전체']
    result.append(pipe_table(['학년별 성적추이','국영수사(과)','전과목'],
                     [[labels[i],vals[2*i][2],vals[2*i+1][2]] for i in range(4)]))
    cy=median(y for x,y,s in vals)
    courses=[r for r in middle if r[1]>cy+.012]
    a,b=find('일반',cy),find('진로',cy)
    if not a or not b or b[1]<=a[1] or b[1]>record[1]:
        return
    divider=(a[1]+b[1])/2
    # Both the split and the single-line forms of the category headings occur.
    if any(s=='선택' and abs(x-a[0])<.015 and a[1]<y<b[1] for x,y,s in courses):
        divider+=(b[1]-a[1])*.16
    choices=[[[] for _ in yrs[:3]] for _ in range(2)]
    for x,y,s in courses:
        if x< (a[0]+yrs[0][0])/2:
            continue
        j=min(range(4),key=lambda i:abs(yrs[i][0]-x))
        if j==3 or abs(x-yrs[j][0])>.084:
            return
        choices[int(y>divider)][j].append((x,y,s))
    result.append(pipe_table(['지원 학과 관련 과목',*labels[:3]],
        [[name,*map(cell,row)] for name,row in zip(('일반선택','진로선택'),choices)]))
    hits=sorted((x,s) for x,y,s in data if x>attendance[0]+.07 and abs(y-attendance[1])<.009)
    if len(hits)!=3:
        return
    result.extend(['### 학교생활기록부 주요 내용',pipe_table(['구분',*labels[:3]],[['출결상황',*[s for x,s in hits]]])])
    lower=[r for r in data if r[1]>attendance[1]+.011]
    # Locate the left margin of the narrative from the actual long text boxes.
    starts=[x/w for x,y,p,q,s,c in boxes if y/h>attendance[1]+.01 and p/w>.44 and len(s)>22]
    if len(starts)<3:
        return
    margin=median(starts)-.008
    side=[r for r in lower if r[0]<margin]
    narrative=[r for r in lower if r[0]>=margin]
    if not narrative or not side:
        return
    left=min(r[0] for r in side)
    headings=[cell([r for r in side if (r[0]-left<.04)==f]) for f in (True,False)]
    headings[1]=correct(headings[1],{'자을활동':'자율활동'})
    result.append('#### '+' · '.join(filter(None,headings)))
    paragraphs=[]
    for x,y,t in sorted(narrative,key=lambda r:r[1]):
        if y>.89 and ('자료집' in t or re.search(r'[·•]\s*\d+$',t)):
            result.append('> '+t)
            continue
        if re.match(r'^[\[【]?\s*[123]학년',t) or not paragraphs:
            paragraphs.append([])
        paragraphs[-1].append(t)
    footer=result.pop() if result[-1].startswith('> ') else ''
    for lines in paragraphs:
        text=re.sub(r'^\[([123]학년)\s+',r'[\1] ',' '.join(lines))
        text=correct(text,{'시물레이션':'시뮬레이션','프로적트':'프로젝트','청럼':'청렴','끔끔히':'꼼꼼히'})
        if re.search('LSTM|인공지능|머신러닝',text):
            text=correct(text,{'답 러닝':'딥 러닝','답러닝':'딥러닝'})
        result.append(text)
    if footer:
        result.append(footer)
    result.append('> 〔검토〕 스캔 표 복원 · 성적과 합격 여부는 원문 대조 권장'+
                  ('\n> \n> OCR 용어 보정 · '+', '.join(dict.fromkeys(changes)) if changes else ''))
    return '\n\n'.join(result)

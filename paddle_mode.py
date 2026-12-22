from pathlib import Path
import sys,subprocess,json,tempfile,os,re


class Paddle:
    def __init__(self,stack):
        home=Path(sys.executable if getattr(sys,'frozen',False) else __file__).resolve().parent
        if not (home/'paddle_worker.py').exists() and home.name=='dist': home=home.parent
        exe=home/'.paddle'/'Scripts'/'python.exe'
        if not exe.exists():raise RuntimeError('PaddleOCR 설치가 필요합니다. 4_PaddleOCR_설치.bat을 먼저 실행하세요.')
        self.tmp=Path(stack.enter_context(tempfile.TemporaryDirectory()))/'page.png'
        log=stack.enter_context((home/'PaddleOCR.log').open('ab'))
        self.proc=stack.enter_context(subprocess.Popen([str(exe),'-u',str(home/'paddle_worker.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW))
        stack.callback(self.proc.stdin.close)
        self.wait(b'READY')
    def wait(self,tag):
        while line:=self.proc.stdout.readline():
            if line.startswith(tag):return line[len(tag):]
            if line.startswith(b'ERROR '):raise RuntimeError(line.decode(errors='replace'))
        raise RuntimeError('PaddleOCR가 종료되었습니다. PaddleOCR.log를 확인하세요.')
    def infer(self,img):
        img.convert('RGB').save(self.tmp)
        self.proc.stdin.write(json.dumps(str(self.tmp)).encode()+b'\n')
        self.proc.stdin.flush()
        return json.loads(self.wait(b'OCR '))

def lines_of(boxes):
    lines=[]
    for x,y,w,h,text,conf in sorted(boxes,key=lambda b:b[1]+b[3]/2):
        if lines:
            a,b,c,d,*_=lines[-1][0]
            if abs(y+h/2-b-d/2)<.48*max(h,d):
                lines[-1].append([x,y,w,h,text,conf])
                continue
        lines.append([[x,y,w,h,text,conf]])
    return [sorted(line) for line in lines]

def compact(s):
    return re.sub(r'\s','',s)

def rows_text(boxes):
    return [' '.join(t[4] for t in line) for line in lines_of(boxes)]

def restore(source,img,boxes,raw,broken,layout,engine):
    rows=lines_of(boxes)
    if not rows:
        return '> 〔검토〕 PaddleOCR 인식 글자 없음\n\n'+raw
    try:
        if broken or len(compact(raw))<20:
            from scan_forms import admissions
            structured=admissions(img,boxes)
        else:
            from ruled_scans import ruled
            structured=ruled(source,img,boxes)
        if structured:
            return structured
    except Exception as error:
        # Unsupported layouts must not abort a multi-page conversion.
        import logging
        logging.getLogger(__name__).warning('Page layout fallback: %s',error)
    if broken or len(compact(raw))<20:
        from table_layout import image_ocr
        class Cells:
            def read_image(self,im):
                return '\n'.join(rows_text(engine.infer(im)))
        lines=[[b[:5] for b in line] for line in rows]
        return '> 〔검토〕 이미지 OCR\n\n'+(image_ocr(img,lines,Cells()) or '\n\n'.join(rows_text(boxes)))
    sx,sy=img.width/source.width,img.height/source.height
    native=source.extract_text_lines(return_chars=False)
    base=[((t['top']+t['bottom'])*sy/2,t['x0']*sx,t['x1']*sx,t['text']) for t in native]
    extra=[]
    conflicts=[]
    for line in rows:
        y=sum(t[1]+t[3]/2 for t in line)/len(line)
        h=max(t[3] for t in line)
        near=[b for b in base if abs(b[0]-y)<max(.52*h,4*sy)]
        new=[]
        for x,top,w,height,s,conf in line:
            match=[b for b in near if min(b[2],x+w)-max(b[1],x)>.25*min(b[2]-b[1],w)]
            if match:
                orig=min(match,key=lambda b:abs(b[0]-y))[3]
                if '%' in s and '%' not in orig and re.search(r'\d\s*%',s):
                    conflicts.append(s)
                continue
            if conf<.60 and len(s)<3:continue
            new.append((x,s))
        if new:
            extra.append((y,new))
    def txt(items):
        return ' '.join(s for x,s in items)
    def key(s):
        return compact(s).strip('·:|• ')
    labels={'전형명','지원학과','면접방법','지원대학','모집단위','전형유형','면접유형','면접시간','면접인원'}
    form=any(key(s) in labels for _,r in extra for _,s in r) or (
        any(key(s) in ('질문','답변') for _,r in extra for _,s in r) and len(base)>2)
    if not form:
        try: original=layout(source) or raw
        except Exception: original=raw
        body=original
        additions=[txt(r) for _,r in extra if len(compact(txt(r)))>1 and compact(txt(r)) not in compact(original)]
        if additions:body+='\n\n### OCR 추가 판독 〔검토〕\n\n'+'\n\n'.join(additions)
    else:
        events=[(y,False,[(x,s)]) for y,x,_,s in base]+[(y,True,r) for y,r in extra]
        parts=[]
        table=False
        for y,ocr,r in sorted(events):
            if ocr:
                r=[(x,s) for x,s in r if not (x<img.width*.22 and key(s) in ('질문','및','답변','질문및답변'))]
                if not r:continue
            s=txt(r).strip()
            if not s or re.fullmatch(r'[◂▸◀▶ ]+',s):continue
            if ocr and y<img.height*.08 and s.startswith('*') and s.endswith('*'):
                s='### '+s.strip('* ')
            if ocr and key(s)=='기타' and r[0][0]<img.width*.22:
                parts.append('\n### '+s)
                continue
            if ocr and len(r)>1 and key(r[0][1]) in labels:
                if not table:parts.append('\n| 항목 | 내용 |\n| --- | --- |')
                parts.append('| '+key(r[0][1])+' | '+txt(r[1:]).replace('|',r'\|')+' |')
                table=True
                continue
            if table:parts.append('')
            table=False
            if ocr and len(parts)>0 and parts[-1].endswith('**\n') and len(compact(s))<5 and r[0][0]>img.width*.22:
                parts[-1]=parts[-1][:-3]+' '+s+'**\n'
                continue
            if ocr and .09*img.height<y<.92*img.height and len(compact(s))>=4:
                parts.append('\n**'+s+'**\n')
            else:parts.append(s)
        body=re.sub(r'\n{3,}', '\n\n', '\n'.join(parts))
    if conflicts:body+='\n\n> 〔검토〕 % 기호가 원문 텍스트와 다릅니다. OCR 후보 · '+' / '.join(conflicts)
    return body


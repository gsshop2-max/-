"""CPU inference for official PaddleOCR PP-OCRv5 detection and Korean recognition."""
import os,sys,json
from pathlib import Path
os.environ.setdefault('OMP_NUM_THREADS','3')
import cv2
import numpy as np
import yaml
from paddle import inference
cv2.setNumThreads(1)
root=Path(__file__).resolve().parent/'models'

def model(name):
    path=Path(name+'_infer')
    cfg=inference.Config(str(path/'inference.json'),str(path/'inference.pdiparams'))
    cfg.disable_gpu()
    cfg.disable_glog_info()
    cfg.set_cpu_math_library_num_threads(3)
    cfg.enable_mkldnn()
    cfg.set_mkldnn_cache_capacity(8)
    pred=inference.create_predictor(cfg)
    def run(x):
        t=pred.get_input_handle(pred.get_input_names()[0])
        t.reshape(list(x.shape))
        t.copy_from_cpu(np.ascontiguousarray(x,dtype='float32'))
        pred.run()
        return pred.get_output_handle(pred.get_output_names()[0]).copy_to_cpu()
    return run

class Engine:
    def __init__(self):
        from contextlib import chdir
        with chdir(root):
            self.detect=model('PP-OCRv5_mobile_det')
        name='korean_PP-OCRv5_mobile_rec'
        with chdir(root): self.rec=model(name)
        data=yaml.safe_load((root/(name+'_infer')/'inference.yml').read_text(encoding='utf8'))
        self.chars=['']+data['PostProcess']['character_dict']+[' ']

    def __call__(self,img):
        h,w=img.shape[:2]
        ratio=min(1536/max(h,w),2)
        W,H=[max(32,round(k*ratio/32)*32) for k in (w,h)]
        x=cv2.resize(img,(W,H)).astype('float32')/255
        x=(x-[.485,.456,.406])/[.229,.224,.225]
        score=self.detect(x.transpose(2,0,1)[None])[0,0]
        contours,_=cv2.findContours((score>.3).astype('uint8'),cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
        boxes=[]
        for cnt in contours:
            a,b,c,d=cv2.boundingRect(cnt)
            if min(c,d)<3:continue
            roi=score[b:b+d,a:a+c]
            mask=cv2.fillPoly(np.zeros(roi.shape,'uint8'),[cnt-[a,b]],1)
            if cv2.mean(roi,mask=mask)[0]<.54:continue
            pad=1.5*cv2.contourArea(cnt)/max(1,cv2.arcLength(cnt,True))
            l,t=max(0,int((a-pad)*w/W)),max(0,int((b-pad)*h/H))
            r,u=min(w,round((a+c+pad)*w/W)),min(h,round((b+d+pad)*h/H))
            boxes.append((l,t,r-l,u-t))
        out=[]
        boxes.sort(key=lambda z:z[2]/z[3])
        for start in range(0,len(boxes),6):
            batch=boxes[start:start+6]
            widths=[min(3200,max(8,round(48*c/d))) for a,b,c,d in batch]
            arr=np.zeros((len(batch),3,48,max(320,max(widths))),np.float32)
            for i,((a,b,c,d),n) in enumerate(zip(batch,widths)):
                crop=cv2.resize(img[b:b+d,a:a+c],(n,48))
                arr[i,:,:,:n]=crop.transpose(2,0,1)/127.5-1
            preds=self.rec(arr)
            for box,p in zip(batch,preds):
                ids=p.argmax(1)
                keep=(ids!=0)&np.r_[True,ids[1:]!=ids[:-1]]
                if not keep.any():continue
                txt=''.join(self.chars[k] for k in ids[keep]).strip()
                conf=float(p.max(1)[keep].mean())
                if txt and conf>=.48:out.append([*box,txt,round(conf,3)])
        return out

if __name__=='__main__':
    engine=Engine()
    print('READY',flush=True)
    for line in sys.stdin.buffer:
        try:
            img=cv2.imdecode(np.fromfile(json.loads(line),np.uint8),1)
            print('OCR '+json.dumps(engine(img)),flush=True)
        except Exception as exc:
            print('ERROR '+ascii(str(exc)),flush=True)




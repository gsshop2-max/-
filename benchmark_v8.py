"""Local reproducible regression check; only uses PDF files explicitly supplied."""
import argparse
import json
import re
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from guide_markdown import convert
from quality import rates


def read_pages(text):
    pieces = re.split(r'(?m)^## (?:.*? · )?PDF (\d+)쪽\r?$', text)
    return {int(n): body for n, body in zip(pieces[1::2], pieces[2::2])}


def metrics(text):
    pages = read_pages(text)
    return {
        'pages':len(pages),
        'empty':[n for n,s in pages.items() if not s.strip()],
        'tables':[n for n,s in pages.items() if '<table>' in s or re.search(r'(?m)^\| .* \|$',s)],
        'review':[n for n,s in pages.items() if '〔검토〕' in s or '> 표 검토 필요' in s],
        'percentages':{str(n):dict(rates('\n'.join(line for line in s.splitlines()
                       if not line.startswith(('>','!['))))) for n,s in pages.items() if '%' in s},
    }


def compare(old, current):
    before, after = read_pages(old), read_pages(current)
    def main(text):
        return '\n'.join(line for line in text.splitlines() if not line.startswith(('>','![')))
    return {'missing_pages':sorted(before.keys()-after.keys()),
            'shorter_than_70_percent':[n for n,s in before.items() if n in after and
                len(main(after[n]).strip())<.7*len(main(s).strip())],
            'missing_rates':{str(n):dict(rates(main(s))-rates(main(after[n]))) for n,s in before.items()
                if n in after and rates(main(s))-rates(main(after[n]))}}


def benchmark(path, paddle=False):
    with TemporaryDirectory() as tmp:
        results=[]
        durations=[]
        for _ in range(2):
            start=time.monotonic()
            _, body, _, total=convert(path,paddle=paddle,cache_dir=tmp,assets=Path(tmp)/'images')
            durations.append(round(time.monotonic()-start,3))
            results.append(body)
        report=metrics(results[0])
        report.update(seconds=durations,identical=results[0]==results[1],
                      all_pages=list(read_pages(results[0]))==list(range(1,total+1)))
        return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='PDF 변환 속도 및 결과 비교')
    parser.add_argument('files',nargs='+',type=Path)
    parser.add_argument('--paddle',action='store_true')
    parser.add_argument('--compare',action='store_true',help='이전·현재 Markdown 두 개를 비교합니다.')
    args=parser.parse_args()
    if args.compare:
        if len(args.files)!=2:parser.error('Markdown 파일 두 개가 필요합니다.')
        report=compare(*(f.read_text(encoding='utf-8-sig') for f in args.files))
        print(json.dumps(report,ensure_ascii=False,indent=2))
        sys.exit(int(bool(report['missing_pages'] or report['missing_rates'])))
    ok=True
    for path in args.files:
        report=benchmark(path,args.paddle)
        print(path.name,json.dumps(report,ensure_ascii=False),flush=True)
        ok &= report['identical'] and report['all_pages'] and not report['empty']
    sys.exit(int(not ok))

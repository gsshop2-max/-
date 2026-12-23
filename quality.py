"""Local PDF checkpoints and conservative numeric checks for Markdown."""
import hashlib
from html import unescape
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

CACHE_VERSION = '8.0.1'


class InterruptedConversion(Exception):
    pass


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


class Checkpoints:
    """Only completed pages are committed. Missing or changed assets invalidate a hit."""
    def __init__(self, folder, path, assets, modes):
        home = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
        if home.name == 'dist' and not (home / 'models').exists():
            home = home.parent
        key = [CACHE_VERSION, digest(path), str(Path(assets).resolve()) if assets else '', modes]
        if modes['paddle']:
            key.extend(digest(f) for f in sorted((home / 'models').glob('*/inference.*')))
        name = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(folder / (name + '.sqlite3'), timeout=15)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute('CREATE TABLE IF NOT EXISTS pages (n INTEGER PRIMARY KEY, data TEXT, image TEXT)')
        self.assets = Path(assets) if assets else None

    def image(self, n):
        return self.assets / f'page-{n:04d}.png'

    def read(self, n):
        row = self.db.execute('SELECT data,image FROM pages WHERE n=?', (n,)).fetchone()
        if not row:
            return
        try:
            if row[1] and digest(self.image(n)) != row[1]:
                return
            data = json.loads(row[0])
            if isinstance(data, dict) and isinstance(data.get('text'), str):
                if 'info' in data and (not isinstance(data['info'],dict) or
                                       data['info'].get('page')!=n or not {'review','rates','tables','issues'}.issubset(data['info'])):
                    return
                return data
        except (ValueError, OSError):
            return

    def write(self, n, record, has_image):
        checksum = digest(self.image(n)) if has_image and self.assets else ''
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO pages VALUES (?,?,?)',
                            (n, json.dumps(record, ensure_ascii=False), checksum))

    def close(self):
        self.db.close()


def rates(text):
    return Counter(re.sub(r'\s+', '', x).replace('％', '%') for x in
                   re.findall(r'\d+(?:[.,]\d+)?[ \t]*[%％]', text))


def check_table(rows):
    """Check explicit totals only. Never assume an unlabelled column totals 100."""
    if len(rows) < 2 or not rows[0] or len(set(map(len, rows))) != 1:
        return []
    issues = []
    header = rows[0]
    if len(rows) >= 4 and re.sub(r'\s', '', rows[-1][0]) in ('총계', '합계', '전체', '계'):
        for j, label in enumerate(header[1:], 1):
            values = [re.sub(r'[\s,]', '', row[j]) for row in rows[1:]]
            if any(re.fullmatch(r'\d+(?:\.\d+)?(?:%|％|명)?', x) is None for x in values):
                continue
            if len({re.sub(r'[\d.]', '', x).replace('％', '%') for x in values}) != 1:
                continue
            if not (re.search('비율|비중|인원|모집|점수|배점|인수|건수', label)
                    or values[-1].endswith(('%', '명', '％'))):
                continue
            nums = [float(x.rstrip('%명％')) for x in values]
            if abs(sum(nums[:-1])-nums[-1]) > .05:
                issues.append(f'{label} 열 합산값 {sum(nums[:-1]):g}, 표기 합계 {values[-1]}')
    for j,label in enumerate(header):
        for row in rows[1:]:
            value = re.sub(r'\s','', row[j])
            if re.search('비율|비중|반영률|퍼센트|[%％]', label) and re.fullmatch(r'\d{1,3}96', value):
                issues.append(f'{label} 열의 {value} · % 오인식 가능')
            if '등급' in label and re.fullmatch(r'\d+(?:\.\d+)?',value) and not 1 <= float(value) <= 9:
                issues.append(f'{label} 열의 {value} · 등급 범위 확인')
    return issues


def inspect_page(raw, body, boxes=None):
    main = body.split('> 재OCR')[0].split('기존 PDF 텍스트층')[0]
    main = '\n'.join(t for t in main.splitlines() if not t.startswith(('> ', '![')))
    old, new = rates(raw), rates(main)
    issues = []
    if old - new:
        issues.append('본문에서 누락된 PDF 비율 후보 ' + ', '.join((old-new).elements()))
    if new - old:
        issues.append('PDF 글자층에 없는 비율 ' + ', '.join((new-old).elements()))
    if boxes:
        seen = rates('\n'.join(w[4] for w in boxes))
        if seen - new:
            issues.append('이미지에서만 판독된 비율 ' + ', '.join((seen-new).elements()))
    if re.search(r'\d\s*0[/／]0(?!\d)', main):
        issues.append('숫자 뒤 0/0 · % 오인식 가능')
    rows = []
    for line in main.splitlines()+['']:
        if line.startswith('|') and line.endswith('|'):
            if not re.fullmatch(r'[\s:|\-]+', line):
                rows.append([x.strip() for x in re.split(r'(?<!\\)\|',line[1:-1])])
        elif rows:
            issues.extend(check_table(rows))
            rows = []
    # Only rectangular HTML tables can be audited without fabricating values.
    for table in re.findall(r'<table\b[^>]*>(.*?)</table>', main, re.S | re.I):
        if re.search(r'(?:rowspan|colspan)\s*=', table, re.I):
            continue
        cells = [[unescape(re.sub(r'<[^>]+>', '', cell)).strip() for cell in
                  re.findall(r'<t[hd]\b[^>]*>(.*?)</t[hd]>', row, re.S | re.I)]
                 for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>', table, re.S | re.I)]
        if cells and all(cells):
            issues.extend(check_table(cells))
    if '외곽선 기준 복원' in body:
        issues.append('외곽선만 복원 · 내부 도형 확인')
    if '구조를 확정하지' in body:
        issues.append('표·도형 구조 미확정')
    if 'OCR 사용 불가' in body or '복원 실패' in body or '대조를 완료하지' in body:
        issues.append('일부 처리 실패')
    return dict(rates=sum(new.values()), tables=main.count('<table>')+len(re.findall(r'(?m)^\|[ :|\-]*---[ :|\-]*$',main)),
                issues=list(dict.fromkeys(issues)))


def report(path, records, hits, elapsed):
    flagged = [r for r in records if r['issues']]
    lines = ['# PDF 변환 검토 보고서', '',
             f'처리 {len(records)}쪽 · 저장 결과 재사용 {hits}쪽 · 소요 {elapsed:.1f}초',
             f"표가 있는 쪽 {sum(bool(r['tables']) for r in records)}쪽 · 본문 백분율 {sum(r['rates'] for r in records)}개",
             f"우선 확인 {len(flagged)}쪽 · 원본 대조 권장 {sum(r['review'] for r in records)}쪽", '',
             '원문 글자층과 판독 결과가 다르거나 합계가 맞지 않으면 표시합니다. 자동 검사는 정확도를 보증하지 않습니다.',
             '합계 검사는 마지막 행에 합계가 명시된 단순 Markdown·HTML 표에 적용됩니다. 원문 수치는 임의로 바꾸지 않습니다.', '',
             '## 우선 확인', '']
    for r in flagged:
        lines.append(f"- PDF {r['page']}쪽 · " + ' / '.join(r['issues']))
    if not flagged:
        lines.append('추가로 감지된 이상 없음')
    lines.extend(['','## 원본 대조 권장 쪽','',', '.join(str(r['page']) for r in records if r['review']) or '없음'])
    Path(path).write_text('\n'.join(lines)+'\n', encoding='utf8')

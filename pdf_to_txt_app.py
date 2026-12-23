import os
import sys
import re
import ctypes
import threading
from quality import InterruptedConversion
from pathlib import Path
import tempfile
from collections import Counter
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_TKDND = True
except Exception:
    DND_FILES = None
    TkinterDnD = None
    HAS_TKDND = False


# ==============================================================================
# Windows 네이티브 드래그 앤 드롭 (tkinterdnd2 미설치 시 자동 폴백 · 외부모듈 불필요)
# ==============================================================================

class WinNativeFileDrop:
    """Windows 32/64비트 공용 WM_DROPFILES 훅 (UTF-16 한글 경로 완벽 지원)."""

    WM_DROPFILES = 0x0233
    GWL_WNDPROC = -4

    def __init__(self, root: tk.Tk, on_files_dropped):
        self.root = root
        self.on_files_dropped = on_files_dropped
        self._attached = False
        self._hwnd = None
        self._old_wndproc = None
        self._new_wndproc = None
        self._attach()

    def _attach(self):
        if sys.platform != "win32":
            return
        try:
            self.root.update_idletasks()
            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32

            is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
            LRESULT = ctypes.c_ssize_t
            WPARAM = ctypes.c_size_t
            LPARAM = ctypes.c_ssize_t
            HWND = ctypes.c_void_p
            UINT = ctypes.c_uint

            WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, UINT, WPARAM, LPARAM)

            user32.GetParent.argtypes = [HWND]
            user32.GetParent.restype = HWND

            if is_64:
                set_wnd_long = user32.SetWindowLongPtrW
                set_wnd_long.argtypes = [HWND, ctypes.c_int, WNDPROC]
                set_wnd_long.restype = ctypes.c_void_p
            else:
                set_wnd_long = user32.SetWindowLongW
                set_wnd_long.argtypes = [HWND, ctypes.c_int, WNDPROC]
                set_wnd_long.restype = ctypes.c_void_p

            user32.CallWindowProcW.argtypes = [ctypes.c_void_p, HWND, UINT, WPARAM, LPARAM]
            user32.CallWindowProcW.restype = LRESULT

            shell32.DragAcceptFiles.argtypes = [HWND, ctypes.c_bool]
            shell32.DragAcceptFiles.restype = None

            shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, UINT, ctypes.c_wchar_p, UINT]
            shell32.DragQueryFileW.restype = UINT

            shell32.DragFinish.argtypes = [ctypes.c_void_p]
            shell32.DragFinish.restype = None

            child_hwnd = self.root.winfo_id()
            top_hwnd = user32.GetParent(child_hwnd)
            hwnd = top_hwnd if top_hwnd else child_hwnd

            # UIPI 메시지 허용 시도 (관리자 권한 창 환경 대비)
            try:
                user32.ChangeWindowMessageFilterEx(hwnd, self.WM_DROPFILES, 1, None)
                user32.ChangeWindowMessageFilterEx(hwnd, 0x0049, 1, None)  # WM_COPYGLOBALDATA
            except Exception:
                pass

            shell32.DragAcceptFiles(hwnd, True)

            def _wndproc(h, msg, wp, lp):
                if msg == self.WM_DROPFILES:
                    hdrop = ctypes.c_void_p(wp)
                    try:
                        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                        paths = []
                        for i in range(count):
                            length = shell32.DragQueryFileW(hdrop, i, None, 0)
                            if length > 0:
                                buf = ctypes.create_unicode_buffer(length + 1)
                                shell32.DragQueryFileW(hdrop, i, buf, length + 1)
                                paths.append(buf.value)
                    finally:
                        shell32.DragFinish(hdrop)
                    if paths:
                        self.root.after(0, self.on_files_dropped, paths)
                    return 0
                return user32.CallWindowProcW(self._old_wndproc, h, msg, wp, lp)

            self._hwnd = hwnd
            self._new_wndproc = WNDPROC(_wndproc)
            self._old_wndproc = set_wnd_long(hwnd, self.GWL_WNDPROC, self._new_wndproc)
            self._attached = True
        except Exception:
            self._attached = False


# ==============================================================================
# 한국어 텍스트 보정 및 반복 머리말/꼬리말 자동 제거 엔진 (v3)
# ==============================================================================

ATTACH_START_PATTERNS = (
    "은 ", "는 ", "이 ", "가 ", "을 ", "를 ", "의 ", "에 ", "에서", "에게", "으로", "로 ",
    "와 ", "과 ", "도 ", "만 ", "까지", "부터", "처럼", "보다", "라고", "이라고", "이며",
    "하고", "하며", "하여", "해서", "했다", "한다", "했음", "했으", "하였", "하는", "되는",
    "되었", "된다", "됐다", "됨.", "함.", "임.", "음.", "고 ", "며 ", "면 ", "서 ",
    "지만", "으나", "으며", "면서", "는데", "므로", "다면", "라면", "거나", "든지", "도록",
    "하게", "하지", "해야", "했던", "할 ", "한 ", "된 ", "인 ", "적 ", "적인", "적으로",
    "들의", "들을", "들이", "들은", "들에", "들도", "에도", "에는", "에만", "로는", "로써",
    "로서", "과의", "와의", "만의", "뿐 ", "뿐이", "습니", "입니", "이었", "였다", "였으",
    "은,", "는,", "이,", "가,", "을,", "를,", "의,", "에,", "와,", "과,", "도,", "만,",
    "을.", "를.", "에.", "다.", "요.", "까?", "지.", "네.", "음,", "함,", "됨,", "임,",
)

# 단독 행으로 유지해야 하며 반복 머리말/꼬리말로 오인 삭제하면 안 되는 주요 항목 제목
PROTECTED_HEADINGS = {
    "국어", "영어", "수학", "사회", "과학", "기타", "한국사", "통합사회", "통합과학",
    "창의적체험활동", "자율활동", "동아리활동", "동아리활동창체", "봉사활동", "진로활동",
    "교과학습발달상황", "교과학습발담상황", "세부능력및특기사항", "세부능력특기사항",
    "행동특성및종합의견", "행동특성및", "종합의견",
    "학생부종합전형지원학생역량", "우수한점", "부족한점", "학교평가", "합격사유", "불합격사유",
    "출결상황", "진로희망사항", "학년별성적추이",
    "과정기능", "가치태도", "지식이해",
    "의료계열", "공학계열", "자연계열", "교육계열", "예체능계열", "인문계열", "사회계열",
}

STANDALONE_1CHAR_WORDS = {
    "수", "것", "등", "중", "및", "더", "잘", "꼭", "늘", "또", "못", "안", "각", "전", "후",
    "내", "외", "간", "별", "큰", "새", "한", "두", "세", "네", "그", "이", "저", "때", "곳",
    "점", "말", "글", "책", "삶", "꿈", "힘", "빛", "물", "불", "땅", "길", "집", "방", "일",
    "날", "해", "달", "몸", "눈", "손", "발", "입", "귀", "뇌", "뼈", "피", "살", "약", "병",
    "법", "값", "식", "선", "면", "원", "축", "열", "음", "색", "맛", "향", "옷", "밥", "빵",
    "차", "배", "섬", "산", "강", "들", "숲", "꽃", "풀", "개", "소", "쥐", "닭", "시", "극", "뜻",
}


def resource_path(relative_path: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative_path)


def normalize_sig(text: str) -> str:
    """숫자, 괄호 변형, 글머리 기호, 공백을 제거해 OCR 오차에도 동일한 시그니처 생성."""
    return re.sub(
        r"[\d•·⋅▪▫■□●○◆◇\-–—|~_/\\\[\]【】「」『』()（）.,:;!?'\x22\s]+",
        "",
        text,
    )


def is_new_block_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if normalize_sig(s) in PROTECTED_HEADINGS and len(s) <= 28:
        return True
    # '가. 성격'처럼 뒤에 공백과 내용이 이어지는 항목만 새 블록으로 인식 ('남.', '함.' 조각 오인 방지)
    # 4자리 연도 제목(예: '2025. 수시모집 학생별 지원 분석')도 새 사례 블록으로 분리
    if re.match(
        r"^(\[.*?\]|【.*?】|\d{1,4}[\.\)]\s+|\(\d{1,2}\)\s+|\([가-힣]\)\s+|"
        r"[가나다라마바사아자차카타파하]\.\s+|[①-⑮•·⋅▪▫■□▶▷\-–—\*]\s+|"
        r"제\s*\d+\s*[장절조]|<\s*표\s*\d+)",
        s,
    ):
        return True
    # 교과명·활동명 콜론 시작 (예: "독서:", "문학:", "물리학Ⅰ:", "수학Ⅱ:")
    if re.match(r"^[가-힣A-Za-z0-9·\sⅠⅡⅢ]{2,14}:\s*\S", s):
        return True
    return False


def should_join_without_space(prev_text: str, next_text: str) -> bool:
    """줄바꿈/쪽바꿈으로 어절 중간이 끊긴 경우 띄어쓰기 없이 이어 붙일지 판단."""
    if not prev_text or not next_text:
        return False
    last_ch = prev_text[-1]
    first_ch = next_text[0]
    if not ("가" <= last_ch <= "힣" and "가" <= first_ch <= "힣"):
        return False

    if next_text.startswith(ATTACH_START_PATTERNS):
        return True

    prev_last_word = prev_text.split()[-1]
    next_first_word = next_text.split()[0]

    # 앞 줄 끝이 1음절 조각인 경우 (예: "...비로 반" + "응함을", "...후배들에게 설" + "명함.", "...끝" + "남.")
    if len(prev_last_word) == 1 and prev_last_word not in STANDALONE_1CHAR_WORDS:
        return True

    # 뒷 줄 시작이 1음절 종결/조사 조각인 경우 (예: "제작" + "함.", "끝" + "남.")
    if re.match(r"^[가-힣][.,!?]?$", next_first_word) and next_first_word[0] not in STANDALONE_1CHAR_WORDS:
        return True

    # 어간 끝 + 어미/조사 시작 (예: "이해하였" + "으며", "자동으" + "로", "관련되" + "어")
    if re.search(r"(였|었|았|하|되|으)$", prev_last_word) and re.match(
        r"^(으|어|아|여|고|며|면|서|게|지|는|던|로|니|라|다|음|함|됨)", next_first_word
    ):
        return True

    return False


def join_korean_lines(prev_text: str, next_text: str) -> str:
    if should_join_without_space(prev_text, next_text):
        return prev_text + next_text
    return prev_text + " " + next_text


def _strip_running_header_from_line(
    line: str,
    repeated_top_sigs: set,
    repeated_top_phrases: list,
    custom_patterns: list,
):
    """페이지 첫 줄에서 단독 또는 본문에 붙어버린 반복 머리말 제거."""
    s = line.strip()
    if not s:
        return "", None

    for pat in custom_patterns:
        if pat.search(s):
            return pat.sub("", s).strip(), f"[사용자지정] {pat.pattern}"

    # 1) "10•2025. 수시모집 학생별 지원 분석 [인문계열, 자율전공]" 형태
    m = re.match(
        r"^(\d{1,4}\s*[•·⋅▪▫■□]\s*\d{2,4}\.\s*[^\n\[\]【】]{3,45}\s*[\[【][^\]】]{1,30}[\]】])(?:\s*(.*))?$",
        s,
    )
    if m:
        return (m.group(2) or "").strip(), m.group(1).strip()

    # 2) "2026. 수시모집 우수 사례 자료집 [인문계열] • 7" 형태
    m = re.match(
        r"^(\d{2,4}\.\s*[^\n\[\]【】]{3,45}\s*[\[【][^\]】]{1,30}[\]】](?:\s*[•·⋅▪▫■□]?\s*\d{0,4})?)(?:\s*(.*))?$",
        s,
    )
    if m and normalize_sig(m.group(1)) in repeated_top_sigs:
        return (m.group(2) or "").strip(), m.group(1).strip()

    # 3) "고고인류학과•5", "철학과(숭실대)•13", "KAIST•3" 등 장/학과명 + 불릿 + 쪽번호 형태
    m = re.match(
        r"^([가-힣A-Za-z0-9()（）\-\s]{2,28}?[•·⋅▪▫■□]\s*\d{1,4})(?=\s|[가-힣]|$)(.*)$",
        s,
    )
    if m:
        cand = m.group(1).strip()
        if not cand.startswith(("•", "·", "⋅", "-", "▪", "■")) and len(cand.split()) <= 3:
            return m.group(2).strip(), cand

    # 4) "12 • 경상남도교육청", "5•고고인류학과" 등 쪽번호 + 불릿 + 기관/제목 형태
    m = re.match(r"^(\d{1,4}\s*[•·⋅▪▫■□]\s*[가-힣A-Za-z0-9()（）\-\s]{2,28})(?:\s+(.*))?$", s)
    if m and normalize_sig(m.group(1)) in repeated_top_sigs:
        return (m.group(2) or "").strip(), m.group(1).strip()

    # 5) 짧은 줄 전체가 반복 머리말 시그니처와 일치
    sig = normalize_sig(s)
    if len(s) <= 68 and sig in repeated_top_sigs and sig not in PROTECTED_HEADINGS:
        return "", s

    # 6) 반복 머리말 문구가 본문 첫 줄 앞에 붙은 경우
    for phrase in repeated_top_phrases:
        if len(phrase) >= 5:
            pm = re.match(
                r"^(?:\d{1,4}\s*[•·⋅▪▫■□]?\s*)?" + re.escape(phrase) + r"(?:\s*[•·⋅▪▫■□]?\s*\d{1,4})?(?:\s*(.*))?$",
                s,
            )
        else:
            pm = re.match(
                r"^(?:\d{1,4}\s*[•·⋅▪▫■□]?\s*)?" + re.escape(phrase) + r"(?:\s*[•·⋅▪▫■□]?\s*\d{1,4})?(?:\s+(.*)|$)",
                s,
            )
        if pm:
            return (pm.group(1) or "").strip(), phrase

    return s, None


def _strip_running_footer_from_line(
    line: str,
    repeated_bot_sigs: set,
    repeated_bot_phrases: list,
    custom_patterns: list,
):
    """페이지 마지막 줄에서 단독 또는 본문 뒤에 붙어버린 반복 꼬리말 제거."""
    s = line.strip()
    if not s:
        return "", None

    for pat in custom_patterns:
        if pat.search(s):
            return pat.sub("", s).strip(), f"[사용자지정] {pat.pattern}"

    # 1) 끝부분 "2026. 수시모집 우수 사례 자료집 [인문계열] • 7" (+ OCR 잡음 1글자 허용)
    m = re.search(
        r"(\d{2,4}\.\s*[^\n\[\]【】]{3,45}\s*[\[【][^\]】]{1,30}[\]】](?:\s*[•·⋅▪▫■□]?\s*(?:\d{1,4}|[A-Za-z])?)?)\s*$",
        s,
    )
    if m and (normalize_sig(m.group(1)) in repeated_bot_sigs or len(s) <= 72):
        return s[:m.start()].strip(), m.group(1).strip()

    # 2) 끝부분 "10 • 경상남도교육청", "8 ■ 경상남도교육청"
    m = re.search(
        r"(\d{1,4}\s*[•·⋅▪▫■□]\s*[가-힣A-Za-z]{2,20}(?:\s+[가-힣A-Za-z]{2,15})?)\s*$",
        s,
    )
    if m and normalize_sig(m.group(1)) in repeated_bot_sigs:
        return s[:m.start()].strip(), m.group(1).strip()

    # 3) 짧은 줄 전체가 반복 꼬리말 시그니처와 일치
    sig = normalize_sig(s)
    if len(s) <= 68 and sig in repeated_bot_sigs and sig not in PROTECTED_HEADINGS:
        return "", s

    # 4) 반복 꼬리말 문구가 본문 마지막 줄 뒤에 붙은 경우
    for phrase in repeated_bot_phrases:
        pm = re.search(
            r"(?:^|\s+)(?:\d{1,4}\s*[•·⋅▪▫■□]?\s*)?" + re.escape(phrase) + r"(?:\s*[•·⋅▪▫■□]?\s*\d{0,4})?\s*$",
            s,
        )
        if pm:
            return s[:pm.start()].strip(), phrase

    return s, None


def extract_pdf_pages_with_margin_filter(doc, remove_headers_footers: bool = True, max_pages=None):
    """
    PyMuPDF 좌표 정보(dict)를 활용해 상단/하단 여백 대역에 반복 출현하는
    머리말/꼬리말을 본문 추출 단계에서 원천 차단한다.
    """
    total = len(doc) if max_pages is None else min(len(doc), max_pages)
    page_line_records = []

    for idx in range(total):
        page = doc[idx]
        H = float(page.rect.height) or 1.0
        pdict = page.get_text("dict")
        lines_out = []
        for blk in pdict.get("blocks", []):
            if blk.get("type", 0) != 0:
                continue
            for ln in blk.get("lines", []):
                txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                if not txt:
                    continue
                x0, y0, x1, y1 = ln.get("bbox", (0, 0, 0, 0))
                lines_out.append((y0, y1, x0, txt))
        lines_out.sort(key=lambda item: (round(item[0] / 3.0), item[2]))
        page_line_records.append((idx + 1, H, lines_out))

    margin_removed = Counter()

    if not remove_headers_footers or total < 3:
        pages_raw = [
            (pnum, "\n".join(item[3] for item in lns))
            for pnum, _, lns in page_line_records
            if lns
        ]
        return pages_raw, margin_removed

    top_band_counts = Counter()
    bot_band_counts = Counter()
    margin_sig_counts = Counter()

    for pnum, H, lns in page_line_records:
        seen_top_bands = set()
        seen_bot_bands = set()
        seen_sigs = set()
        for y0, y1, _, txt in lns:
            if len(txt) > 70:
                continue
            rel_y0 = y0 / H
            rel_y1 = y1 / H
            sig = normalize_sig(txt)
            if rel_y0 <= 0.125:
                seen_top_bands.add(round(rel_y0 * 50))
                if len(sig) >= 3 and sig not in PROTECTED_HEADINGS:
                    seen_sigs.add(sig)
            elif rel_y1 >= 0.875:
                seen_bot_bands.add(round(rel_y1 * 50))
                if len(sig) >= 3 and sig not in PROTECTED_HEADINGS:
                    seen_sigs.add(sig)
        for b in seen_top_bands:
            top_band_counts[b] += 1
        for b in seen_bot_bands:
            bot_band_counts[b] += 1
        for s in seen_sigs:
            margin_sig_counts[s] += 1

    band_thresh = max(4, int(total * 0.25))
    header_bands = {b for b, c in top_band_counts.items() if c >= band_thresh}
    footer_bands = {b for b, c in bot_band_counts.items() if c >= band_thresh}
    sig_thresh = min(8, max(3, int(total * 0.025)))
    repeated_margin_sigs = {s for s, c in margin_sig_counts.items() if c >= sig_thresh}

    pages_raw = []
    for pnum, H, lns in page_line_records:
        kept = []
        for y0, y1, _, txt in lns:
            rel_y0 = y0 / H
            rel_y1 = y1 / H
            sig = normalize_sig(txt)
            is_short = len(txt) <= 70
            is_protected = sig in PROTECTED_HEADINGS and len(txt) <= 28

            drop = False
            if is_short and not is_protected:
                if rel_y0 <= 0.125:
                    if round(rel_y0 * 50) in header_bands or sig in repeated_margin_sigs:
                        drop = True
                elif rel_y1 >= 0.875:
                    if round(rel_y1 * 50) in footer_bands or sig in repeated_margin_sigs:
                        drop = True

            if drop:
                margin_removed[sig[:25] if sig else txt[:25]] += 1
            else:
                kept.append(txt)

        if kept:
            pages_raw.append((pnum, "\n".join(kept)))

    return pages_raw, margin_removed


def split_existing_txt_to_pages(raw_text: str):
    """이미 변환된 TXT 파일에서 --- [Page N] --- 기준으로 쪽 분리."""
    if re.search(r"---\s*\[Page\s+\d+\]\s*---", raw_text):
        parts = re.split(r"---\s*\[Page\s+(\d+)\]\s*---\n?", raw_text)
        pages = []
        if parts[0].strip():
            pages.append((0, parts[0]))
        for i in range(1, len(parts), 2):
            pnum = int(parts[i])
            body = parts[i + 1] if i + 1 < len(parts) else ""
            if body.strip():
                pages.append((pnum, body))
        return pages
    return [(1, raw_text)]


def clean_document_pages(
    pages_raw: list,
    fix_linebreaks: bool = True,
    fix_spacing: bool = True,
    fix_punct: bool = True,
    remove_page_num: bool = True,
    remove_headers_footers: bool = True,
    keep_page_markers: bool = False,
    custom_remove_lines=None,
):
    """반복 머리말/꼬리말 자동 삭제 + 쪽 경계 끊긴 문장 복원 + 한국어 보정."""
    custom_patterns = []
    if custom_remove_lines:
        for raw_pat in custom_remove_lines:
            p = raw_pat.strip()
            if not p:
                continue
            try:
                custom_patterns.append(re.compile(p))
            except re.error:
                custom_patterns.append(re.compile(re.escape(p)))

    total_pages = len(pages_raw)
    removed_stats = Counter()

    repeated_top_sigs = set()
    repeated_bot_sigs = set()
    repeated_top_phrases = []
    repeated_bot_phrases = []

    if remove_headers_footers and total_pages >= 2:
        top_sigs = Counter()
        bot_sigs = Counter()
        top_exact_phrases = Counter()
        bot_exact_phrases = Counter()

        for _, ptext in pages_raw:
            lines = [l.strip() for l in ptext.splitlines() if l.strip()]
            if not lines:
                continue
            first = lines[0]
            last = lines[-1]

            if len(first) <= 68 and not re.match(r"^\d+[\.\)]\s", first):
                sig = normalize_sig(first)
                if len(sig) >= 3 and sig not in PROTECTED_HEADINGS:
                    top_sigs[sig] += 1
                    canon = re.sub(r"^\d{1,4}\s*[•·⋅▪▫■□]?\s*", "", first)
                    canon = re.sub(r"\s*[•·⋅▪▫■□]?\s*\d{1,4}$", "", canon).strip()
                    if len(canon) >= 4:
                        top_exact_phrases[canon] += 1

            m1 = re.match(
                r"^(\d{1,4}\s*[•·⋅▪▫■□]\s*\d{2,4}\.\s*[^\n\[\]【】]{3,45}\s*[\[【][^\]】]{1,30}[\]】])",
                first,
            )
            if m1:
                top_sigs[normalize_sig(m1.group(1))] += 1
            m2 = re.match(
                r"^(\d{2,4}\.\s*[^\n\[\]【】]{3,45}\s*[\[【][^\]】]{1,30}[\]】])",
                first,
            )
            if m2:
                top_sigs[normalize_sig(m2.group(1))] += 1

            if len(last) <= 68 and not re.match(r"^\d+[\.\)]\s", last):
                sig = normalize_sig(last)
                if len(sig) >= 3 and sig not in PROTECTED_HEADINGS:
                    bot_sigs[sig] += 1
                    canon = re.sub(r"^\d{1,4}\s*[•·⋅▪▫■□]?\s*", "", last)
                    canon = re.sub(r"\s*[•·⋅▪▫■□]?\s*\d{1,4}$", "", canon).strip()
                    if len(canon) >= 4:
                        bot_exact_phrases[canon] += 1

            mb1 = re.search(
                r"(\d{2,4}\.\s*[^\n\[\]【】]{3,45}\s*[\[【][^\]】]{1,30}[\]】](?:\s*[•·⋅▪▫■□]?\s*\d{0,4})?)\s*$",
                last,
            )
            if mb1:
                bot_sigs[normalize_sig(mb1.group(1))] += 1
            mb2 = re.search(
                r"(\d{1,4}\s*[•·⋅▪▫■□]\s*[가-힣A-Za-z]{2,20}(?:\s+[가-힣A-Za-z]{2,15})?)\s*$",
                last,
            )
            if mb2:
                bot_sigs[normalize_sig(mb2.group(1))] += 1

        min_repeat = 3 if total_pages >= 6 else 2
        freq_thresh = min(8, max(min_repeat, int(total_pages * 0.025))) if total_pages >= 30 else min_repeat

        repeated_top_sigs = {s for s, c in top_sigs.items() if c >= freq_thresh}
        repeated_bot_sigs = {s for s, c in bot_sigs.items() if c >= freq_thresh}

        repeated_top_phrases = sorted(
            [p for p, c in top_exact_phrases.items() if c >= freq_thresh and normalize_sig(p) not in PROTECTED_HEADINGS],
            key=len,
            reverse=True,
        )
        repeated_bot_phrases = sorted(
            [p for p, c in bot_exact_phrases.items() if c >= freq_thresh and normalize_sig(p) not in PROTECTED_HEADINGS],
            key=len,
            reverse=True,
        )

    cleaned_pages = []
    for pnum, ptext in pages_raw:
        lines = [l.strip() for l in ptext.splitlines()]
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        if not lines:
            continue

        if remove_headers_footers or custom_patterns:
            for _ in range(2):
                if not lines:
                    break
                new_l, hit = _strip_running_header_from_line(
                    lines[0], repeated_top_sigs, repeated_top_phrases, custom_patterns
                )
                if hit:
                    removed_stats[normalize_sig(hit)[:25] or hit[:25]] += 1
                    if new_l:
                        lines[0] = new_l
                    else:
                        lines.pop(0)
                        while lines and not lines[0]:
                            lines.pop(0)
                else:
                    break

            for _ in range(2):
                if not lines:
                    break
                new_l, hit = _strip_running_footer_from_line(
                    lines[-1], repeated_bot_sigs, repeated_bot_phrases, custom_patterns
                )
                if hit:
                    removed_stats[normalize_sig(hit)[:25] or hit[:25]] += 1
                    if new_l:
                        lines[-1] = new_l
                    else:
                        lines.pop()
                        while lines and not lines[-1]:
                            lines.pop()
                else:
                    break

        filtered = []
        for idx_l, l in enumerate(lines):
            if custom_patterns and l:
                for pat in custom_patterns:
                    if pat.search(l):
                        l = pat.sub("", l).strip()
                        removed_stats[f"[사용자지정] {pat.pattern[:20]}"] += 1
                if not l:
                    continue

            if remove_page_num and re.fullmatch(
                r"[-–—\s]*(?:p\.?\s*)?\d{1,4}[-–—\s]*", l, re.IGNORECASE
            ):
                continue
            if remove_headers_footers and idx_l in (0, len(lines) - 1) and l in ("•", "·", "⋅", "■", "□", "▪", "|"):
                continue
            filtered.append(l)

        if filtered:
            cleaned_pages.append((pnum, filtered))

    if fix_linebreaks:
        merged = []
        buffer = ""

        def flush_buffer():
            nonlocal buffer
            if buffer:
                merged.append(buffer)
                buffer = ""

        for pnum, lines in cleaned_pages:
            if keep_page_markers and pnum > 0:
                flush_buffer()
                merged.append(f"--- [Page {pnum}] ---")

            for line in lines:
                if not line:
                    flush_buffer()
                    continue

                if normalize_sig(line) in PROTECTED_HEADINGS and len(line) <= 28:
                    flush_buffer()
                    merged.append(line)
                    continue

                if not buffer:
                    buffer = line
                elif is_new_block_line(line):
                    flush_buffer()
                    buffer = line
                elif re.search(r"[\.!\?。:：]$", buffer):
                    flush_buffer()
                    buffer = line
                elif (
                    len(buffer) <= 30
                    and buffer.endswith(("함", "됨", "임", "음", "다"))
                    and not should_join_without_space(buffer, line)
                ):
                    flush_buffer()
                    buffer = line
                else:
                    buffer = join_korean_lines(buffer, line)

        flush_buffer()
        result = "\n".join(merged)
    else:
        chunks = []
        for pnum, lines in cleaned_pages:
            body = "\n".join(lines)
            if keep_page_markers and pnum > 0:
                chunks.append(f"--- [Page {pnum}] ---\n{body}")
            else:
                chunks.append(body)
        result = "\n\n".join(chunks)

    if fix_spacing:
        result = re.sub(
            r"(?<![가-힣])([가-힣](?:\s[가-힣]){2,})(?![가-힣])",
            lambda m: m.group(1).replace(" ", ""),
            result,
        )
        result = re.sub(r"[ \t]{2,}", " ", result)

    if fix_punct:
        result = re.sub(r"\s+([,\.\!\?;:：\)])", r"\1", result)
        result = re.sub(r"([\(])\s+", r"\1", result)
        result = re.sub(r"'\s+([^']+?)\s+'", r"'\1'", result)
        result = re.sub(r'"\s+([^"]+?)\s+"', r'"\1"', result)

    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip(), removed_stats


def process_single_file(
    file_path: str,
    fix_linebreaks: bool = True,
    fix_spacing: bool = True,
    fix_punct: bool = True,
    remove_page_num: bool = True,
    remove_headers_footers: bool = True,
    keep_page_markers: bool = False,
    custom_remove_lines=None,
    max_pages=None,
):
    ext = os.path.splitext(file_path)[1].lower()
    total_removed = Counter()

    if ext == ".pdf":
        if fitz is None:
            raise RuntimeError(
                "PyMuPDF(pymupdf)가 설치되어 있지 않습니다.\n"
                "'2_바탕화면_아이콘만들기.bat' 또는 '1_PDF변환기_바로실행.bat'을 다시 실행해 주세요."
            )
        doc = fitz.open(file_path)
        total_pages = len(doc)
        limit = total_pages if max_pages is None else min(total_pages, max_pages)

        raw_chunks = []
        for idx in range(limit):
            raw_p = doc[idx].get_text("text").strip()
            if raw_p:
                raw_chunks.append(f"--- [Page {idx + 1}] ---\n{raw_p}")
        raw_preview = "\n\n".join(raw_chunks)

        pages_raw, margin_stats = extract_pdf_pages_with_margin_filter(
            doc, remove_headers_footers=remove_headers_footers, max_pages=max_pages
        )
        doc.close()
        total_removed.update(margin_stats)
    else:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            raw_content = f.read()
        pages_all = split_existing_txt_to_pages(raw_content)
        total_pages = len(pages_all)
        pages_raw = pages_all if max_pages is None else pages_all[:max_pages]
        raw_preview = "\n\n".join(
            f"--- [Page {pnum}] ---\n{body.strip()}" if pnum > 0 else body.strip()
            for pnum, body in pages_raw
        )

    clean_text, text_stats = clean_document_pages(
        pages_raw,
        fix_linebreaks=fix_linebreaks,
        fix_spacing=fix_spacing,
        fix_punct=fix_punct,
        remove_page_num=remove_page_num,
        remove_headers_footers=remove_headers_footers,
        keep_page_markers=keep_page_markers,
        custom_remove_lines=custom_remove_lines,
    )
    total_removed.update(text_stats)
    return raw_preview, clean_text, total_removed, total_pages


def collect_supported_paths(raw_paths):
    """드래그 앤 드롭된 파일·폴더 경로에서 PDF/TXT 파일 목록을 추출."""
    found = []
    skipped = 0
    for p in raw_paths:
        p = str(p).strip().strip('"').strip("'")
        if not p or not os.path.exists(p):
            continue
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                full = os.path.join(p, name)
                if os.path.isfile(full) and name.lower().endswith((".pdf", ".txt")):
                    found.append(os.path.abspath(full))
        elif os.path.isfile(p):
            if p.lower().endswith((".pdf", ".txt")):
                found.append(os.path.abspath(p))
            else:
                skipped += 1
    return found, skipped


# ==============================================================================
# GUI 인터페이스
# ==============================================================================

class PreviewDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        title_name: str,
        raw_text: str,
        clean_text: str,
        save_path: str,
        removed_summary: str = "",
    ):
        super().__init__(parent)
        self.title(f"미리보기 비교 - {title_name}")
        self.geometry("1020x660")
        self.save_path = save_path

        top_info = ttk.Frame(self)
        top_info.pack(fill="x", padx=12, pady=(8, 4))
        ttk.Label(
            top_info,
            text="왼쪽: 원본 추출 결과  |  오른쪽: 선택한 출력 형식의 미리보기 (수정 후 별도 저장 가능)",
            font=("맑은 고딕", 9, "bold"),
        ).pack(anchor="w")
        if removed_summary:
            ttk.Label(
                top_info,
                text=removed_summary,
                foreground="#0f766e",
                font=("맑은 고딕", 8),
            ).pack(anchor="w", pady=(2, 0))

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        left_frame = ttk.LabelFrame(paned, text="원본 (보정 전)")
        right_frame = ttk.LabelFrame(paned, text="보정 완료 (수정 가능)")
        paned.add(left_frame, weight=1)
        paned.add(right_frame, weight=1)

        self.raw_box = tk.Text(left_frame, wrap="word", font=("맑은 고딕", 9))
        raw_sb = ttk.Scrollbar(left_frame, orient="vertical", command=self.raw_box.yview)
        self.raw_box.configure(yscrollcommand=raw_sb.set)
        self.raw_box.insert("1.0", raw_text)
        self.raw_box.configure(state="disabled")
        self.raw_box.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        raw_sb.pack(side="right", fill="y", padx=(0, 6), pady=6)

        self.clean_box = tk.Text(right_frame, wrap="word", font=("맑은 고딕", 9))
        clean_sb = ttk.Scrollbar(right_frame, orient="vertical", command=self.clean_box.yview)
        self.clean_box.configure(yscrollcommand=clean_sb.set)
        self.clean_box.insert("1.0", clean_text)
        self.clean_box.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        clean_sb.pack(side="right", fill="y", padx=(0, 6), pady=6)

        btn_bar = ttk.Frame(self)
        btn_bar.pack(fill="x", padx=12, pady=(0, 10))
        ttk.Button(btn_bar, text="수정본 저장하기", command=self.save_edited).pack(side="right", padx=4)
        ttk.Button(btn_bar, text="닫기", command=self.destroy).pack(side="right", padx=4)

    def save_edited(self):
        edited = self.clean_box.get("1.0", "end-1c")
        os.makedirs(os.path.dirname(self.save_path), exist_ok=True)
        with open(self.save_path, "w", encoding="utf-8") as f:
            f.write(edited)
        messagebox.showinfo("저장 완료", f"수정된 텍스트를 저장했습니다.\n{self.save_path}", parent=self)


def save_result(path, text):
    target = Path(path)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as f:
        temporary = Path(f.name)
        try:
            f.write(text)
            f.close()
            os.replace(temporary, target)
        finally:
            f.close()
            temporary.unlink(missing_ok=True)


def formatted_file(path, fmt, options, max_pages=None, progress=None, assets=None, report_path=None, stop=None):
    options = dict(options)
    cache_dir = options.pop("cache_dir", None)
    structure = options.pop("structure", True)
    paddle = options.pop("paddle", False)
    full_ocr = options.pop("full_ocr", False)
    recheck = options.pop("ocr_recheck", False)
    if fmt == "md" and Path(path).suffix.lower() == ".pdf":
        from guide_markdown import convert
        raw, body, stats, total = convert(path, max_pages, progress=progress, recheck=recheck, full_ocr=full_ocr, paddle=paddle, assets=assets, structure=structure, cache_dir=cache_dir, report_path=report_path, stop=stop)
        return raw, f"# {Path(path).stem}\n\n{body}", stats, total
    raw, body, stats, total = process_single_file(path, max_pages=max_pages, **options)
    if fmt == "md":
        body = f"# {Path(path).stem}\n\n{body}"
    return raw, body, stats, total


class PdfToTxtApp:
    def __init__(self, root: tk.Tk, initial_paths=None):
        self.root = root
        self.root.title("PDF → Markdown / TXT 변환기 v8")
        self.root.geometry("880x760")
        self.root.minsize(780, 650)

        ico = resource_path("app_icon.ico")
        if os.path.exists(ico):
            try:
                self.root.iconbitmap(ico)
            except Exception:
                pass

        self.resume = tk.BooleanVar(value=False)
        self.stop = threading.Event()
        self.structure = tk.BooleanVar(value=True)
        self.ocr_mode = tk.StringVar(value="auto")
        self.format_mode = tk.StringVar(value="Markdown")
        self.input_files = []
        self.output_dir = tk.StringVar(value=os.path.join(os.getcwd(), "output_txt"))

        self.opt_headers_footers = tk.BooleanVar(value=True)
        self.opt_linebreaks = tk.BooleanVar(value=True)
        self.opt_spacing = tk.BooleanVar(value=True)
        self.opt_punct = tk.BooleanVar(value=True)
        self.opt_pagenum = tk.BooleanVar(value=True)
        self.opt_keep_page_markers = tk.BooleanVar(value=False)
        self.opt_merge = tk.BooleanVar(value=False)

        self._native_drop = None
        self._dnd_mode = "미연결"

        self._build_ui()
        self._setup_drag_and_drop()

        if initial_paths:
            self.root.after(100, lambda: self.add_paths(initial_paths, source="실행 인자"))

    def _build_ui(self):
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except Exception:
            pass

        pad = {"padx": 12, "pady": 5}

        header = ttk.Frame(self.root)
        header.pack(fill="x", padx=12, pady=(10, 2))
        ttk.Label(header, text="PDF → Markdown / TXT 변환기 v8", font=("맑은 고딕", 14, "bold")).pack(side="left")
        ttk.Label(
            header,
            text="표 복원 · 대학별 책갈피 · 한국어 OCR",
            foreground="#4b5563",
            font=("맑은 고딕", 9),
        ).pack(side="left", padx=12, pady=(4, 0))

        # 1. 파일 목록 + 드래그 앤 드롭 영역
        top_frame = ttk.LabelFrame(
            self.root,
            text="1. 변환·정리할 PDF 또는 기존 TXT 파일 목록  (여기에 파일이나 폴더를 드래그해서 놓으세요)",
        )
        top_frame.pack(fill="both", expand=True, **pad)

        btn_bar = ttk.Frame(top_frame)
        btn_bar.pack(fill="x", padx=8, pady=6)

        ttk.Button(btn_bar, text="+ PDF/TXT 파일 추가", command=self.add_files).pack(side="left", padx=3)
        ttk.Button(btn_bar, text="+ 폴더 전체 추가", command=self.add_folder).pack(side="left", padx=3)
        ttk.Button(btn_bar, text="선택 파일 비교 미리보기", command=self.preview_selected).pack(side="left", padx=3)
        ttk.Button(btn_bar, text="선택 삭제", command=self.remove_selected).pack(side="left", padx=3)
        ttk.Button(btn_bar, text="목록 비우기", command=self.clear_files).pack(side="left", padx=3)

        self.count_label = ttk.Label(btn_bar, text="총 0개 파일")
        self.count_label.pack(side="right", padx=5)

        list_frame = ttk.Frame(top_frame)
        list_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.listbox = tk.Listbox(list_frame, selectmode="extended", height=6, font=("맑은 고딕", 9))
        scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scrollbar.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # 비어 있을 때 드롭 안내 오버레이
        self.drop_hint_label = tk.Label(
            self.listbox,
            text="📂 PDF 또는 TXT 파일 (또는 폴더)을 여기에 끌어다 놓으세요\n(여러 개 동시 드래그 앤 드롭 지원)",
            fg="#6b7280",
            bg="#f9fafb",
            font=("맑은 고딕", 10),
            justify="center",
        )
        self.drop_hint_label.place(relx=0.5, rely=0.5, anchor="center")

        # 2. 보정 옵션
        opt_frame = ttk.LabelFrame(self.root, text="2. 출력 형식 및 텍스트 정리 옵션")
        opt_frame.pack(fill="x", **pad)

        formats = ttk.Frame(opt_frame)
        formats.pack(fill="x", padx=14)
        ttk.Label(formats, text="출력 형식").pack(side="left")
        for mode in ("Markdown", "TXT", "둘 다"):
            ttk.Radiobutton(formats, text=mode, value=mode, variable=self.format_mode).pack(side="left", padx=4)
        ttk.Checkbutton(formats, text="스캔 표·그래프 복원 및 원본 이미지 저장 (Markdown)", variable=self.structure).pack(side="left", padx=10)
        ocr_row = ttk.Frame(opt_frame)
        ocr_row.pack(fill="x", padx=14, pady=2)
        ttk.Label(ocr_row, text="Markdown OCR").pack(side="left")
        for label, value in (("자동", "auto"), ("스캔 영역 재OCR 대조", "scan"),
                             ("전체 재OCR 대조", "all"), ("PaddleOCR 전체 복원", "paddle")):
            ttk.Radiobutton(ocr_row, text=label, value=value, variable=self.ocr_mode).pack(side="left", padx=6)
        opt_grid = ttk.Frame(opt_frame)
        opt_grid.pack(fill="x", padx=8, pady=6)

        ttk.Checkbutton(
            opt_grid,
            text="매쪽 반복 머리말·꼬리말 자동 감지 및 삭제 (예: 10•2025. 수시모집..., 고고인류학과•9)",
            variable=self.opt_headers_footers,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=8, pady=2)

        ttk.Checkbutton(
            opt_grid,
            text="줄바꿈·쪽바꿈 끊긴 문장 자동 연결 (조사·어미·어절 조각 복원)",
            variable=self.opt_linebreaks,
        ).grid(row=1, column=0, sticky="w", padx=8, pady=2)
        ttk.Checkbutton(
            opt_grid,
            text="한글 자간 깨짐 복원 (예: 교 육 과 정 → 교육과정)",
            variable=self.opt_spacing,
        ).grid(row=1, column=1, sticky="w", padx=8, pady=2)

        ttk.Checkbutton(
            opt_grid,
            text="문장부호·괄호 앞뒤 공백 정리",
            variable=self.opt_punct,
        ).grid(row=2, column=0, sticky="w", padx=8, pady=2)
        ttk.Checkbutton(
            opt_grid,
            text="단독 쪽번호 자동 제거",
            variable=self.opt_pagenum,
        ).grid(row=2, column=1, sticky="w", padx=8, pady=2)

        ttk.Checkbutton(
            opt_grid,
            text="쪽 구분선(--- [Page N] ---) 유지 (끄면 쪽 넘어가는 세특 문장이 자연스럽게 이어집니다)",
            variable=self.opt_keep_page_markers,
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=8, pady=2)

        ttk.Checkbutton(
            opt_grid,
            text="형식별 통합 파일로도 저장",
            variable=self.opt_merge,
        ).grid(row=4, column=0, columnspan=2, sticky="w", padx=8, pady=(2, 2))

        custom_frame = ttk.Frame(opt_frame)
        custom_frame.pack(fill="x", padx=12, pady=(2, 8))
        ttk.Label(
            custom_frame,
            text="추가 삭제할 반복 문구 (선택 사항 · 한 줄에 하나씩 입력, 정규식 가능):",
            foreground="#374151",
            font=("맑은 고딕", 8),
        ).pack(anchor="w")
        self.custom_remove_box = tk.Text(custom_frame, height=2, font=("맑은 고딕", 9))
        self.custom_remove_box.pack(fill="x", pady=(2, 0))

        # 3. 저장 폴더
        dir_frame = ttk.LabelFrame(self.root, text="3. 결과 저장 폴더")
        dir_frame.pack(fill="x", **pad)

        dir_inner = ttk.Frame(dir_frame)
        dir_inner.pack(fill="x", padx=8, pady=6)

        ttk.Entry(dir_inner, textvariable=self.output_dir).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(dir_inner, text="폴더 변경", command=self.choose_output_dir).pack(side="right")

        # 4. 실행 버튼 & 진행률
        run_frame = ttk.Frame(self.root)
        run_frame.pack(fill="x", padx=12, pady=4)

        self.start_btn = ttk.Button(run_frame, text="▶ 변환·정리 시작", command=self.start_conversion)
        self.start_btn.pack(side="left", ipadx=14, ipady=4)

        self.stop_btn = ttk.Button(run_frame, text="중단", state="disabled", command=self.stop.set)
        self.stop_btn.pack(side="left", padx=4, ipady=4)
        ttk.Checkbutton(run_frame, text="쪽별 저장·이어하기", variable=self.resume).pack(side="left", padx=4)
        self.open_btn = ttk.Button(run_frame, text="결과 폴더 열기", command=self.open_output_dir)
        self.open_btn.pack(side="left", padx=8, ipadx=8, ipady=4)

        self.progress = ttk.Progressbar(run_frame, mode="determinate")
        self.progress.pack(side="right", fill="x", expand=True, padx=(10, 0))

        # 5. 로그
        log_frame = ttk.LabelFrame(self.root, text="진행 로그 · 자동 제거된 머리말/꼬리말 내역 · 용량 절감 결과")
        log_frame.pack(fill="both", expand=True, **pad)

        self.log_text = tk.Text(log_frame, height=7, state="disabled", wrap="word", font=("맑은 고딕", 9))
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        log_scroll.pack(side="right", fill="y", padx=(0, 6), pady=6)

    def _setup_drag_and_drop(self):
        """tkinterdnd2 우선 적용, 없을 경우 Windows 네이티브 WM_DROPFILES 자동 활성화."""
        if HAS_TKDND and hasattr(self.root, "drop_target_register"):
            try:
                for widget in (self.root, self.listbox, self.drop_hint_label):
                    widget.drop_target_register(DND_FILES)
                    widget.dnd_bind("<<Drop>>", self._on_tkdnd_drop)
                self._dnd_mode = "tkinterdnd2"
                self._append_log("[안내] 드래그 앤 드롭이 활성화되었습니다. PDF/TXT 파일이나 폴더를 창으로 끌어다 놓으세요.")
                return
            except Exception:
                pass

        if sys.platform == "win32":
            self._native_drop = WinNativeFileDrop(
                self.root,
                lambda paths: self.add_paths(paths, source="드래그 앤 드롭"),
            )
            if self._native_drop._attached:
                self._dnd_mode = "Windows 네이티브"
                self._append_log("[안내] 드래그 앤 드롭(Windows 기본)이 활성화되었습니다. PDF/TXT 파일이나 폴더를 창으로 끌어다 놓으세요.")
                return

        self._append_log("[안내] 상단 '+ PDF/TXT 파일 추가' 버튼으로 파일을 추가해 주세요.")

    def _on_tkdnd_drop(self, event):
        try:
            raw_paths = list(self.root.tk.splitlist(event.data))
        except Exception:
            raw_paths = [event.data]
        self.add_paths(raw_paths, source="드래그 앤 드롭")

    def add_paths(self, raw_paths, source="추가"):
        found, skipped = collect_supported_paths(raw_paths)
        added = 0
        for p in found:
            if p not in self.input_files:
                self.input_files.append(p)
                added += 1
        self._refresh_list()
        if added > 0:
            msg = f"[{source}] {added}개 파일 추가됨 (총 {len(self.input_files)}개)"
            if skipped > 0:
                msg += f" | PDF/TXT 외 {skipped}개 제외"
            self._append_log(msg)
        elif skipped > 0:
            self._append_log(f"[{source}] PDF 또는 TXT 파일만 추가할 수 있습니다 ({skipped}개 제외).")

    def _get_custom_remove_lines(self):
        raw = self.custom_remove_box.get("1.0", "end-1c")
        return [ln.strip() for ln in raw.splitlines() if ln.strip()]

    def log(self, msg: str):
        self.root.after(0, self._append_log, msg)

    def _append_log(self, msg: str):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _refresh_list(self):
        self.listbox.delete(0, "end")
        for f in self.input_files:
            size_kb = os.path.getsize(f) / 1024
            size_str = f"{size_kb/1024:.1f} MB" if size_kb >= 1024 else f"{size_kb:.1f} KB"
            self.listbox.insert("end", f"{os.path.basename(f)}  ({size_str})  -  {f}")
        self.count_label.configure(text=f"총 {len(self.input_files)}개 파일")
        if self.input_files:
            self.drop_hint_label.place_forget()
        else:
            self.drop_hint_label.place(relx=0.5, rely=0.5, anchor="center")

    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="PDF 또는 TXT 파일 선택",
            filetypes=[("PDF 및 TXT 파일", "*.pdf *.txt"), ("PDF 파일", "*.pdf"), ("TXT 파일", "*.txt")],
        )
        if paths:
            self.add_paths(paths, source="파일 선택")

    def add_folder(self):
        folder = filedialog.askdirectory(title="PDF 또는 TXT가 들어 있는 폴더 선택")
        if folder:
            self.add_paths([folder], source="폴더 추가")

    def remove_selected(self):
        selected = list(self.listbox.curselection())
        for idx in reversed(selected):
            del self.input_files[idx]
        self._refresh_list()

    def clear_files(self):
        self.input_files.clear()
        self._refresh_list()

    def choose_output_dir(self):
        folder = filedialog.askdirectory(title="저장할 폴더 선택")
        if folder:
            self.output_dir.set(folder)

    def open_output_dir(self):
        path = self.output_dir.get()
        os.makedirs(path, exist_ok=True)
        os.startfile(path)

    def _build_output_path(self, src_path: str, out_dir: str) -> str:
        base_name, ext = os.path.splitext(os.path.basename(src_path))
        if ext.lower() == ".txt":
            return os.path.join(out_dir, f"{base_name}_정리.txt")
        return os.path.join(out_dir, f"{base_name}.txt")

    def preview_selected(self):
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showinfo("알림", "미리볼 파일을 목록에서 하나 선택해 주세요.")
            return
        file_path = self.input_files[sel[0]]
        filename = os.path.basename(file_path)
        fmt = "txt" if self.format_mode.get() == "TXT" else "md"
        txt_path = str(Path(self._build_output_path(file_path, self.output_dir.get())).with_suffix(".미리보기." + fmt))
        try:
            max_pages = 3
            raw_preview, clean_text, removed_stats, total_pages = formatted_file(
                file_path, fmt, self.options(), max_pages=max_pages)
            note = (
                f"\n\n... (미리보기는 처음 {min(max_pages, total_pages)}/{total_pages}쪽만 표시합니다)"
                if total_pages > max_pages
                else ""
            )
            top_removed = ", ".join(f"{k}({v}회)" for k, v in removed_stats.most_common(5))
            summary = (
                f"자동 삭제된 반복 머리말·꼬리말: 총 {sum(removed_stats.values())}건"
                + (f"  [주요 항목: {top_removed}]" if top_removed else "")
            )
            PreviewDialog(
                self.root,
                filename,
                raw_preview + note,
                clean_text + note,
                txt_path,
                removed_summary=("Markdown · PDF 원본 쪽번호 기준" if fmt == "md" else summary),
            )
        except Exception as e:
            messagebox.showerror("미리보기 오류", str(e))

    def start_conversion(self):
        if not self.input_files:
            messagebox.showwarning("알림", "변환·정리할 PDF 또는 TXT 파일을 먼저 추가해 주세요.")
            return

        self.stop.clear()
        self.stop_btn.configure(state="normal")
        self.start_btn.configure(state="disabled")
        self.progress["value"] = 0
        self.progress["maximum"] = len(self.input_files)
        formats = {"Markdown": ["md"], "TXT": ["txt"], "둘 다": ["md", "txt"]}[self.format_mode.get()]
        args = (tuple(self.input_files), self.output_dir.get(), self.options(), formats, self.opt_merge.get())
        threading.Thread(target=self._run_worker, args=args, daemon=True).start()

    def options(self):
        return dict(cache_dir=(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PDFMarkdown" / "cache_v8" if self.resume.get() else None), structure=self.structure.get(), paddle=self.ocr_mode.get()=="paddle", ocr_recheck=self.ocr_mode.get()=="scan", full_ocr=self.ocr_mode.get()=="all", fix_linebreaks=self.opt_linebreaks.get(), fix_spacing=self.opt_spacing.get(),
                    fix_punct=self.opt_punct.get(), remove_page_num=self.opt_pagenum.get(),
                    remove_headers_footers=self.opt_headers_footers.get(),
                    keep_page_markers=self.opt_keep_page_markers.get(),
                    custom_remove_lines=self._get_custom_remove_lines())

    def _run_worker(self, files, out_dir, options, formats, merge):
        stopped = False
        merged = {fmt: [] for fmt in formats}
        failures = 0
        used = {Path(p).resolve() for p in files}
        if merge:
            used.update(Path(out_dir, "통합_변환결과." + fmt).resolve() for fmt in formats)
        try:
            os.makedirs(out_dir, exist_ok=True)
            for i, src in enumerate(files, 1):
                for fmt in formats:
                    try:
                        if self.stop.is_set():
                            raise InterruptedConversion()
                        base = Path(self._build_output_path(src, out_dir)).with_suffix("." + fmt)
                        dest = base
                        n = 1
                        while dest.resolve() in used:
                            n += 1
                            dest = base.with_name(f"{base.stem}_{n}{base.suffix}")
                        used.add(dest.resolve())
                        report = None
                        if fmt == "md" and Path(src).suffix.lower() == ".pdf":
                            report = dest.with_name(dest.stem+"_검토.md")
                            suffix = 1
                            while report.resolve() in used:
                                suffix += 1
                                report = dest.with_name(f"{dest.stem}_검토_{suffix}.md")
                            used.add(report.resolve())
                        _, body, _, pages = formatted_file(src, fmt, options, progress=self.log,
                            assets=dest.with_name(dest.stem+"_images"), report_path=report, stop=self.stop)
                        if report:self.log(f"[품질 검토] {report.name}")
                        save_result(dest, body)
                        self.log(f"[완료] {dest.name} · {pages}쪽")
                        if merge:
                            merged[fmt].append(body if fmt == "md" else f"{Path(src).name}\n\n{body}")
                    except InterruptedConversion:
                        raise
                    except Exception as error:
                        failures += 1
                        self.log(f"[오류] {Path(src).name} ({fmt}): {error}")
                self.root.after(0, lambda v=i: self.progress.configure(value=v))
            for fmt, bodies in merged.items():
                if bodies:
                    dest = Path(out_dir, "통합_변환결과." + fmt)
                    if dest.resolve() in {Path(p).resolve() for p in files}:
                        raise ValueError("통합 저장 경로가 입력 파일과 같습니다. 다른 출력 폴더를 지정하세요.")
                    save_result(dest, "\n\n---\n\n".join(bodies))
                    self.log(f"[통합 저장] {dest.name}")
        except InterruptedConversion:
            stopped = True
            self.log("사용자 요청으로 중단했습니다.")
        except Exception as error:
            failures += 1
            self.log(f"[오류] {error}")
        finally:
            self.root.after(0, lambda: self.stop_btn.configure(state="disabled"))
            self.root.after(0, lambda: self.start_btn.configure(state="normal"))
            msg = f"오류 {failures}건 · 로그를 확인해 주세요." if failures else "변환 결과를 저장했습니다."
            if stopped:
                msg = "중단했습니다."
                if options.get("cache_dir"):msg += " 같은 파일과 설정으로 시작하면 저장된 쪽을 재사용합니다."
            self.root.after(0, lambda: messagebox.showinfo("변환 결과", msg))


def create_root():
    if HAS_TKDND and TkinterDnD is not None:
        try:
            return TkinterDnD.Tk()
        except Exception:
            pass
    return tk.Tk()


if __name__ == "__main__":
    root = create_root()
    app = PdfToTxtApp(root, initial_paths=sys.argv[1:])
    root.mainloop()

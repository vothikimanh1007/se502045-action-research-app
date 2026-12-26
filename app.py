import hashlib
import io
import json
import secrets
import time
import uuid
from datetime import datetime, timedelta

import gspread
import pandas as pd
import qrcode
import streamlit as st
from google.oauth2.service_account import Credentials
from gspread.exceptions import APIError

# ==============================================================================
# CẤU HÌNH CƠ BẢN
# ==============================================================================
st.set_page_config(
    page_title="SE 502045 — Quản lý Phiếu Hành động, Điểm danh & Quiz",
    page_icon="📘",
    layout="wide",
)

CLASS_OPTIONS = ["06", "07"]
SESSION_OPTIONS = [
    "T2-Ca1 (Điểm danh Thứ 2 — Ca 1)",
    "T2-Ca2 (Điểm danh Thứ 2 — Ca 2)",
    "T6-K1 (Offline 08:00–10:00)",
    "T6-K2 (Offline 10:00–12:00)",
    "CN-K3 (Online 12:45–15:20)",
]
UNIT_OPTIONS = [
    "Unit 1 (Tuần 1-2: Giới thiệu & Quy trình phần mềm)",
    "Unit 2 (Tuần 3-4: Agile/Scrum & Kỹ thuật yêu cầu)",
    "Unit 3 (Tuần 5-6: Mô hình hóa & Kiến trúc hệ thống)",
    "Unit 4 (Tuần 7-10: Thiết kế chi tiết & Cài đặt)",
    "Unit 5 (Tuần 11-12: Kiểm thử phần mềm)",
]

BONUS_CATEGORIES = [
    "Phát biểu xây dựng bài",
    "Phản biện nhóm / Đặt câu hỏi hay",
    "Hoàn thành AI-Audit nổi bật",
    "Hỗ trợ điều phối / Kỹ thuật ca học",
]

MAX_GROUPS = 12
TEST_MSSV = "1"

# Phân quyền Lớp trưởng cố định theo MSSV (có thể mở rộng thêm qua cột Role="monitor" trong Students)
MONITOR_CLASS_MAP = {
    "52500072": "06",  # Lớp trưởng Lớp 06: Nguyễn Trần Hoàn Mỹ
    "52500092": "07",  # Lớp trưởng Lớp 07: Nguyễn Đặng Bá Thành
}
DEFAULT_MONITORS = set(MONITOR_CLASS_MAP.keys())

QUIZ_WEEKS = [f"W{i:02d}" for i in range(1, 16)]
QUIZ_DURATION_MIN = 15

# Link khảo sát chính thức
SURVEY_COMPREHENSIVE_URL = "https://forms.gle/XghVDJ1wwiVZaMP86"
SURVEY_WEEKLY_URL = "https://forms.gle/ekW8xgZT9onF2h7b9"

ADMIN_USER = st.secrets.get("ADMIN_USER", "admin_tdtu")
ADMIN_PASSWORD = st.secrets.get("ADMIN_PASSWORD", "se502045@2026")
APP_BASE_URL = st.secrets.get("APP_BASE_URL", "").strip().rstrip("/")
CACHE_TTL_SECONDS = int(st.secrets.get("SHEETS_CACHE_TTL", 30))


def hash_password(pwd: str) -> str:
    return hashlib.sha256(pwd.strip().encode("utf-8")).hexdigest()


def now_dt() -> datetime:
    return datetime.now()


def now_str() -> str:
    return now_dt().strftime("%Y-%m-%d %H:%M:%S")


def normalize_class_code(val: str) -> str:
    s = str(val or "").strip().lstrip("'").replace("nan", "").replace("None", "")
    if s.isdigit() and len(s) == 1:
        return s.zfill(2)
    return s


def make_qr_bytes(url: str) -> bytes:
    """Tạo ảnh PNG QR code trực tiếp trong bộ nhớ."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=3,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F172A", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render_survey_cards(compact: bool = False):
    """Hiển thị link + mã QR cho 2 khảo sát Toàn diện & Hằng tuần."""
    if compact:
        st.markdown("### 📋 Khảo sát nhanh")
        st.markdown(
            f"- [Khảo sát toàn diện (Tuần 1 / 15)]({SURVEY_COMPREHENSIVE_URL})\n"
            f"- [Khảo sát hằng tuần]({SURVEY_WEEKLY_URL})"
        )
        with st.expander("📱 Hiện mã QR 2 khảo sát"):
            st.caption("Khảo sát toàn diện")
            st.image(make_qr_bytes(SURVEY_COMPREHENSIVE_URL), use_container_width=True)
            st.caption("Khảo sát hằng tuần")
            st.image(make_qr_bytes(SURVEY_WEEKLY_URL), use_container_width=True)
        return

    st.markdown("### 📋 Link & Mã QR Khảo sát (SE 502045)")
    col1, col2 = st.columns(2)
    with col1:
        st.info(
            "**1. Khảo sát Toàn diện** *(Trải nghiệm Học tập, AI & Tâm lý - Sức khỏe)*\n\n"
            f"Link: [{SURVEY_COMPREHENSIVE_URL}]({SURVEY_COMPREHENSIVE_URL})"
        )
        qr_comp = make_qr_bytes(SURVEY_COMPREHENSIVE_URL)
        st.image(qr_comp, caption="Quét mã QR — Khảo sát Toàn diện", width=220)
        st.download_button(
            "⬇️ Tải ảnh QR Khảo sát Toàn diện (PNG)",
            data=qr_comp,
            file_name="qr_khao_sat_toan_dien.png",
            mime="image/png",
            key="dl_qr_comp",
        )
    with col2:
        st.info(
            "**2. Khảo sát Hằng tuần** *(Theo dõi tiến trình & phản tư AI)*\n\n"
            f"Link: [{SURVEY_WEEKLY_URL}]({SURVEY_WEEKLY_URL})"
        )
        qr_week = make_qr_bytes(SURVEY_WEEKLY_URL)
        st.image(qr_week, caption="Quét mã QR — Khảo sát Hằng tuần", width=220)
        st.download_button(
            "⬇️ Tải ảnh QR Khảo sát Hằng tuần (PNG)",
            data=qr_week,
            file_name="qr_khao_sat_hang_tuan.png",
            mime="image/png",
            key="dl_qr_week",
        )


def _normalize_id_series(df: pd.DataFrame, col: str) -> pd.Series:
    if df is None or df.empty or col not in df.columns:
        return pd.Series(dtype=str)
    s = df[col].astype(str).str.strip().str.lstrip("'").replace({"nan": "", "None": ""})
    if col == "MaLop":
        s = s.apply(normalize_class_code)
    return s


def _filter_admin_df(df: pd.DataFrame, lop_filter: str, mssv_query: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()

    out = df.copy()
    if lop_filter != "Tất cả":
        if "MaLop" not in out.columns:
            return out.iloc[0:0]
        lop_series = _normalize_id_series(out, "MaLop")
        out = out[lop_series == str(lop_filter).strip()]

    q = (mssv_query or "").strip().lower()
    if q:
        if "MSSV" not in out.columns:
            return out.iloc[0:0]
        mssv_series = _normalize_id_series(out, "MSSV").str.lower()
        out = out[mssv_series.str.contains(q, regex=False)]

    return out


def _rows_to_df(rows: list) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    headers = [str(h).strip() for h in rows[0]]
    body = rows[1:]
    if not body:
        return pd.DataFrame(columns=headers)
    normalized_rows = []
    for r in body:
        padded = list(r) + [""] * max(0, len(headers) - len(r))
        normalized_rows.append(padded[: len(headers)])
    df = pd.DataFrame(normalized_rows, columns=headers)
    for col in ["ID", "MSSV", "MaLop", "MaNhom", "NhomDuocGopY", "SessionID", "Week"]:
        if col in df.columns:
            df[col] = _normalize_id_series(df, col)
    return df


def _call_with_retry(fn, retries: int = 3, base_delay: float = 1.5):
    for attempt in range(retries):
        try:
            return fn()
        except APIError as exc:
            if "429" in str(exc) and attempt < retries - 1:
                time.sleep(base_delay * (2 ** attempt))
                continue
            raise


# ==============================================================================
# KẾT NỐI GOOGLE SHEETS TRÊN DRIVE (CACHE TTL + BATCH READ)
# ==============================================================================
@st.cache_resource
def get_gspread_client():
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds_dict = dict(st.secrets["gcp_service_account"])
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    return gspread.authorize(creds)


def get_spreadsheet():
    return get_gspread_client().open_by_key(st.secrets["SHEET_ID"])


def invalidate_sheets_cache():
    load_tab_rows_cached.clear()
    load_tabs_batch_cached.clear()


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_tab_rows_cached(sheet_id: str, tab_name: str) -> list:
    def _op():
        ss = get_gspread_client().open_by_key(sheet_id)
        ws = ss.worksheet(tab_name)
        return ws.get_all_values()
    return _call_with_retry(_op)


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_tabs_batch_cached(sheet_id: str, tab_names: tuple) -> dict:
    """Đọc nhiều tab trong 1 request values_batch_get để tránh lỗi 429."""
    ranges = [f"{name}!A:Z" for name in tab_names]

    def _op():
        ss = get_gspread_client().open_by_key(sheet_id)
        resp = ss.values_batch_get(ranges)
        value_ranges = resp.get("valueRanges", [])
        result = {}
        for idx, name in enumerate(tab_names):
            vals = value_ranges[idx].get("values", []) if idx < len(value_ranges) else []
            result[name] = vals
        return result

    return _call_with_retry(_op)


def load_tab_df(tab_name: str) -> pd.DataFrame:
    rows = load_tab_rows_cached(str(st.secrets["SHEET_ID"]), tab_name)
    return _rows_to_df(rows)


def load_tabs_batch(tab_names: list) -> dict:
    raw_map = load_tabs_batch_cached(str(st.secrets["SHEET_ID"]), tuple(tab_names))
    return {name: _rows_to_df(raw_map.get(name, [])) for name in tab_names}


def append_row(tab_name: str, row_values: list):
    ws = get_spreadsheet().worksheet(tab_name)
    _call_with_retry(lambda: ws.append_row(row_values, value_input_option="USER_ENTERED"))
    invalidate_sheets_cache()


def update_row_by_id(tab_name: str, record_id: str, owner_mssv: str, updates_by_col_index: dict) -> bool:
    """Cập nhật dòng theo (ID + MSSV chủ sở hữu)."""
    ws = get_spreadsheet().worksheet(tab_name)
    rows = _call_with_retry(lambda: ws.get_all_values())
    if len(rows) <= 1:
        return False

    headers = rows[0]
    id_col = headers.index("ID") if "ID" in headers else 0
    mssv_col = headers.index("MSSV") if "MSSV" in headers else 1
    updated_col = headers.index("UpdatedAt") + 1 if "UpdatedAt" in headers else len(headers)

    target_id = str(record_id).strip().lstrip("'")
    target_mssv = str(owner_mssv).strip().lstrip("'")

    for row_idx in range(2, len(rows) + 1):
        row = rows[row_idx - 1]
        r_id = row[id_col].strip().lstrip("'") if id_col < len(row) else ""
        r_mssv = row[mssv_col].strip().lstrip("'") if mssv_col < len(row) else ""
        if r_id == target_id and r_mssv == target_mssv:
            for col_0, val in updates_by_col_index.items():
                if 0 <= col_0 < len(headers):
                    ws.update_cell(row_idx, col_0 + 1, val)
            if updated_col > 0:
                ws.update_cell(row_idx, updated_col, now_str())
            invalidate_sheets_cache()
            return True
    return False


def update_cell_by_id_admin(tab_name: str, record_id: str, updates_by_header: dict) -> bool:
    """Cập nhật bản ghi theo ID (dành cho Admin / Lớp trưởng theo phạm vi kiểm soát)."""
    ws = get_spreadsheet().worksheet(tab_name)
    rows = _call_with_retry(lambda: ws.get_all_values())
    if len(rows) <= 1:
        return False

    headers = rows[0]
    id_col = headers.index("ID") if "ID" in headers else (headers.index("SessionID") if "SessionID" in headers else 0)
    target_id = str(record_id).strip().lstrip("'")

    for row_idx in range(2, len(rows) + 1):
        row = rows[row_idx - 1]
        r_id = row[id_col].strip().lstrip("'") if id_col < len(row) else ""
        if r_id == target_id:
            for h_name, val in updates_by_header.items():
                if h_name in headers:
                    ws.update_cell(row_idx, headers.index(h_name) + 1, val)
            if "UpdatedAt" in headers:
                ws.update_cell(row_idx, headers.index("UpdatedAt") + 1, now_str())
            invalidate_sheets_cache()
            return True
    return False


def update_student_group(mssv: str, ma_lop: str, ma_nhom: str):
    ws = get_spreadsheet().worksheet("Students")
    rows = _call_with_retry(lambda: ws.get_all_values())
    if len(rows) <= 1:
        return
    headers = [str(h).strip() for h in rows[0]]
    mssv_col = headers.index("MSSV") if "MSSV" in headers else 0
    lop_col = headers.index("MaLop") + 1 if "MaLop" in headers else None
    nhom_col = headers.index("MaNhom") + 1 if "MaNhom" in headers else None
    upd_col = headers.index("UpdatedAt") + 1 if "UpdatedAt" in headers else None
    target = str(mssv).strip().lstrip("'")
    for row_idx in range(2, len(rows) + 1):
        row = rows[row_idx - 1]
        r_mssv = row[mssv_col].strip().lstrip("'") if mssv_col < len(row) else ""
        if r_mssv == target:
            if lop_col:
                ws.update_cell(row_idx, lop_col, f"'{normalize_class_code(ma_lop)}")
            if nhom_col:
                ws.update_cell(row_idx, nhom_col, f"'{ma_nhom}")
            if upd_col:
                ws.update_cell(row_idx, upd_col, now_str())
            invalidate_sheets_cache()
            return


def reset_student_password_to_default(mssv: str) -> bool:
    """Đặt lại mật khẩu sinh viên về rỗng (mặc định đăng nhập bằng MSSV)."""
    ws = get_spreadsheet().worksheet("Students")
    rows = _call_with_retry(lambda: ws.get_all_values())
    if len(rows) <= 1:
        return False
    headers = [str(h).strip() for h in rows[0]]
    mssv_col = headers.index("MSSV") if "MSSV" in headers else 0
    pwd_col = headers.index("PasswordHash") + 1 if "PasswordHash" in headers else None
    upd_col = headers.index("UpdatedAt") + 1 if "UpdatedAt" in headers else None
    target = str(mssv).strip().lstrip("'")
    for row_idx in range(2, len(rows) + 1):
        row = rows[row_idx - 1]
        r_mssv = row[mssv_col].strip().lstrip("'") if mssv_col < len(row) else ""
        if r_mssv == target:
            if pwd_col:
                _call_with_retry(lambda r=row_idx, c=pwd_col: ws.update_cell(r, c, ""))
            if upd_col:
                _call_with_retry(lambda r=row_idx, c=upd_col, t=now_str(): ws.update_cell(r, c, t))
            invalidate_sheets_cache()
            return True
    return False


def update_student_password(mssv: str, new_pwd_hash: str):
    ws = get_spreadsheet().worksheet("Students")
    rows = _call_with_retry(lambda: ws.get_all_values())
    if len(rows) <= 1:
        return
    headers = [str(h).strip() for h in rows[0]]
    mssv_col = headers.index("MSSV") if "MSSV" in headers else 0
    pwd_col = headers.index("PasswordHash") + 1 if "PasswordHash" in headers else None
    upd_col = headers.index("UpdatedAt") + 1 if "UpdatedAt" in headers else None
    target = str(mssv).strip().lstrip("'")
    for row_idx in range(2, len(rows) + 1):
        row = rows[row_idx - 1]
        r_mssv = row[mssv_col].strip().lstrip("'") if mssv_col < len(row) else ""
        if r_mssv == target:
            if pwd_col:
                ws.update_cell(row_idx, pwd_col, new_pwd_hash)
            if upd_col:
                ws.update_cell(row_idx, upd_col, now_str())
            invalidate_sheets_cache()
            return


# ==============================================================================
# KHỞI TẠO CÁC TAB MỚI (ĐIỂM DANH, ĐIỂM CỘNG, QUIZ) — CHỈ 1 LẦN / SESSION
# ==============================================================================
DIEM_DANH_PHIEN_HEADERS = [
    "SessionID", "NgayHoc", "CaHoc", "MaLopGoiY",
    "Token", "ExpiresAt", "IsOpen", "GhiChu", "CreatedAt",
]
DIEM_DANH_LOG_HEADERS = [
    "ID", "MSSV", "HoTen", "MaLop", "MaNhom",
    "SessionID", "NgayHoc", "CaHoc",
    "TrangThai", "MinhChungUrl", "MakeupRefDate", "GhiChu",
    "UpdatedBy", "UpdatedAt",
]
DIEM_CONG_HEADERS = [
    "ID", "MSSV", "HoTen", "MaLop", "MaNhom",
    "NgayHoc", "CaHoc", "LoaiDongGop", "NoiDung", "MinhChung",
    "SoDiem", "TrangThai", "GhiChuDuyet", "UpdatedBy", "UpdatedAt",
]
QUIZ_BANK_HEADERS = [
    "Week", "QNum", "Question", "OptA", "OptB", "OptC", "OptD",
    "CorrectOpt", "Explanation", "IsActive", "UpdatedAt",
]
QUIZ_ATTEMPTS_HEADERS = [
    "ID", "Week", "MSSV", "HoTen", "MaLop", "MaNhom",
    "AnswersJSON", "NumCorrect", "TotalQ", "Score10",
    "StartedAt", "SubmittedAt",
]


def init_workspace_tabs(force: bool = False):
    if st.session_state.get("_ws_tabs_ready") and not force:
        return
    try:
        ss = get_spreadsheet()
        existing_titles = {ws.title for ws in ss.worksheets()}
        specs = [
            ("DiemDanh_Phien", DIEM_DANH_PHIEN_HEADERS),
            ("DiemDanh_Log", DIEM_DANH_LOG_HEADERS),
            ("DiemCong_Requests", DIEM_CONG_HEADERS),
            ("Quiz_Bank", QUIZ_BANK_HEADERS),
            ("Quiz_Attempts", QUIZ_ATTEMPTS_HEADERS),
        ]
        for tab_name, headers in specs:
            if tab_name not in existing_titles:
                ws = ss.add_worksheet(title=tab_name, rows=1000, cols=max(len(headers), 10))
                _call_with_retry(lambda ws=ws, h=headers: ws.append_row(h, value_input_option="USER_ENTERED"))
        st.session_state["_ws_tabs_ready"] = True
    except APIError as exc:
        st.warning(f"Tạm hoãn kiểm tra tab do giới hạn quota (429): {exc}")


def get_student_role(row: pd.Series) -> str:
    mssv = str(row.get("MSSV", "")).strip().lstrip("'")
    if mssv in DEFAULT_MONITORS:
        return "monitor"
    raw_role = str(row.get("Role", "")).strip().lower()
    if raw_role in {"monitor", "loptruong", "lt"}:
        return "monitor"
    return "student"


def get_monitor_class_scope(user: dict) -> str:
    mssv = str(user.get("MSSV", "")).strip().lstrip("'")
    if mssv in MONITOR_CLASS_MAP:
        return MONITOR_CLASS_MAP[mssv]
    return normalize_class_code(user.get("MaLop", ""))


def set_quiz_week_active(week: str, is_open: bool) -> int:
    """Chỉ Admin gọi: bật/tắt toàn bộ câu hỏi của 1 tuần trong Quiz_Bank."""
    ws = get_spreadsheet().worksheet("Quiz_Bank")
    rows = _call_with_retry(lambda: ws.get_all_values())
    if len(rows) <= 1:
        return 0
    headers = [str(h).strip() for h in rows[0]]
    wk_col = headers.index("Week") if "Week" in headers else 0
    act_col = headers.index("IsActive") + 1 if "IsActive" in headers else None
    upd_col = headers.index("UpdatedAt") + 1 if "UpdatedAt" in headers else None
    if not act_col:
        return 0
    val = "TRUE" if is_open else "FALSE"
    changed = 0
    for r_idx in range(2, len(rows) + 1):
        row = rows[r_idx - 1]
        if wk_col < len(row) and row[wk_col].strip().upper() == week.upper():
            _call_with_retry(lambda r=r_idx, c=act_col, v=val: ws.update_cell(r, c, v))
            if upd_col:
                _call_with_retry(lambda r=r_idx, c=upd_col, t=now_str(): ws.update_cell(r, c, t))
            changed += 1
    invalidate_sheets_cache()
    return changed


# ==============================================================================
# SESSION
# ==============================================================================
if "user" not in st.session_state:
    st.session_state["user"] = None
if "is_admin" not in st.session_state:
    st.session_state["is_admin"] = False


# ==============================================================================
# FORM TỰ ĐIỂM DANH QUA QR CODE (?checkin=...&token=...)
# ==============================================================================
def render_qr_checkin_page(session_id: str, token: str):
    init_workspace_tabs()
    st.title("📲 Điểm danh theo phiên — SE 502045")

    tabs_data = load_tabs_batch(["DiemDanh_Phien", "Students", "DiemDanh_Log"])
    df_phien = tabs_data["DiemDanh_Phien"]
    match = df_phien[
        (df_phien["SessionID"].astype(str).str.strip() == session_id.strip())
        & (df_phien["Token"].astype(str).str.strip() == token.strip())
    ] if not df_phien.empty else pd.DataFrame()

    if match.empty:
        st.error("Mã QR không hợp lệ hoặc không tồn tại phiên điểm danh này.")
        if st.button("← Quay về trang đăng nhập"):
            st.query_params.clear()
            st.rerun()
        return

    phien = match.iloc[0]
    is_open = str(phien.get("IsOpen", "")).strip().upper() == "TRUE"
    exp_str = str(phien.get("ExpiresAt", "")).strip()
    is_expired = False
    if exp_str:
        try:
            is_expired = now_dt() > datetime.strptime(exp_str, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            is_expired = False

    st.info(
        f"**Phiên:** `{phien['SessionID']}` | **Ngày:** `{phien['NgayHoc']}` | "
        f"**Ca:** `{phien['CaHoc']}` | **Hạn:** `{exp_str or 'Không giới hạn'}`"
    )

    if not is_open or is_expired:
        st.warning("⛔ Phiên điểm danh này đã đóng hoặc đã hết thời hạn.")
        if st.button("← Quay về trang đăng nhập"):
            st.query_params.clear()
            st.rerun()
        return

    with st.form("qr_checkin_form", clear_on_submit=True):
        mssv_in = st.text_input("Mã số sinh viên (MSSV)", placeholder="Ví dụ: 52500028").strip()
        minh_chung = st.text_input(
            "Minh chứng (link ảnh selfie cụm bàn / ảnh Breakout Room / ghi chú vị trí ngồi)",
            placeholder="Dán link Google Drive/ảnh hoặc ghi chú xác nhận tại lớp",
        ).strip()
        ghi_chu = st.text_input("Ghi chú thêm (nếu đi chéo ca)", placeholder="Không bắt buộc").strip()
        submitted = st.form_submit_button("✅ Xác nhận Điểm danh", type="primary")

        if submitted:
            if not mssv_in:
                st.warning("Vui lòng nhập MSSV.")
            elif not minh_chung:
                st.warning("Vui lòng nhập minh chứng tham dự (link ảnh hoặc ghi chú).")
            else:
                df_sv = tabs_data["Students"]
                sv_row = df_sv[df_sv["MSSV"] == mssv_in] if not df_sv.empty else pd.DataFrame()
                if sv_row.empty:
                    st.error("Không tìm thấy MSSV trong danh sách lớp 06 / 07.")
                else:
                    sv = sv_row.iloc[0]
                    df_log = tabs_data["DiemDanh_Log"]
                    dup = df_log[
                        (df_log["SessionID"].astype(str).str.strip() == session_id.strip())
                        & (df_log["MSSV"] == mssv_in)
                        & (df_log["TrangThai"].astype(str).str.upper().isin(["CO_MAT", "BU_CN"]))
                    ] if not df_log.empty else pd.DataFrame()
                    if not dup.empty:
                        st.info(f"MSSV `{mssv_in}` đã điểm danh trong phiên này rồi.")
                    else:
                        append_row("DiemDanh_Log", [
                            str(uuid.uuid4())[:8],
                            mssv_in,
                            sv.get("HoTen", ""),
                            f"'{normalize_class_code(sv.get('MaLop', ''))}",
                            f"'{str(sv.get('MaNhom', '')).strip()}",
                            session_id,
                            str(phien.get("NgayHoc", "")),
                            str(phien.get("CaHoc", "")),
                            "CO_MAT",
                            minh_chung,
                            "",
                            ghi_chu,
                            "SELF_QR",
                            now_str(),
                        ])
                        st.success(
                            f"🎉 Điểm danh thành công: **{sv.get('HoTen', '')}** "
                            f"(`{mssv_in}` — Lớp `{normalize_class_code(sv.get('MaLop', ''))}`)."
                        )

    if st.button("← Quay về trang đăng nhập"):
        st.query_params.clear()
        st.rerun()


# ==============================================================================
# ĐĂNG NHẬP
# ==============================================================================
def render_login():
    st.title("📘 SE 502045 — Quản lý Phiếu Hành động, Điểm danh & Quiz")
    st.caption(
        "Hệ thống lưu trữ & quản lý Phiếu 1–3, Điểm danh QR theo phiên, Điểm cộng theo lớp & Quiz hằng tuần"
    )

    tab_sv, tab_admin, tab_ks = st.tabs([
        "👨‍🎓 Sinh viên đăng nhập",
        "👩‍🏫 Giảng viên (Admin)",
        "📋 Khảo sát & QR Code",
    ])

    with tab_sv:
        with st.form("sv_login_form"):
            mssv = st.text_input("Mã số sinh viên (MSSV)", placeholder="Ví dụ: 52500028").strip()
            pwd = st.text_input("Mật khẩu (mặc định là MSSV)", type="password").strip()
            if st.form_submit_button("Đăng nhập", type="primary"):
                if not mssv or not pwd:
                    st.warning("Vui lòng nhập đầy đủ MSSV và mật khẩu.")
                else:
                    df_sv = load_tab_df("Students")
                    match = df_sv[df_sv["MSSV"] == mssv] if not df_sv.empty else pd.DataFrame()
                    if match.empty:
                        st.error("Không tìm thấy MSSV trong danh sách lớp 06 / 07.")
                    else:
                        row = match.iloc[0]
                        stored_hash = str(row.get("PasswordHash", "")).strip()
                        if (stored_hash == "" and pwd == mssv) or (stored_hash == hash_password(pwd)):
                            st.session_state["user"] = {
                                "MSSV": row["MSSV"],
                                "HoTen": row.get("HoTen", ""),
                                "Email": row.get("Email", ""),
                                "MaLop": normalize_class_code(row.get("MaLop", "")),
                                "MaNhom": str(row.get("MaNhom", "")).strip(),
                                "Role": get_student_role(row),
                            }
                            st.session_state["is_admin"] = False
                            st.rerun()
                        else:
                            st.error("Mật khẩu không đúng. Nếu đã quên mật khẩu đã đổi, hãy báo GV reset.")

    with tab_admin:
        with st.form("admin_login_form"):
            a_user = st.text_input("Tài khoản giảng viên")
            a_pwd = st.text_input("Mật khẩu", type="password")
            if st.form_submit_button("Đăng nhập Admin"):
                if a_user == ADMIN_USER and a_pwd == ADMIN_PASSWORD:
                    st.session_state["is_admin"] = True
                    st.session_state["user"] = {"HoTen": "Giảng viên", "MSSV": "ADMIN", "Role": "admin"}
                    st.rerun()
                else:
                    st.error("Sai tài khoản hoặc mật khẩu Admin.")

    with tab_ks:
        render_survey_cards(compact=False)


# ==============================================================================
# XÁC NHẬN LỚP & NHÓM
# ==============================================================================
def render_group_registration(user: dict):
    mssv = str(user.get("MSSV", "")).strip()
    is_test_user = mssv == TEST_MSSV

    st.warning("⚠️ Vui lòng xác nhận **Mã lớp** và nhập **Số thứ tự nhóm** trước khi điền các phiếu.")
    st.subheader("Xác nhận Lớp & Đăng ký Nhóm")

    current_lop = normalize_class_code(user.get("MaLop", ""))
    default_lop_idx = CLASS_OPTIONS.index(current_lop) if current_lop in CLASS_OPTIONS else 0

    ma_lop = st.radio(
        "Bước 1 — Xác nhận bạn thuộc lớp mã nào?",
        options=CLASS_OPTIONS,
        index=default_lop_idx,
        horizontal=True,
        format_func=lambda x: f"Lớp mã {x}",
        key="reg_ma_lop",
    )

    if is_test_user:
        mode = st.radio(
            "Bước 2 (Tài khoản test MSSV `1`) — Kiểu chọn nhóm:",
            options=["Số thứ tự (tùy ý)", "Mã nhóm tự do"],
            horizontal=True,
            key="reg_test_mode",
        )
        if mode == "Số thứ tự (tùy ý)":
            so_nhom = st.number_input("Nhập số thứ tự nhóm:", min_value=1, step=1, value=1, key="reg_so_nhom_test")
            ma_nhom_preview = f"{ma_lop}{int(so_nhom):02d}"
            nhom_label = f"Nhóm {int(so_nhom)}"
        else:
            custom_group = st.text_input(
                "Nhập mã nhóm tùy ý:",
                value=str(user.get("MaNhom", "") or f"{ma_lop}99"),
                key="reg_custom_group",
            ).strip().upper()
            ma_nhom_preview = custom_group or f"{ma_lop}99"
            nhom_label = f"Nhóm tùy ý `{ma_nhom_preview}`"
    else:
        so_nhom = st.number_input(
            f"Bước 2 — Nhập số thứ tự nhóm trong lớp (1–{MAX_GROUPS}):",
            min_value=1,
            max_value=MAX_GROUPS,
            step=1,
            value=1,
            key="reg_so_nhom",
        )
        so_nhom_int = max(1, min(MAX_GROUPS, int(so_nhom)))
        ma_nhom_preview = f"{ma_lop}{so_nhom_int:02d}"
        nhom_label = f"Nhóm {so_nhom_int}"

    st.info(f"Mã nhóm chuẩn sẽ được lưu tự động: **`{ma_nhom_preview}`** ({nhom_label} của lớp mã {ma_lop})")
    confirm = st.checkbox(f"Tôi xác nhận mình thuộc **Lớp mã {ma_lop}** và **{nhom_label} (`{ma_nhom_preview}`)**.", key="reg_confirm")

    if st.button("Lưu thông tin nhóm", type="primary", key="reg_submit_btn"):
        if not confirm:
            st.error("Vui lòng tích chọn ô xác nhận trước khi lưu.")
        else:
            update_student_group(mssv, ma_lop, ma_nhom_preview)
            st.session_state["user"]["MaLop"] = ma_lop
            st.session_state["user"]["MaNhom"] = ma_nhom_preview
            st.success(f"Đã lưu thành công: Lớp {ma_lop} — Mã nhóm `{ma_nhom_preview}`!")
            st.rerun()


# ==============================================================================
# TAB QUIZ SINH VIÊN (CHỈ THẤY QUIZ ĐANG MỞ — ẨN ĐIỂM & ĐÁP ÁN)
# ==============================================================================
def render_student_quiz_tab(user: dict, df_qbank: pd.DataFrame, df_attempts: pd.DataFrame):
    st.subheader("📝 Quiz hằng tuần (Tự chấm — Ẩn điểm)")
    st.caption(
        f"20 câu trắc nghiệm 1 đáp án | Thời gian: **{QUIZ_DURATION_MIN} phút** | "
        "Không dùng tài liệu, không dùng AI. Điểm sẽ được công bố sau khi tất cả các lớp hoàn thành."
    )

    done_weeks = set(
        df_attempts[df_attempts["MSSV"] == user["MSSV"]]["Week"].astype(str).str.strip().tolist()
    ) if not df_attempts.empty else set()

    open_weeks = []
    badges = []
    for w in QUIZ_WEEKS:
        w_df = df_qbank[df_qbank["Week"].astype(str).str.strip() == w] if not df_qbank.empty else pd.DataFrame()
        if w_df.empty:
            continue
        is_open = w_df["IsActive"].astype(str).str.strip().str.upper().isin(["TRUE", "1", "YES"]).any()
        if is_open:
            open_weeks.append(w)
            if w in done_weeks:
                badges.append(f":blue[**● {w} (Đã nộp)**]")
            else:
                badges.append(f":green[**🔥 {w} — ĐANG MỞ**]")
        else:
            badges.append(f":gray[{w} (Đã đóng)]")

    if badges:
        st.markdown(" &nbsp;|&nbsp; ".join(badges))

    if not open_weeks:
        st.info("Hiện chưa có bài quiz nào được giảng viên mở.")
        return

    default_week = open_weeks[-1]
    sel_week = st.selectbox(
        "Chọn Quiz đang mở để làm bài",
        options=open_weeks,
        index=open_weeks.index(default_week),
        format_func=lambda w: f"✅ {w} — Đã nộp (chờ công bố)" if w in done_weeks else f"🔥 {w} — Đang mở",
        key="sv_quiz_week_highlight",
    )

    if sel_week in done_weeks:
        sub_row = df_attempts[
            (df_attempts["Week"].astype(str).str.strip() == sel_week)
            & (df_attempts["MSSV"] == user["MSSV"])
        ].iloc[0]
        st.success(
            f"✅ Bạn đã nộp **Quiz {sel_week}** lúc `{sub_row.get('SubmittedAt', '')}`. "
            "Điểm và đáp án được ẩn cho đến khi giảng viên công bố."
        )
        return

    q_df = df_qbank[df_qbank["Week"].astype(str).str.strip() == sel_week].copy()
    q_df["QNum_Int"] = pd.to_numeric(q_df["QNum"], errors="coerce").fillna(0).astype(int)
    q_df = q_df.sort_values("QNum_Int")

    timer_key = f"quiz_start_{user['MSSV']}_{sel_week}"
    if timer_key not in st.session_state:
        if st.button(f"▶️ Bắt đầu làm Quiz {sel_week} ({QUIZ_DURATION_MIN} phút)", type="primary"):
            st.session_state[timer_key] = now_str()
            st.rerun()
        return

    start_dt = datetime.strptime(st.session_state[timer_key], "%Y-%m-%d %H:%M:%S")
    remain_sec = max(0, QUIZ_DURATION_MIN * 60 - int((now_dt() - start_dt).total_seconds()))
    st.warning(f"⏱ Thời gian còn lại: **{remain_sec // 60:02d}:{remain_sec % 60:02d}**")

    with st.form(f"form_quiz_{sel_week}"):
        answers = {}
        for _, row in q_df.iterrows():
            qn = int(row["QNum_Int"])
            opts = {
                "A": str(row.get("OptA", "")),
                "B": str(row.get("OptB", "")),
                "C": str(row.get("OptC", "")),
                "D": str(row.get("OptD", "")),
            }
            choice = st.radio(
                f"**Câu {qn}.** {row.get('Question', '')}",
                options=["A", "B", "C", "D"],
                format_func=lambda k, o=opts: f"{k}. {o[k]}",
                index=None,
                key=f"q_{sel_week}_{qn}",
            )
            answers[str(qn)] = choice or ""

        if st.form_submit_button("✅ Nộp bài Quiz", type="primary"):
            num_correct = 0
            total_q = len(q_df)
            for _, row in q_df.iterrows():
                qn = str(int(row["QNum_Int"]))
                correct = str(row.get("CorrectOpt", "")).strip().upper()
                if answers.get(qn, "").upper() == correct:
                    num_correct += 1
            score_10 = round((num_correct / total_q) * 10.0, 2) if total_q > 0 else 0.0

            append_row("Quiz_Attempts", [
                str(uuid.uuid4())[:8],
                sel_week,
                user["MSSV"],
                user["HoTen"],
                f"'{normalize_class_code(user['MaLop'])}",
                f"'{user['MaNhom']}",
                json.dumps(answers, ensure_ascii=False),
                num_correct,
                total_q,
                score_10,
                st.session_state[timer_key],
                now_str(),
            ])
            del st.session_state[timer_key]
            st.success(
                f"Đã ghi nhận bài làm **Quiz {sel_week}**. "
                "Điểm sẽ được công bố sau khi tất cả các lớp hoàn thành."
            )
            st.rerun()


# ==============================================================================
# GIAO DIỆN SINH VIÊN (& LỚP TRƯỞNG PHỤ TRÁCH ĐIỂM CỘNG)
# ==============================================================================
def render_student_app():
    init_workspace_tabs()
    user = st.session_state["user"]
    is_monitor = user.get("Role", "student") == "monitor"

    with st.sidebar:
        role_badge = "⭐ Lớp trưởng" if is_monitor else "Sinh viên"
        st.markdown(f"### 👤 {user['HoTen']}")
        st.caption(f"Vai trò: **{role_badge}**")
        st.write(f"**MSSV:** `{user['MSSV']}`")
        st.write(f"**Lớp:** `{user['MaLop'] or 'Chưa xác nhận'}`")
        st.write(f"**Mã nhóm:** `{user['MaNhom'] or 'Chưa đăng ký'}`")
        st.divider()
        render_survey_cards(compact=True)
        st.divider()
        if st.button("🔄 Làm mới dữ liệu", use_container_width=True):
            invalidate_sheets_cache()
            st.rerun()
        with st.expander("🔑 Đổi mật khẩu"):
            np1 = st.text_input("Mật khẩu mới", type="password", key="np1")
            np2 = st.text_input("Nhập lại mật khẩu", type="password", key="np2")
            if st.button("Cập nhật mật khẩu"):
                if len(np1) >= 4 and np1 == np2:
                    update_student_password(user["MSSV"], hash_password(np1))
                    st.success("Đã đổi mật khẩu thành công!")
                else:
                    st.error("Mật khẩu phải >= 4 ký tự và nhập lại khớp nhau.")
        if st.button("Đăng xuất", use_container_width=True):
            st.session_state["user"] = None
            st.session_state["is_admin"] = False
            st.rerun()

    if not user["MaLop"] or not user["MaNhom"]:
        render_group_registration(user)
        return

    st.title("📘 Phiếu Hành động, Điểm danh & Quiz — SE 502045")
    st.caption(
        f"SV: **{user['HoTen']}** (`{user['MSSV']}`) | Lớp: **`{user['MaLop']}`** | "
        f"Nhóm: **`{user['MaNhom']}`** *(Cache {CACHE_TTL_SECONDS}s)*"
    )

    tabs_data = load_tabs_batch([
        "Phieu1_AI_Audit",
        "Phieu2_KhaoSat",
        "Phieu3_PhanBien",
        "DiemDanh_Log",
        "DiemCong_Requests",
        "Quiz_Bank",
        "Quiz_Attempts",
    ])
    df_p1 = tabs_data["Phieu1_AI_Audit"]
    df_p2 = tabs_data["Phieu2_KhaoSat"]
    df_p3 = tabs_data["Phieu3_PhanBien"]
    df_att = tabs_data["DiemDanh_Log"]
    df_bonus = tabs_data["DiemCong_Requests"]
    df_qbank = tabs_data["Quiz_Bank"]
    df_qatt = tabs_data["Quiz_Attempts"]

    my_p1 = df_p1[df_p1["MSSV"] == user["MSSV"]].copy() if not df_p1.empty else pd.DataFrame()
    my_p2 = df_p2[df_p2["MSSV"] == user["MSSV"]].copy() if not df_p2.empty else pd.DataFrame()
    my_p3 = df_p3[df_p3["MSSV"] == user["MSSV"]].copy() if not df_p3.empty else pd.DataFrame()
    my_att = df_att[df_att["MSSV"] == user["MSSV"]].copy() if not df_att.empty else pd.DataFrame()
    my_bonus = df_bonus[df_bonus["MSSV"] == user["MSSV"]].copy() if not df_bonus.empty else pd.DataFrame()
    my_qatt = df_qatt[df_qatt["MSSV"] == user["MSSV"]].copy() if not df_qatt.empty else pd.DataFrame()

    my_group_code = str(user.get("MaNhom", "")).strip().upper()
    if not df_p3.empty and "NhomDuocGopY" in df_p3.columns and my_group_code:
        target_series = df_p3["NhomDuocGopY"].astype(str).str.strip().str.lstrip("'").str.upper()
        p3_received = df_p3[target_series == my_group_code].copy()
    else:
        p3_received = pd.DataFrame()

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Phiếu 1", len(my_p1))
    c2.metric("Phiếu 2", len(my_p2))
    c3.metric("Phiếu 3 đã gửi", len(my_p3))
    c4.metric("Lượt điểm danh", len(my_att))
    c5.metric("Quiz đã nộp", len(my_qatt))

    t1, t2, t3, t_bonus, t_quiz, t4, t5 = st.tabs([
        "📝 Phiếu 1: AI-Audit Log",
        "🎤 Phiếu 2: Khảo sát thực tế",
        "🤝 Phiếu 3: Phản biện chặng",
        "📲 Điểm danh & Điểm cộng",
        "🧠 Quiz hằng tuần",
        "📋 Khảo sát & QR Code",
        "⚙️ Cập nhật nhóm",
    ])

    with t1:
        st.subheader("Thêm mới Phiếu 1 — Nhật ký kiểm chứng AI")
        with st.expander("💡 Hướng dẫn & Mẫu nhập Phiếu 1 (AI-Audit Log)"):
            st.markdown(
                "- **Tên bài tập / Chức năng:** `API Đặt phòng nhóm — Kiểm tra trùng lịch`\n"
                "- **1. Ý tưởng gốc:** `So sánh thời gian bắt đầu/kết thúc của phòng trước khi lưu DB, ưu tiên báo lỗi rõ ràng.`\n"
                "- **2. Prompt & AI output:** `Hỏi LLM viết hàm validate booking; AI trả về SQL raw không parameterized.`\n"
                "- **3. Điểm AI sai / thiếu:** `Dễ SQL injection và bỏ sót trường hợp booking giao nhau đúng phút biên.`\n"
                "- **4. Quyết định cuối:** `Dùng ORM query có tham số, viết unit test cho các ca trùng biên và ghi log vào docs/ai-log.md.`"
            )
        with st.form("form_p1", clear_on_submit=True):
            u = st.selectbox("Unit / Chặng", UNIT_OPTIONS, key="p1u")
            task = st.text_input("Tên bài tập / Chức năng phụ trách")
            orig = st.text_area("1. Ý tưởng gốc của tôi (Trước khi hỏi AI)")
            pr = st.text_area("2. Câu lệnh (Prompt) & Tóm tắt đầu ra của AI")
            err = st.text_area("3. Điểm AI sai / thiếu thực tế tôi phát hiện được")
            dec = st.text_area("4. Quyết định cuối cùng & Lý do chỉnh sửa")
            if st.form_submit_button("Lưu Phiếu 1", type="primary"):
                if not task or not orig:
                    st.warning("Vui lòng nhập Tên bài tập và Ý tưởng gốc.")
                else:
                    append_row("Phieu1_AI_Audit", [
                        str(uuid.uuid4())[:8], user["MSSV"], user["HoTen"],
                        f"'{user['MaLop']}", f"'{user['MaNhom']}",
                        u, task, orig, pr, err, dec, now_str()
                    ])
                    st.success("Đã lưu Phiếu 1 lên Google Sheets!")
                    st.rerun()
        if not my_p1.empty:
            show_p1 = [c for c in ["Unit", "TenBaiTap", "YTuongGoc", "DiemAISai", "QuyetDinhCuoi", "UpdatedAt"] if c in my_p1.columns]
            st.dataframe(my_p1[show_p1], use_container_width=True)

    with t2:
        st.subheader("Thêm mới Phiếu 2 — Khảo sát nhu cầu thực tế")
        with st.expander("💡 Hướng dẫn & Mẫu nhập Phiếu 2 (3 KHÔNG: Không Có/Không, Không giả định, Không thuật ngữ)"):
            st.markdown(
                "- **Đối tượng:** `Sinh viên năm 3 (Linh) — phỏng vấn sau giờ học`\n"
                "- **Q1:** `Tìm phòng trống sát giờ kiểm tra mất 10–15 phút vì phải mở từng lịch.`\n"
                "- **Q2:** `Chụp màn hình lịch cũ và nhắn hỏi nhóm bạn.`\n"
                "- **Q3:** `Không biết phòng nào vừa được hủy sau 15 phút giữ chỗ.`\n"
                "- **Q4:** `Danh sách phòng trống theo khung giờ hiện tại kèm nút giữ chỗ nhanh.`\n"
                "- **Đối chiếu Anti-AI:** `AI đoán SV cần bản đồ 3D; thực tế SV chỉ cần lọc nhanh theo sức chứa và giờ trống.`"
            )
        with st.form("form_p2", clear_on_submit=True):
            role = st.text_input("Đối tượng được hỏi (vai trò)")
            dt = st.date_input("Ngày thực hiện")
            q1 = st.text_area("Q1. Gần đây, khâu nào mất nhiều thời gian hoặc hay gặp rắc rối nhất?")
            q2 = st.text_area("Q2. Hiện tại anh/chị đang giải quyết vấn đề đó bằng cách nào?")
            q3 = st.text_area("Q3. Điều gì ở cách làm hiện tại khiến anh/chị thấy bất tiện nhất?")
            q4 = st.text_area("Q4. Nếu có công cụ hỗ trợ, kết quả nào thực sự giúp anh/chị nhẹ việc hơn?")
            diff = st.text_area("Đối chiếu Anti-AI: Điểm khác biệt giữa người dùng thật và dự đoán AI")
            if st.form_submit_button("Lưu Phiếu 2", type="primary"):
                if not role or not q1:
                    st.warning("Vui lòng nhập vai trò người được hỏi và câu trả lời Q1.")
                else:
                    append_row("Phieu2_KhaoSat", [
                        str(uuid.uuid4())[:8], user["MSSV"], user["HoTen"],
                        f"'{user['MaLop']}", f"'{user['MaNhom']}",
                        role, str(dt), q1, q2, q3, q4, diff, now_str()
                    ])
                    st.success("Đã lưu Phiếu 2 lên Google Sheets!")
                    st.rerun()
        if not my_p2.empty:
            show_p2 = [c for c in ["DoiTuongHoi", "NgayThucHien", "Q1_KhoKhan", "DoiChieuAI", "UpdatedAt"] if c in my_p2.columns]
            st.dataframe(my_p2[show_p2], use_container_width=True)

    with t3:
        st.subheader("Thêm mới Phiếu 3 — Phản biện & phản hồi đồng đẳng")
        with st.expander("💡 Hướng dẫn & Mẫu nhập Phiếu 3 (Phản biện chặng)"):
            st.markdown(
                "- **Mã nhóm được góp ý:** `0703`\n"
                "- **1. Điểm mạnh:** `Phân chia rõ actor (SV, thủ thư) và có bảng trạng thái đặt phòng.`\n"
                "- **2. Lỗ hổng / nghi ngờ AI:** `Chưa xử lý no-show sau 15 phút; mô tả acceptance criteria còn chung chung.`\n"
                "- **3. Đề xuất sửa ngay:** `Thêm luồng tự hủy giữ chỗ + 2 kịch bản Gherkin cho trường hợp trễ check-in.`"
            )
        with st.form("form_p3", clear_on_submit=True):
            u3 = st.selectbox("Unit / Chặng", UNIT_OPTIONS, key="p3u")
            target = st.text_input("Mã nhóm được góp ý (ví dụ: 0703 hoặc 0602)")
            s1 = st.text_area("1. Điểm mạnh nhất tôi thấy (Strength)")
            s2 = st.text_area("2. Lỗ hổng logic / nghi ngờ AI sao chép (Gap)")
            s3 = st.text_area("3. Hành động / câu hỏi đề xuất sửa ngay tuần tới")
            if st.form_submit_button("Lưu Phiếu 3", type="primary"):
                if not target or not s1:
                    st.warning("Vui lòng nhập Mã nhóm được góp ý và Điểm mạnh.")
                else:
                    clean_target = target.strip().upper().lstrip("'")
                    append_row("Phieu3_PhanBien", [
                        str(uuid.uuid4())[:8], user["MSSV"], user["HoTen"],
                        f"'{user['MaLop']}", f"'{user['MaNhom']}",
                        u3, f"'{clean_target}", s1, s2, s3, now_str()
                    ])
                    st.success(f"Đã lưu Phiếu 3 gửi đến nhóm `{clean_target}`!")
                    st.rerun()
        if not p3_received.empty:
            rec_cols = [c for c in ["Unit", "MaNhom", "DiemManh", "LoHongLogic", "DeXuatSua", "UpdatedAt"] if c in p3_received.columns]
            st.dataframe(p3_received[rec_cols].rename(columns={"MaNhom": "TuNhom"}), use_container_width=True)
        if not my_p3.empty:
            show_p3 = [c for c in ["Unit", "NhomDuocGopY", "DiemManh", "LoHongLogic", "DeXuatSua", "UpdatedAt"] if c in my_p3.columns]
            st.dataframe(my_p3[show_p3], use_container_width=True)

    with t_bonus:
        st.subheader("📲 Lịch sử điểm danh của tôi")
        if my_att.empty:
            st.info("Bạn chưa có lượt điểm danh nào.")
        else:
            att_cols = [c for c in ["NgayHoc", "CaHoc", "TrangThai", "MakeupRefDate", "MinhChungUrl", "UpdatedAt"] if c in my_att.columns]
            st.dataframe(my_att[att_cols], use_container_width=True)

        st.divider()
        st.subheader("⭐ Tự khai báo điểm cộng")
        with st.form("form_bonus", clear_on_submit=True):
            b_col1, b_col2 = st.columns(2)
            with b_col1:
                b_date = st.date_input("Ngày học phát sinh điểm cộng", key="b_date")
                b_ca = st.selectbox("Ca học", SESSION_OPTIONS, key="b_ca")
            with b_col2:
                b_type = st.selectbox("Loại đóng góp", BONUS_CATEGORIES, key="b_type")
                b_pts = st.number_input("Điểm đề xuất", min_value=0.25, max_value=2.0, step=0.25, value=0.5, key="b_pts")
            b_content = st.text_area("Nội dung tóm tắt (1–2 câu)", key="b_content")
            b_proof = st.text_input("Minh chứng (link ảnh/docs hoặc ghi chú)", key="b_proof")
            if st.form_submit_button("Gửi request điểm cộng", type="primary"):
                if not b_content.strip() or not b_proof.strip():
                    st.warning("Vui lòng nhập đầy đủ Nội dung và Minh chứng.")
                else:
                    append_row("DiemCong_Requests", [
                        str(uuid.uuid4())[:8], user["MSSV"], user["HoTen"],
                        f"'{user['MaLop']}", f"'{user['MaNhom']}",
                        str(b_date), b_ca, b_type, b_content.strip(), b_proof.strip(),
                        b_pts, "CHO_LOP_TRUONG", "", user["MSSV"], now_str(),
                    ])
                    st.success("Đã gửi request điểm cộng!")
                    st.rerun()

        if not my_bonus.empty:
            b_cols = [c for c in ["NgayHoc", "CaHoc", "LoaiDongGop", "SoDiem", "TrangThai", "GhiChuDuyet", "UpdatedAt"] if c in my_bonus.columns]
            st.dataframe(my_bonus[b_cols], use_container_width=True)

        if is_monitor:
            monitor_lop = get_monitor_class_scope(user)
            st.divider()
            st.markdown(f"### 👑 Bảng quản lý Điểm cộng Lớp `{monitor_lop}` *(Quyền Lớp trưởng)*")
            if not df_bonus.empty and "MaLop" in df_bonus.columns:
                bonus_lop_norm = df_bonus["MaLop"].apply(normalize_class_code)
                class_bonus = df_bonus[bonus_lop_norm == monitor_lop].copy()
            else:
                class_bonus = pd.DataFrame()
            if class_bonus.empty:
                st.info(f"Hiện chưa có request điểm cộng nào từ sinh viên lớp `{monitor_lop}`.")
            else:
                st.dataframe(class_bonus, use_container_width=True)
                with st.expander("✏️ Confirm / Cập nhật request điểm cộng của lớp"):
                    req_ids = class_bonus["ID"].astype(str).tolist()
                    sel_req = st.selectbox("Chọn mã request (ID)", req_ids, key="mon_sel_req")
                    cur_r = class_bonus[class_bonus["ID"].astype(str) == sel_req].iloc[0]
                    with st.form("mon_update_bonus"):
                        st.write(f"**SV:** {cur_r.get('HoTen', '')} (`{cur_r.get('MSSV', '')}`) — **{cur_r.get('LoaiDongGop', '')}**")
                        st.write(f"**Minh chứng:** {cur_r.get('MinhChung', '')}")
                        new_status = st.selectbox("Trạng thái", ["DA_GHI_NHAN", "CAN_KIEM_TRA", "TU_CHOI"], key="mon_new_status")
                        new_pts = st.number_input("Số điểm chốt", min_value=0.0, max_value=5.0, step=0.25, value=float(cur_r.get("SoDiem", 0.5) or 0.5), key="mon_new_pts")
                        new_note = st.text_input("Ghi chú", value=str(cur_r.get("GhiChuDuyet", "")), key="mon_new_note")
                        if st.form_submit_button("Lưu cập nhật điểm cộng", type="primary"):
                            ok = update_cell_by_id_admin(
                                "DiemCong_Requests",
                                sel_req,
                                {
                                    "TrangThai": new_status,
                                    "SoDiem": new_pts,
                                    "GhiChuDuyet": new_note.strip(),
                                    "UpdatedBy": f"LT_{user['MSSV']}",
                                },
                            )
                            if ok:
                                st.success(f"Đã cập nhật request `{sel_req}`!")
                                st.rerun()
                st.download_button(
                    f"⬇️ Tải CSV Điểm cộng Lớp {monitor_lop}",
                    class_bonus.to_csv(index=False).encode("utf-8-sig"),
                    f"DiemCong_Lop{monitor_lop}.csv",
                    "text/csv",
                )

    with t_quiz:
        render_student_quiz_tab(user, df_qbank, df_qatt)

    with t4:
        render_survey_cards(compact=False)

    with t5:
        render_group_registration(user)


# ==============================================================================
# GIAO DIỆN GIẢNG VIÊN (ADMIN)
# ==============================================================================
def render_admin_quiz_tab(df_qbank: pd.DataFrame, df_attempts: pd.DataFrame, lop_filter: str):
    st.subheader("📊 Quản lý Quiz, Mở/Đóng tuần, Histogram & Xuất điểm")

    # 1. Bật/tắt quiz theo tuần (chỉ Admin)
    st.markdown("#### 1. Mở / Đóng Quiz theo tuần (Chỉ Giảng viên)")
    c_wk, c_on, c_off = st.columns([2, 1, 1])
    with c_wk:
        adm_wk = st.selectbox("Chọn tuần", QUIZ_WEEKS, key="adm_toggle_quiz_wk")
    with c_on:
        if st.button("🟢 Mở Quiz tuần này", type="primary", use_container_width=True):
            n = set_quiz_week_active(adm_wk, True)
            st.success(f"Đã mở {adm_wk} ({n} câu hỏi).")
            st.rerun()
    with c_off:
        if st.button("🔒 Đóng Quiz tuần này", use_container_width=True):
            n = set_quiz_week_active(adm_wk, False)
            st.success(f"Đã đóng {adm_wk} ({n} câu hỏi).")
            st.rerun()

    # 2. Nạp CSV câu hỏi vào Quiz_Bank
    with st.expander("➕ Nạp câu hỏi Quiz từ CSV vào Quiz_Bank"):
        st.caption("Cột bắt buộc: `Week, QNum, Question, OptA, OptB, OptC, OptD, CorrectOpt, Explanation, IsActive`")
        up_csv = st.file_uploader("Chọn file CSV", type=["csv"], key="adm_quiz_csv")
        if up_csv is not None and st.button("Nạp vào Quiz_Bank", type="primary"):
            imp_df = pd.read_csv(up_csv).fillna("")
            ws = get_spreadsheet().worksheet("Quiz_Bank")
            rows_to_add = []
            for _, r in imp_df.iterrows():
                rows_to_add.append([
                    str(r.get("Week", "")).strip().upper(),
                    str(r.get("QNum", "")).strip(),
                    str(r.get("Question", "")).strip(),
                    str(r.get("OptA", "")).strip(),
                    str(r.get("OptB", "")).strip(),
                    str(r.get("OptC", "")).strip(),
                    str(r.get("OptD", "")).strip(),
                    str(r.get("CorrectOpt", "")).strip().upper(),
                    str(r.get("Explanation", "")).strip(),
                    str(r.get("IsActive", "FALSE")).strip().upper(),
                    now_str(),
                ])
            _call_with_retry(lambda: ws.append_rows(rows_to_add, value_input_option="USER_ENTERED"))
            invalidate_sheets_cache()
            st.success(f"Đã nạp {len(rows_to_add)} câu hỏi vào `Quiz_Bank`.")
            st.rerun()

    if df_attempts.empty:
        st.info("Chưa có lượt nộp quiz nào.")
        return

    view_att = df_attempts.copy()
    if lop_filter != "Tất cả" and "MaLop" in view_att.columns:
        view_att = view_att[view_att["MaLop"].apply(normalize_class_code) == lop_filter]

    weeks_done = ["Tất cả"] + sorted(view_att["Week"].astype(str).unique().tolist()) if not view_att.empty else ["Tất cả"]
    wk_sel = st.selectbox("Lọc theo tuần", weeks_done, key="adm_quiz_wk_filter")
    if wk_sel != "Tất cả" and not view_att.empty:
        view_att = view_att[view_att["Week"].astype(str) == wk_sel]

    st.markdown("#### 2. Bảng điểm bài nộp")
    show_cols = [c for c in ["Week", "MSSV", "HoTen", "MaLop", "MaNhom", "NumCorrect", "TotalQ", "Score10", "SubmittedAt"] if c in view_att.columns]
    st.dataframe(view_att[show_cols], use_container_width=True)
    st.download_button(
        f"⬇️ Tải điểm Quiz ({wk_sel}) CSV",
        view_att[show_cols].to_csv(index=False).encode("utf-8-sig"),
        f"Diem_Quiz_{wk_sel}.csv",
        "text/csv",
    )

    st.divider()
    st.markdown(f"#### 3. Histogram phân bố điểm — Quiz {wk_sel}")
    score_series = pd.to_numeric(view_att["Score10"], errors="coerce").dropna() if "Score10" in view_att.columns else pd.Series(dtype=float)
    if not score_series.empty:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Số bài nộp", len(score_series))
        m2.metric("Điểm TB", f"{score_series.mean():.2f}")
        m3.metric("Cao nhất", f"{score_series.max():.2f}")
        m4.metric("Thấp nhất", f"{score_series.min():.2f}")
        bins = list(range(0, 11, 1))
        labels = [f"{i}-{i+1}" for i in range(0, 10)]
        hist_counts = (
            pd.cut(score_series, bins=bins, labels=labels, include_lowest=True, right=True)
            .value_counts()
            .reindex(labels, fill_value=0)
        )
        st.bar_chart(hist_counts)
    else:
        st.info("Chưa có dữ liệu điểm hợp lệ để vẽ histogram.")

    if wk_sel != "Tất cả" and not df_qbank.empty and "AnswersJSON" in view_att.columns:
        q_week = df_qbank[df_qbank["Week"].astype(str).str.strip() == wk_sel].copy()
        if not q_week.empty and not view_att.empty:
            st.markdown(f"#### 4. Tỷ lệ trả lời đúng theo từng câu ({wk_sel})")
            parsed_ans = []
            for raw_j in view_att["AnswersJSON"].tolist():
                try:
                    parsed_ans.append(json.loads(raw_j) if raw_j else {})
                except Exception:
                    parsed_ans.append({})
            q_stats = []
            for _, qr in q_week.iterrows():
                qn = str(int(pd.to_numeric(qr["QNum"], errors="coerce")))
                correct_opt = str(qr.get("CorrectOpt", "")).strip().upper()
                n_right = sum(1 for a in parsed_ans if str(a.get(qn, "")).upper() == correct_opt)
                pct = round((n_right / len(parsed_ans)) * 100, 1) if parsed_ans else 0.0
                q_stats.append({"Câu": f"Q{int(qn):02d}", "Đúng (%)": pct})
            df_qstat = pd.DataFrame(q_stats).sort_values("Câu")
            st.bar_chart(df_qstat.set_index("Câu")["Đúng (%)"])
            hard_qs = df_qstat[df_qstat["Đúng (%)"] < 50.0]
            if not hard_qs.empty:
                st.warning("⚠️ Câu có tỷ lệ đúng < 50%: " + ", ".join(hard_qs["Câu"].tolist()))

    st.divider()
    st.markdown("#### 5. Bảng tổng hợp Quá trình 1 (10% = TB cộng các bài quiz)")
    tmp = df_attempts.copy()
    if lop_filter != "Tất cả" and "MaLop" in tmp.columns:
        tmp = tmp[tmp["MaLop"].apply(normalize_class_code) == lop_filter]
    tmp["Score10"] = pd.to_numeric(tmp["Score10"], errors="coerce").fillna(0.0)
    piv = tmp.pivot_table(index=["MSSV", "HoTen", "MaLop"], columns="Week", values="Score10", aggfunc="max").reset_index()
    week_cols = [c for c in piv.columns if c not in ["MSSV", "HoTen", "MaLop"]]
    piv["TB_Quiz"] = piv[week_cols].mean(axis=1).round(2)
    piv["Diem_QT1_10pct"] = (piv["TB_Quiz"] * 0.10).round(3)
    st.dataframe(piv, use_container_width=True)
    st.download_button(
        "⬇️ Tải Bảng tổng hợp Quiz QT1 (CSV)",
        piv.to_csv(index=False).encode("utf-8-sig"),
        "TongHop_Diem_Quiz_QT1.csv",
        "text/csv",
    )


def render_admin_app():
    init_workspace_tabs()
    with st.sidebar:
        st.markdown("### 👩‍🏫 Giảng viên (Admin)")
        render_survey_cards(compact=True)
        st.divider()
        if st.button("🔄 Tải lại dữ liệu Sheets", use_container_width=True):
            invalidate_sheets_cache()
            st.rerun()
        if st.button("Đăng xuất", use_container_width=True):
            st.session_state["user"] = None
            st.session_state["is_admin"] = False
            st.rerun()

    st.title("📊 Bảng điều khiển Giảng viên — SE 502045")
    st.caption(f"Đọc gộp 1 batch/lần • Cache TTL: **{CACHE_TTL_SECONDS}s**")

    all_tabs = [
        "Students",
        "Phieu1_AI_Audit",
        "Phieu2_KhaoSat",
        "Phieu3_PhanBien",
        "DiemDanh_Phien",
        "DiemDanh_Log",
        "DiemCong_Requests",
        "Quiz_Bank",
        "Quiz_Attempts",
    ]
    try:
        tabs_data = load_tabs_batch(all_tabs)
    except Exception as exc:
        st.error(f"Không tải được dữ liệu batch từ Sheets: {exc}")
        tabs_data = {name: pd.DataFrame() for name in all_tabs}

    raw_sv = tabs_data["Students"]
    raw_p1 = tabs_data["Phieu1_AI_Audit"]
    raw_p2 = tabs_data["Phieu2_KhaoSat"]
    raw_p3 = tabs_data["Phieu3_PhanBien"]
    raw_phien = tabs_data["DiemDanh_Phien"]
    raw_att = tabs_data["DiemDanh_Log"]
    raw_bonus = tabs_data["DiemCong_Requests"]
    raw_qbank = tabs_data["Quiz_Bank"]
    raw_qatt = tabs_data["Quiz_Attempts"]

    detected_classes = sorted({c for c in _normalize_id_series(raw_sv, "MaLop").tolist() if c})
    class_options = ["Tất cả"] + (detected_classes or ["06", "07"])

    col_lop, col_mssv = st.columns([1, 2])
    with col_lop:
        lop_filter = st.selectbox("Lọc theo Mã lớp", class_options)
    with col_mssv:
        mssv_query = st.text_input("Tìm theo MSSV", placeholder="Nhập MSSV hoặc một phần mã")

    df_sv = _filter_admin_df(raw_sv, lop_filter, mssv_query)
    df_p1 = _filter_admin_df(raw_p1, lop_filter, mssv_query)
    df_p2 = _filter_admin_df(raw_p2, lop_filter, mssv_query)
    df_p3 = _filter_admin_df(raw_p3, lop_filter, mssv_query)
    df_bonus_f = _filter_admin_df(raw_bonus, lop_filter, mssv_query)

    # Thống kê tổng quan toàn app (Admin)
    st.markdown("### 📈 Dashboard thống kê tổng quan toàn app")
    s1, s2, s3, s4, s5, s6 = st.columns(6)
    s1.metric("SV (đang lọc)", len(df_sv))
    s2.metric("Phiếu 1–3", len(df_p1) + len(df_p2) + len(df_p3))
    s3.metric("Phiên điểm danh", len(raw_phien))
    s4.metric("Log điểm danh", len(raw_att))
    s5.metric("Req điểm cộng", len(df_bonus_f))
    s6.metric("Bài Quiz đã nộp", len(raw_qatt))

    with st.expander("📊 Biểu đồ tổng hợp hoạt động toàn app", expanded=False):
        gc1, gc2 = st.columns(2)
        with gc1:
            summary_counts = pd.Series({
                "Phiếu 1": len(df_p1),
                "Phiếu 2": len(df_p2),
                "Phiếu 3": len(df_p3),
                "Điểm danh": len(raw_att),
                "Điểm cộng": len(df_bonus_f),
                "Quiz nộp": len(raw_qatt),
            })
            st.bar_chart(summary_counts)
        with gc2:
            if not raw_att.empty and "CaHoc" in raw_att.columns:
                st.caption("Số lượt điểm danh theo ca học (gồm T2-Ca1, T2-Ca2)")
                st.bar_chart(raw_att["CaHoc"].value_counts())
            else:
                st.info("Chưa có dữ liệu điểm danh theo ca học.")

    ta, t_att, t_bon, t_quiz, tb, tc, td, te = st.tabs([
        "Students & Nhóm",
        "📲 Điểm danh QR & Vắng Real-time",
        "⭐ Điểm cộng (2 lớp)",
        "🧠 Quiz & Xuất điểm",
        "Phiếu 1",
        "Phiếu 2",
        "Phiếu 3",
        "📋 Khảo sát & QR Code",
    ])

    with ta:
        st.dataframe(df_sv, use_container_width=True)
        with st.expander("🔑 Reset mật khẩu sinh viên về mặc định (MSSV)"):
            with st.form("admin_reset_sv_pwd_form"):
                rst_mssv = st.text_input("MSSV cần reset", placeholder="Ví dụ: 52500072").strip()
                if st.form_submit_button("🔄 Reset mật khẩu", type="primary"):
                    if not rst_mssv:
                        st.warning("Vui lòng nhập MSSV.")
                    elif reset_student_password_to_default(rst_mssv):
                        st.success(f"Đã reset mật khẩu của MSSV `{rst_mssv}` về mặc định.")
                        st.rerun()
                    else:
                        st.error(f"Không tìm thấy MSSV `{rst_mssv}`.")
        st.download_button("Tải Students CSV", df_sv.to_csv(index=False).encode("utf-8-sig"), "students_export.csv", "text/csv")

    with t_att:
        st.subheader("1. Tạo phiên & Mã QR Điểm danh")
        with st.form("create_session_form"):
            sc1, sc2, sc3, sc4 = st.columns(4)
            with sc1:
                s_date = st.date_input("Ngày học", key="adm_s_date")
            with sc2:
                s_ca = st.selectbox("Ca học", SESSION_OPTIONS, key="adm_s_ca")
            with sc3:
                s_lop = st.selectbox("Mã lớp gợi ý", ["06", "07", "ALL"], key="adm_s_lop")
            with sc4:
                s_mins = st.number_input("Thời hạn mở QR (phút)", min_value=5, max_value=240, value=30, key="adm_s_mins")
            s_note = st.text_input("Ghi chú phiên", placeholder="VD: Tuần 2 — Agile & Scrum")
            if st.form_submit_button("➕ Tạo phiên & Sinh mã QR", type="primary"):
                sid = f"{str(s_date).replace('-', '')}_{s_ca.split()[0]}_{uuid.uuid4().hex[:4].upper()}"
                tok = secrets.token_hex(4).upper()
                exp_at = (now_dt() + timedelta(minutes=int(s_mins))).strftime("%Y-%m-%d %H:%M:%S")
                append_row("DiemDanh_Phien", [sid, str(s_date), s_ca, s_lop, tok, exp_at, "TRUE", s_note.strip(), now_str()])
                st.success(f"Đã tạo phiên `{sid}`!")
                st.rerun()

        st.divider()
        st.subheader("2. Đối chiếu danh sách vắng Real-time")
        if raw_phien.empty:
            st.info("Chưa có phiên điểm danh nào.")
        else:
            phien_ids = raw_phien["SessionID"].astype(str).tolist()[::-1]
            c_sel, c_ref = st.columns([3, 1])
            with c_sel:
                sel_sid = st.selectbox("Chọn phiên", phien_ids, key="adm_sel_sid")
            with c_ref:
                st.write("")
                st.write("")
                if st.button("🔄 Refresh real-time", use_container_width=True):
                    invalidate_sheets_cache()
                    st.rerun()

            cur_p = raw_phien[raw_phien["SessionID"] == sel_sid].iloc[0]
            base_url = APP_BASE_URL or st.text_input("Đường dẫn gốc Streamlit App", placeholder="https://ten-app.streamlit.app", key="adm_base_url_input").strip().rstrip("/")
            qr_url = f"{base_url}/?checkin={sel_sid}&token={cur_p['Token']}" if base_url else f"?checkin={sel_sid}&token={cur_p['Token']}"

            qc1, qc2 = st.columns([1, 2])
            with qc1:
                qr_png = make_qr_bytes(qr_url)
                st.image(qr_png, caption=f"QR phiên {sel_sid}", width=220)
                st.download_button("⬇️ Tải ảnh QR (PNG)", data=qr_png, file_name=f"qr_{sel_sid}.png", mime="image/png")
            with qc2:
                st.write(f"**Link:** `{qr_url}`")
                b_open, b_close = st.columns(2)
                with b_open:
                    if st.button("🔓 Mở lại phiên"):
                        update_cell_by_id_admin("DiemDanh_Phien", sel_sid, {"IsOpen": "TRUE"})
                        st.rerun()
                with b_close:
                    if st.button("🔒 Khóa phiên ngay"):
                        update_cell_by_id_admin("DiemDanh_Phien", sel_sid, {"IsOpen": "FALSE"})
                        st.rerun()

            sess_logs = raw_att[raw_att["SessionID"] == sel_sid].copy() if not raw_att.empty else pd.DataFrame()
            present_set = set(sess_logs[sess_logs["TrangThai"].astype(str).str.upper().isin(["CO_MAT", "BU_CN"])]["MSSV"].tolist()) if not sess_logs.empty else set()
            base_roster = raw_sv.copy()
            if lop_filter != "Tất cả":
                base_roster = base_roster[base_roster["MaLop"] == lop_filter]
            absent_df = base_roster[~base_roster["MSSV"].isin(present_set)].copy() if not base_roster.empty else pd.DataFrame()
            absent_06 = absent_df[absent_df["MaLop"] == "06"] if not absent_df.empty else pd.DataFrame()
            absent_07 = absent_df[absent_df["MaLop"] == "07"] if not absent_df.empty else pd.DataFrame()

            tab_v06, tab_v07, tab_comat = st.tabs([
                f"❌ Vắng Lớp 06 ({len(absent_06)})",
                f"❌ Vắng Lớp 07 ({len(absent_07)})",
                f"✅ Đã có mặt ({len(sess_logs)})",
            ])
            show_sv_cols = [c for c in ["MSSV", "HoTen", "MaLop", "MaNhom", "Email"] if c in absent_df.columns]
            with tab_v06:
                st.dataframe(absent_06[show_sv_cols] if not absent_06.empty else absent_06, use_container_width=True)
                st.download_button("⬇️ Tải DS Vắng Lớp 06 (CSV)", (absent_06[show_sv_cols] if not absent_06.empty else absent_06).to_csv(index=False).encode("utf-8-sig"), f"Vang_Lop06_{sel_sid}.csv", "text/csv")
            with tab_v07:
                st.dataframe(absent_07[show_sv_cols] if not absent_07.empty else absent_07, use_container_width=True)
                st.download_button("⬇️ Tải DS Vắng Lớp 07 (CSV)", (absent_07[show_sv_cols] if not absent_07.empty else absent_07).to_csv(index=False).encode("utf-8-sig"), f"Vang_Lop07_{sel_sid}.csv", "text/csv")
            with tab_comat:
                st.dataframe(sess_logs, use_container_width=True)

            if st.button("📌 Chốt danh sách VẮNG vào DiemDanh_Log"):
                existing_all = set(sess_logs["MSSV"].tolist()) if not sess_logs.empty else set()
                added = 0
                for _, r in absent_df.iterrows():
                    if r["MSSV"] not in existing_all:
                        append_row("DiemDanh_Log", [
                            str(uuid.uuid4())[:8], r["MSSV"], r.get("HoTen", ""),
                            f"'{r.get('MaLop', '')}", f"'{r.get('MaNhom', '')}",
                            sel_sid, str(cur_p["NgayHoc"]), str(cur_p["CaHoc"]),
                            "VANG", "", "", "Chốt vắng cuối phiên", "ADMIN", now_str(),
                        ])
                        added += 1
                st.success(f"Đã ghi {added} bản ghi VẮNG.")
                st.rerun()

        st.divider()
        st.subheader("3. Cập nhật bù Chủ nhật (VANG → BU_CN)")
        vang_logs = raw_att[raw_att["TrangThai"].astype(str).str.upper() == "VANG"].copy() if not raw_att.empty else pd.DataFrame()
        if vang_logs.empty:
            st.info("Không có bản ghi VANG nào cần cập nhật bù.")
        else:
            st.dataframe(vang_logs, use_container_width=True)
            with st.form("makeup_cn_form"):
                sel_log_id = st.selectbox("Chọn ID bản ghi VANG", vang_logs["ID"].astype(str).tolist())
                mk_date = st.date_input("Ngày học bù Chủ nhật", key="adm_mk_date")
                mk_note = st.text_input("Ghi chú bù", value="Đã tham gia ca bù CN (12:45–15:20)")
                if st.form_submit_button("✅ Đổi trạng thái sang BU_CN", type="primary"):
                    if update_cell_by_id_admin("DiemDanh_Log", sel_log_id, {"TrangThai": "BU_CN", "MakeupRefDate": str(mk_date), "GhiChu": mk_note.strip(), "UpdatedBy": "ADMIN"}):
                        st.success(f"Đã cập nhật `{sel_log_id}` sang `BU_CN`.")
                        st.rerun()

    with t_bon:
        st.subheader("Tổng hợp Điểm cộng (Lớp 06 & 07)")
        if df_bonus_f.empty:
            st.info("Chưa có request điểm cộng nào.")
        else:
            st.dataframe(df_bonus_f, use_container_width=True)
            st.download_button("⬇️ Tải Điểm cộng (CSV)", df_bonus_f.to_csv(index=False).encode("utf-8-sig"), "diemcong_export.csv", "text/csv")

    with t_quiz:
        render_admin_quiz_tab(raw_qbank, raw_qatt, lop_filter)

    with tb:
        st.dataframe(df_p1, use_container_width=True)
        st.download_button("Tải Phiếu 1 CSV", df_p1.to_csv(index=False).encode("utf-8-sig"), "phieu1_export.csv", "text/csv")
    with tc:
        st.dataframe(df_p2, use_container_width=True)
        st.download_button("Tải Phiếu 2 CSV", df_p2.to_csv(index=False).encode("utf-8-sig"), "phieu2_export.csv", "text/csv")
    with td:
        st.dataframe(df_p3, use_container_width=True)
        st.download_button("Tải Phiếu 3 CSV", df_p3.to_csv(index=False).encode("utf-8-sig"), "phieu3_export.csv", "text/csv")
    with te:
        render_survey_cards(compact=False)


# ==============================================================================
# ĐIỀU HƯỚNG CHÍNH
# ==============================================================================
qp = st.query_params
if "checkin" in qp and "token" in qp:
    render_qr_checkin_page(str(qp["checkin"]), str(qp["token"]))
elif st.session_state["is_admin"]:
    render_admin_app()
elif st.session_state["user"] is not None:
    render_student_app()
else:
    render_login()

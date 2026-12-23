import hashlib
import io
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
    page_title="SE 502045 — Quản lý Phiếu Hành động & Điểm danh",
    page_icon="📘",
    layout="wide",
)

CLASS_OPTIONS = ["06", "07"]
SESSION_OPTIONS = [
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

# Mặc định phân quyền Lớp trưởng (có thể ghi đè bằng cột Role="monitor" trong tab Students)
DEFAULT_MONITORS = {"52500072", "52500092"}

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
        s = s.apply(lambda x: x.zfill(2) if x.isdigit() and len(x) == 1 else x)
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
    for col in ["ID", "MSSV", "MaLop", "MaNhom", "NhomDuocGopY", "SessionID"]:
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
# KẾT NỐI GOOGLE SHEETS TRÊN DRIVE (CÓ CACHE TTL & BATCH READ)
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


def ensure_worksheet(tab_name: str, headers: list):
    """Tự động tạo worksheet mới nếu chưa tồn tại trong Google Sheets."""
    ss = get_spreadsheet()
    try:
        ws = ss.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        ws = ss.add_worksheet(title=tab_name, rows=1000, cols=max(len(headers), 10))
        _call_with_retry(lambda: ws.append_row(headers, value_input_option="USER_ENTERED"))
        invalidate_sheets_cache()
    return ws


def append_row(tab_name: str, row_values: list):
    ws = get_spreadsheet().worksheet(tab_name)
    _call_with_retry(lambda: ws.append_row(row_values, value_input_option="USER_ENTERED"))
    invalidate_sheets_cache()


def update_row_by_id(tab_name: str, record_id: str, owner_mssv: str, updates_by_col_index: dict) -> bool:
    """
    Cập nhật dòng theo (ID + MSSV chủ sở hữu).
    CHỈ cho phép chỉnh sửa khi cả ID và MSSV đều khớp với tài khoản hiện tại.
    """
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
    df = load_tab_df("Students")
    matches = df.index[df["MSSV"] == mssv].tolist()
    if matches:
        row_idx = matches[0] + 2
        headers = ws.row_values(1)
        ws.update_cell(row_idx, headers.index("MaLop") + 1, f"'{ma_lop}")
        ws.update_cell(row_idx, headers.index("MaNhom") + 1, f"'{ma_nhom}")
        ws.update_cell(row_idx, headers.index("UpdatedAt") + 1, now_str())
        invalidate_sheets_cache()


def update_student_password(mssv: str, new_pwd_hash: str):
    ws = get_spreadsheet().worksheet("Students")
    df = load_tab_df("Students")
    matches = df.index[df["MSSV"] == mssv].tolist()
    if matches:
        row_idx = matches[0] + 2
        headers = ws.row_values(1)
        ws.update_cell(row_idx, headers.index("PasswordHash") + 1, new_pwd_hash)
        ws.update_cell(row_idx, headers.index("UpdatedAt") + 1, now_str())
        invalidate_sheets_cache()


# ==============================================================================
# KHỞI TẠO CÁC TAB MỚI CHO ĐIỂM DANH & ĐIỂM CỘNG (CHỈ 1 LẦN / SESSION)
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


def init_attendance_tabs(force: bool = False):
    if st.session_state.get("_att_tabs_ready") and not force:
        return
    try:
        ss = get_spreadsheet()
        existing_titles = {ws.title for ws in ss.worksheets()}
        for tab_name, headers in [
            ("DiemDanh_Phien", DIEM_DANH_PHIEN_HEADERS),
            ("DiemDanh_Log", DIEM_DANH_LOG_HEADERS),
            ("DiemCong_Requests", DIEM_CONG_HEADERS),
        ]:
            if tab_name not in existing_titles:
                ws = ss.add_worksheet(title=tab_name, rows=1000, cols=max(len(headers), 10))
                _call_with_retry(lambda ws=ws, h=headers: ws.append_row(h, value_input_option="USER_ENTERED"))
        st.session_state["_att_tabs_ready"] = True
    except APIError as exc:
        st.warning(f"Tạm hoãn kiểm tra tab điểm danh do giới hạn quota (429): {exc}")


def get_student_role(row: pd.Series) -> str:
    raw_role = str(row.get("Role", "")).strip().lower()
    if raw_role in {"monitor", "loptruong", "lt"}:
        return "monitor"
    if str(row.get("MSSV", "")).strip() in DEFAULT_MONITORS:
        return "monitor"
    return "student"


# ==============================================================================
# SESSION
# ==============================================================================
if "user" not in st.session_state:
    st.session_state["user"] = None
if "is_admin" not in st.session_state:
    st.session_state["is_admin"] = False


# ==============================================================================
# FORM TỰ ĐIỂM DANH QUA QR CODE (QUERY PARAMS: ?checkin=...&token=...)
# ==============================================================================
def render_qr_checkin_page(session_id: str, token: str):
    init_attendance_tabs()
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
                            f"'{str(sv.get('MaLop', '')).strip()}",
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
                            f"(`{mssv_in}` — Lớp `{sv.get('MaLop', '')}`)."
                        )

    if st.button("← Quay về trang đăng nhập"):
        st.query_params.clear()
        st.rerun()


# ==============================================================================
# ĐĂNG NHẬP
# ==============================================================================
def render_login():
    st.title("📘 SE 502045 — Quản lý Phiếu Hành động & Điểm danh")
    st.caption(
        "Hệ thống lưu trữ & quản lý Phiếu 1 (AI-Audit Log), Phiếu 2 (Khảo sát thực tế), "
        "Phiếu 3 (Phản biện đồng đẳng), Điểm danh QR theo phiên & Điểm cộng"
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
                                "MaLop": str(row.get("MaLop", "")).strip(),
                                "MaNhom": str(row.get("MaNhom", "")).strip(),
                                "Role": get_student_role(row),
                            }
                            st.session_state["is_admin"] = False
                            st.rerun()
                        else:
                            st.error("Mật khẩu không đúng.")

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
# XÁC NHẬN MÃ LỚP (06 / 07) & NHẬP SỐ THỨ TỰ NHÓM -> MÃ CHUẨN (0601 / 0702)
# ==============================================================================
def render_group_registration(user: dict):
    mssv = str(user.get("MSSV", "")).strip()
    is_test_user = mssv == TEST_MSSV

    st.warning("⚠️ Vui lòng xác nhận **Mã lớp** và nhập **Số thứ tự nhóm** trước khi điền các phiếu.")
    st.subheader("Xác nhận Lớp & Đăng ký Nhóm")

    current_lop = str(user.get("MaLop", "")).strip()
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
            so_nhom = st.number_input(
                "Nhập số thứ tự nhóm (tùy ý cho tài khoản test):",
                min_value=1,
                step=1,
                value=1,
                key="reg_so_nhom_test",
            )
            ma_nhom_preview = f"{ma_lop}{int(so_nhom):02d}"
            nhom_label = f"Nhóm {int(so_nhom)}"
        else:
            custom_group = st.text_input(
                "Nhập mã nhóm tùy ý (ví dụ: 0799, TEST, 06A):",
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

    st.info(
        f"Mã nhóm chuẩn sẽ được lưu tự động: **`{ma_nhom_preview}`** "
        f"({nhom_label} của lớp mã {ma_lop})"
    )

    confirm = st.checkbox(
        f"Tôi xác nhận mình thuộc **Lớp mã {ma_lop}** và **{nhom_label} (`{ma_nhom_preview}`)**.",
        key="reg_confirm",
    )

    if st.button("Lưu thông tin nhóm", type="primary", key="reg_submit_btn"):
        if not confirm:
            st.error("Vui lòng tích chọn ô xác nhận trước khi lưu.")
        elif not ma_nhom_preview:
            st.error("Mã nhóm không được để trống.")
        else:
            update_student_group(mssv, ma_lop, ma_nhom_preview)
            st.session_state["user"]["MaLop"] = ma_lop
            st.session_state["user"]["MaNhom"] = ma_nhom_preview
            st.success(f"Đã lưu thành công: Lớp {ma_lop} — Mã nhóm `{ma_nhom_preview}`!")
            st.rerun()


# ==============================================================================
# GIAO DIỆN SINH VIÊN (& LỚP TRƯỞNG PHỤ TRÁCH ĐIỂM CỘNG)
# ==============================================================================
def render_student_app():
    init_attendance_tabs()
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

    st.title("📘 Phiếu Hành động & Điểm danh — SE 502045")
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
    ])
    df_p1 = tabs_data["Phieu1_AI_Audit"]
    df_p2 = tabs_data["Phieu2_KhaoSat"]
    df_p3 = tabs_data["Phieu3_PhanBien"]
    df_att = tabs_data["DiemDanh_Log"]
    df_bonus = tabs_data["DiemCong_Requests"]

    my_p1 = df_p1[df_p1["MSSV"] == user["MSSV"]].copy() if not df_p1.empty else pd.DataFrame()
    my_p2 = df_p2[df_p2["MSSV"] == user["MSSV"]].copy() if not df_p2.empty else pd.DataFrame()
    my_p3 = df_p3[df_p3["MSSV"] == user["MSSV"]].copy() if not df_p3.empty else pd.DataFrame()
    my_att = df_att[df_att["MSSV"] == user["MSSV"]].copy() if not df_att.empty else pd.DataFrame()
    my_bonus = df_bonus[df_bonus["MSSV"] == user["MSSV"]].copy() if not df_bonus.empty else pd.DataFrame()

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
    c5.metric("Request điểm cộng", len(my_bonus))

    tab_names = [
        "📝 Phiếu 1: AI-Audit Log",
        "🎤 Phiếu 2: Khảo sát thực tế",
        "🤝 Phiếu 3: Phản biện chặng",
        "📲 Điểm danh & Điểm cộng",
        "📋 Khảo sát & QR Code",
        "⚙️ Cập nhật nhóm",
    ]
    t1, t2, t3, t_bonus, t4, t5 = st.tabs(tab_names)

    with t1:
        st.subheader("Thêm mới Phiếu 1 — Nhật ký kiểm chứng AI")
        st.caption("Quy tắc **AI-Last Rule**: Tự ghi ý tưởng gốc trước khi hỏi AI.")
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
            st.markdown("#### Lịch sử Phiếu 1 của tôi")
            show_p1 = [c for c in ["Unit", "TenBaiTap", "YTuongGoc", "DiemAISai", "QuyetDinhCuoi", "UpdatedAt"] if c in my_p1.columns]
            st.dataframe(my_p1[show_p1], use_container_width=True)

            id_col_name = my_p1.columns[0]
            with st.expander("✏️ Chỉnh sửa Phiếu 1 của tôi"):
                p1_ids = my_p1[id_col_name].astype(str).tolist()
                sel_p1_id = st.selectbox(
                    "Chọn Phiếu 1 cần sửa",
                    options=p1_ids,
                    format_func=lambda rid: (
                        f"{rid} — {my_p1.loc[my_p1[id_col_name].astype(str) == rid, 'TenBaiTap'].iloc[0]}"
                    ),
                    key="edit_p1_sel",
                )
                cur1 = my_p1[my_p1[id_col_name].astype(str) == sel_p1_id].iloc[0]
                with st.form("form_edit_p1"):
                    e_u1 = st.selectbox(
                        "Unit / Chặng",
                        UNIT_OPTIONS,
                        index=UNIT_OPTIONS.index(cur1.iloc[5]) if cur1.iloc[5] in UNIT_OPTIONS else 0,
                    )
                    e_task = st.text_input("Tên bài tập / Chức năng phụ trách", value=str(cur1.iloc[6]))
                    e_orig = st.text_area("1. Ý tưởng gốc của tôi (Trước khi hỏi AI)", value=str(cur1.iloc[7]))
                    e_pr = st.text_area("2. Câu lệnh (Prompt) & Tóm tắt đầu ra của AI", value=str(cur1.iloc[8]))
                    e_err = st.text_area("3. Điểm AI sai / thiếu thực tế tôi phát hiện được", value=str(cur1.iloc[9]))
                    e_dec = st.text_area("4. Quyết định cuối cùng & Lý do chỉnh sửa", value=str(cur1.iloc[10]))
                    if st.form_submit_button("Lưu chỉnh sửa Phiếu 1", type="primary"):
                        ok = update_row_by_id(
                            "Phieu1_AI_Audit",
                            sel_p1_id,
                            user["MSSV"],
                            {
                                5: e_u1, 6: e_task.strip(), 7: e_orig.strip(),
                                8: e_pr.strip(), 9: e_err.strip(), 10: e_dec.strip(),
                            },
                        )
                        if ok:
                            st.success("Đã cập nhật Phiếu 1 của bạn!")
                            st.rerun()
                        else:
                            st.error("Không có quyền chỉnh sửa hoặc không tìm thấy phiếu.")

    with t2:
        st.subheader("Thêm mới Phiếu 2 — Khảo sát nhu cầu thực tế")
        st.caption("Nguyên tắc 3 KHÔNG: Không hỏi Có/Không • Không hỏi giả định • Không dùng thuật ngữ chuyên ngành.")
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
            st.markdown("#### Lịch sử Phiếu 2 của tôi")
            show_p2 = [c for c in ["DoiTuongHoi", "NgayThucHien", "Q1_KhoKhan", "DoiChieuAI", "UpdatedAt"] if c in my_p2.columns]
            st.dataframe(my_p2[show_p2], use_container_width=True)

    with t3:
        st.subheader("Thêm mới Phiếu 3 — Phản biện & phản hồi đồng đẳng")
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
                    st.success(f"Đã lưu Phiếu 3 gửi đến nhóm `{clean_target}` trên Google Sheets!")
                    st.rerun()

        st.divider()
        st.markdown(f"#### 📥 Nhận xét nhóm tôi (`{my_group_code}`) nhận được ({len(p3_received)} phiếu — Chỉ xem)")
        if p3_received.empty:
            st.info(f"Hiện chưa có phiếu phản biện nào gửi đến mã nhóm `{my_group_code}`.")
        else:
            rec_cols = [c for c in ["Unit", "MaNhom", "DiemManh", "LoHongLogic", "DeXuatSua", "UpdatedAt"] if c in p3_received.columns]
            st.dataframe(p3_received[rec_cols].rename(columns={"MaNhom": "TuNhom"}), use_container_width=True)

        if not my_p3.empty:
            st.markdown("#### 📤 Lịch sử Phiếu 3 của tôi (đã gửi đi)")
            show_p3 = [c for c in ["Unit", "NhomDuocGopY", "DiemManh", "LoHongLogic", "DeXuatSua", "UpdatedAt"] if c in my_p3.columns]
            st.dataframe(my_p3[show_p3], use_container_width=True)

    with t_bonus:
        st.subheader("📲 Lịch sử điểm danh của tôi")
        if my_att.empty:
            st.info("Bạn chưa có lượt điểm danh nào. Hãy quét mã QR giảng viên cung cấp trong giờ học.")
        else:
            att_cols = [c for c in ["NgayHoc", "CaHoc", "TrangThai", "MakeupRefDate", "MinhChungUrl", "UpdatedAt"] if c in my_att.columns]
            st.dataframe(my_att[att_cols], use_container_width=True)

        st.divider()
        st.subheader("⭐ Tự khai báo điểm cộng (Tự report kèm minh chứng)")
        with st.form("form_bonus", clear_on_submit=True):
            b_col1, b_col2 = st.columns(2)
            with b_col1:
                b_date = st.date_input("Ngày học phát sinh điểm cộng", key="b_date")
                b_ca = st.selectbox("Ca học", SESSION_OPTIONS, key="b_ca")
            with b_col2:
                b_type = st.selectbox("Loại đóng góp", BONUS_CATEGORIES, key="b_type")
                b_pts = st.number_input("Điểm đề xuất", min_value=0.25, max_value=2.0, step=0.25, value=0.5, key="b_pts")
            b_content = st.text_area("Nội dung tóm tắt (1–2 câu đóng góp cụ thể)", key="b_content")
            b_proof = st.text_input("Minh chứng (link ảnh/docs phiếu nhóm hoặc ghi chú xác nhận)", key="b_proof")
            if st.form_submit_button("Gửi request điểm cộng", type="primary"):
                if not b_content.strip() or not b_proof.strip():
                    st.warning("Vui lòng nhập đầy đủ Nội dung đóng góp và Minh chứng.")
                else:
                    append_row("DiemCong_Requests", [
                        str(uuid.uuid4())[:8], user["MSSV"], user["HoTen"],
                        f"'{user['MaLop']}", f"'{user['MaNhom']}",
                        str(b_date), b_ca, b_type, b_content.strip(), b_proof.strip(),
                        b_pts, "CHO_LOP_TRUONG", "", user["MSSV"], now_str(),
                    ])
                    st.success("Đã gửi request điểm cộng!")
                    st.rerun()

        st.markdown("#### Lịch sử điểm cộng của tôi")
        if my_bonus.empty:
            st.info("Bạn chưa gửi request điểm cộng nào.")
        else:
            b_cols = [c for c in ["NgayHoc", "CaHoc", "LoaiDongGop", "SoDiem", "TrangThai", "GhiChuDuyet", "UpdatedAt"] if c in my_bonus.columns]
            st.dataframe(my_bonus[b_cols], use_container_width=True)

        if is_monitor:
            st.divider()
            st.markdown(f"### 👑 Bảng quản lý Điểm cộng Lớp `{user['MaLop']}` *(Quyền Lớp trưởng)*")
            st.caption(
                "Bạn có quyền xem và cập nhật trạng thái tất cả request điểm cộng của sinh viên thuộc "
                f"**Lớp {user['MaLop']}**. Bạn không chỉnh sửa dữ liệu điểm danh."
            )
            class_bonus = df_bonus[df_bonus["MaLop"] == user["MaLop"]].copy() if not df_bonus.empty else pd.DataFrame()
            if class_bonus.empty:
                st.info(f"Hiện chưa có request điểm cộng nào từ sinh viên lớp `{user['MaLop']}`.")
            else:
                st.dataframe(class_bonus, use_container_width=True)
                with st.expander("✏️ Cập nhật / Duyệt request điểm cộng của lớp"):
                    req_ids = class_bonus["ID"].astype(str).tolist()
                    sel_req = st.selectbox("Chọn mã request (ID)", req_ids, key="mon_sel_req")
                    cur_r = class_bonus[class_bonus["ID"].astype(str) == sel_req].iloc[0]
                    with st.form("mon_update_bonus"):
                        st.write(f"**SV:** {cur_r.get('HoTen', '')} (`{cur_r.get('MSSV', '')}`) — **{cur_r.get('LoaiDongGop', '')}**")
                        st.write(f"**Nội dung:** {cur_r.get('NoiDung', '')}")
                        st.write(f"**Minh chứng:** {cur_r.get('MinhChung', '')}")
                        new_status = st.selectbox(
                            "Trạng thái",
                            ["DA_GHI_NHAN", "CAN_KIEM_TRA", "TU_CHOI"],
                            key="mon_new_status",
                        )
                        new_pts = st.number_input(
                            "Số điểm chốt",
                            min_value=0.0,
                            max_value=5.0,
                            step=0.25,
                            value=float(cur_r.get("SoDiem", 0.5) or 0.5),
                            key="mon_new_pts",
                        )
                        new_note = st.text_input("Ghi chú (tùy chọn)", value=str(cur_r.get("GhiChuDuyet", "")), key="mon_new_note")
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
                            else:
                                st.error("Không tìm thấy request để cập nhật.")

                st.download_button(
                    f"⬇️ Tải CSV Điểm cộng Lớp {user['MaLop']}",
                    class_bonus.to_csv(index=False).encode("utf-8-sig"),
                    f"DiemCong_Lop{user['MaLop']}.csv",
                    "text/csv",
                )

    with t4:
        render_survey_cards(compact=False)

    with t5:
        render_group_registration(user)


# ==============================================================================
# GIAO DIỆN GIẢNG VIÊN (ADMIN)
# ==============================================================================
def render_admin_app():
    init_attendance_tabs()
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
    st.caption(f"Đọc gộp 1 batch/lần • Cache TTL: **{CACHE_TTL_SECONDS}s** (giảm lỗi 429)")

    all_tabs = [
        "Students",
        "Phieu1_AI_Audit",
        "Phieu2_KhaoSat",
        "Phieu3_PhanBien",
        "DiemDanh_Phien",
        "DiemDanh_Log",
        "DiemCong_Requests",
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

    detected_classes = sorted({c for c in _normalize_id_series(raw_sv, "MaLop").tolist() if c})
    class_options = ["Tất cả"] + (detected_classes or ["06", "07"])

    col_lop, col_mssv = st.columns([1, 2])
    with col_lop:
        lop_filter = st.selectbox("Lọc theo Mã lớp", class_options)
    with col_mssv:
        mssv_query = st.text_input(
            "Tìm theo MSSV",
            placeholder="Nhập MSSV (ví dụ: 52500028 hoặc một phần mã)",
        )

    df_sv = _filter_admin_df(raw_sv, lop_filter, mssv_query)
    df_p1 = _filter_admin_df(raw_p1, lop_filter, mssv_query)
    df_p2 = _filter_admin_df(raw_p2, lop_filter, mssv_query)
    df_p3 = _filter_admin_df(raw_p3, lop_filter, mssv_query)
    df_bonus_f = _filter_admin_df(raw_bonus, lop_filter, mssv_query)

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Tổng SV", len(df_sv))
    m2.metric("Phiếu 1", len(df_p1))
    m3.metric("Phiếu 2", len(df_p2))
    m4.metric("Phiếu 3", len(df_p3))
    m5.metric("Request điểm cộng", len(df_bonus_f))

    ta, t_att, t_bon, tb, tc, td, te = st.tabs([
        "Students & Nhóm",
        "📲 Điểm danh QR & Vắng Real-time",
        "⭐ Điểm cộng (2 lớp)",
        "Phiếu 1",
        "Phiếu 2",
        "Phiếu 3",
        "📋 Khảo sát & QR Code",
    ])

    with ta:
        st.dataframe(df_sv, use_container_width=True)
        st.download_button(
            "Tải Students CSV",
            df_sv.to_csv(index=False).encode("utf-8-sig"),
            "students_export.csv",
            "text/csv",
        )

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
            s_note = st.text_input("Ghi chú phiên (tùy chọn)", placeholder="VD: Tuần 3 — Thực hành AI-Audit")
            if st.form_submit_button("➕ Tạo phiên & Sinh mã QR", type="primary"):
                sid = f"{str(s_date).replace('-', '')}_{s_ca.split()[0]}_{uuid.uuid4().hex[:4].upper()}"
                tok = secrets.token_hex(4).upper()
                exp_at = (now_dt() + timedelta(minutes=int(s_mins))).strftime("%Y-%m-%d %H:%M:%S")
                append_row("DiemDanh_Phien", [
                    sid, str(s_date), s_ca, s_lop, tok, exp_at, "TRUE", s_note.strip(), now_str()
                ])
                st.success(f"Đã tạo phiên `{sid}`! Hết hạn lúc `{exp_at}`.")
                st.rerun()

        st.divider()
        st.subheader("2. Đối chiếu danh sách vắng Real-time & Đóng/Mở phiên")

        if raw_phien.empty:
            st.info("Chưa có phiên điểm danh nào. Hãy tạo phiên ở phía trên.")
        else:
            phien_ids = raw_phien["SessionID"].astype(str).tolist()[::-1]
            c_sel, c_ref = st.columns([3, 1])
            with c_sel:
                sel_sid = st.selectbox(
                    "Chọn phiên cần theo dõi",
                    phien_ids,
                    format_func=lambda x: (
                        f"{x} | {raw_phien.loc[raw_phien['SessionID'] == x, 'NgayHoc'].iloc[0]} | "
                        f"{raw_phien.loc[raw_phien['SessionID'] == x, 'CaHoc'].iloc[0]}"
                    ),
                    key="adm_sel_sid",
                )
            with c_ref:
                st.write("")
                st.write("")
                if st.button("🔄 Refresh real-time", use_container_width=True):
                    invalidate_sheets_cache()
                    st.rerun()

            cur_p = raw_phien[raw_phien["SessionID"] == sel_sid].iloc[0]
            base_url = APP_BASE_URL or st.text_input(
                "Đường dẫn gốc Streamlit App (dùng để ghép link QR)",
                placeholder="https://ten-app-cua-co.streamlit.app",
                key="adm_base_url_input",
            ).strip().rstrip("/")
            qr_url = f"{base_url}/?checkin={sel_sid}&token={cur_p['Token']}" if base_url else f"?checkin={sel_sid}&token={cur_p['Token']}"

            qc1, qc2 = st.columns([1, 2])
            with qc1:
                qr_png = make_qr_bytes(qr_url)
                st.image(qr_png, caption=f"QR phiên {sel_sid}", width=220)
                st.download_button(
                    "⬇️ Tải ảnh QR (PNG)",
                    data=qr_png,
                    file_name=f"qr_{sel_sid}.png",
                    mime="image/png",
                )
            with qc2:
                st.write(f"**Link điểm danh:** `{qr_url}`")
                st.write(f"**Trạng thái mở:** `{cur_p.get('IsOpen', '')}` | **Hạn:** `{cur_p.get('ExpiresAt', '')}`")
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
            present_set = set(
                sess_logs[sess_logs["TrangThai"].astype(str).str.upper().isin(["CO_MAT", "BU_CN"])]["MSSV"].tolist()
            ) if not sess_logs.empty else set()

            base_roster = raw_sv.copy()
            if lop_filter != "Tất cả":
                base_roster = base_roster[base_roster["MaLop"] == lop_filter]

            absent_df = base_roster[~base_roster["MSSV"].isin(present_set)].copy() if not base_roster.empty else pd.DataFrame()
            absent_06 = absent_df[absent_df["MaLop"] == "06"] if not absent_df.empty else pd.DataFrame()
            absent_07 = absent_df[absent_df["MaLop"] == "07"] if not absent_df.empty else pd.DataFrame()

            st.markdown("#### Thống kê nhanh phiên đang chọn")
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Đã có mặt / Bù", len(present_set))
            k2.metric("Tổng VẮNG (theo lọc)", len(absent_df))
            k3.metric("VẮNG Lớp 06", len(absent_06))
            k4.metric("VẮNG Lớp 07", len(absent_07))

            tab_v06, tab_v07, tab_comat = st.tabs([
                f"❌ Vắng Lớp 06 ({len(absent_06)})",
                f"❌ Vắng Lớp 07 ({len(absent_07)})",
                f"✅ Đã có mặt ({len(sess_logs)})",
            ])
            show_sv_cols = [c for c in ["MSSV", "HoTen", "MaLop", "MaNhom", "Email"] if c in absent_df.columns]
            with tab_v06:
                st.dataframe(absent_06[show_sv_cols] if not absent_06.empty else absent_06, use_container_width=True)
                st.download_button(
                    "⬇️ Tải DS Vắng Lớp 06 (CSV)",
                    (absent_06[show_sv_cols] if not absent_06.empty else absent_06).to_csv(index=False).encode("utf-8-sig"),
                    f"Vang_Lop06_{sel_sid}.csv",
                    "text/csv",
                )
            with tab_v07:
                st.dataframe(absent_07[show_sv_cols] if not absent_07.empty else absent_07, use_container_width=True)
                st.download_button(
                    "⬇️ Tải DS Vắng Lớp 07 (CSV)",
                    (absent_07[show_sv_cols] if not absent_07.empty else absent_07).to_csv(index=False).encode("utf-8-sig"),
                    f"Vang_Lop07_{sel_sid}.csv",
                    "text/csv",
                )
            with tab_comat:
                st.dataframe(sess_logs, use_container_width=True)

            if st.button("📌 Chốt danh sách VẮNG vào DiemDanh_Log (chỉ ghi những bạn chưa có bản ghi)"):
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
                st.success(f"Đã ghi {added} bản ghi VẮNG cho phiên `{sel_sid}`.")
                st.rerun()

        st.divider()
        st.subheader("3. Mở lại & Cập nhật bù Chủ nhật (VANG → BU_CN)")
        vang_logs = raw_att[raw_att["TrangThai"].astype(str).str.upper() == "VANG"].copy() if not raw_att.empty else pd.DataFrame()
        if vang_logs.empty:
            st.info("Hiện không có bản ghi VANG nào cần cập nhật bù.")
        else:
            st.dataframe(vang_logs, use_container_width=True)
            with st.form("makeup_cn_form"):
                sel_log_id = st.selectbox("Chọn ID bản ghi VANG cần cập nhật bù", vang_logs["ID"].astype(str).tolist())
                mk_date = st.date_input("Ngày học bù Chủ nhật", key="adm_mk_date")
                mk_note = st.text_input("Ghi chú đối chiếu bù", value="Đã tham gia ca bù CN (12:45–15:20)")
                if st.form_submit_button("✅ Đổi trạng thái sang BU_CN", type="primary"):
                    ok = update_cell_by_id_admin(
                        "DiemDanh_Log",
                        sel_log_id,
                        {
                            "TrangThai": "BU_CN",
                            "MakeupRefDate": str(mk_date),
                            "GhiChu": mk_note.strip(),
                            "UpdatedBy": "ADMIN",
                        },
                    )
                    if ok:
                        st.success(f"Đã cập nhật bản ghi `{sel_log_id}` sang `BU_CN`!")
                        st.rerun()
                    else:
                        st.error("Không tìm thấy bản ghi để cập nhật.")

    with t_bon:
        st.subheader("Tổng hợp Điểm cộng (Lớp 06 & 07)")
        if df_bonus_f.empty:
            st.info("Chưa có request điểm cộng nào.")
        else:
            st.dataframe(df_bonus_f, use_container_width=True)
            st.download_button(
                "⬇️ Tải toàn bộ Điểm cộng (CSV)",
                df_bonus_f.to_csv(index=False).encode("utf-8-sig"),
                "diemcong_export.csv",
                "text/csv",
            )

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
# ĐIỀU HƯỚNG CHÍNH (HỖ TRỢ QUÉT QR TRỰC TIẾP QUA QUERY PARAMS)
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

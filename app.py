import hashlib
import io
import uuid
from datetime import datetime

import gspread
import pandas as pd
import qrcode
import streamlit as st
from google.oauth2.service_account import Credentials

# ==============================================================================
# CẤU HÌNH CƠ BẢN
# ==============================================================================
st.set_page_config(
    page_title="SE 502045 — Quản lý Phiếu Hành động",
    page_icon="📘",
    layout="wide",
)

CLASS_OPTIONS = ["06", "07"]
UNIT_OPTIONS = [
    "Unit 1 (Tuần 1-2: Giới thiệu & Quy trình phần mềm)",
    "Unit 2 (Tuần 3-4: Agile/Scrum & Kỹ thuật yêu cầu)",
    "Unit 3 (Tuần 5-6: Mô hình hóa & Kiến trúc hệ thống)",
    "Unit 4 (Tuần 7-10: Thiết kế chi tiết & Cài đặt)",
    "Unit 5 (Tuần 11-12: Kiểm thử phần mềm)",
]

MAX_GROUPS = 12
TEST_MSSV = "1"

# Link khảo sát chính thức
SURVEY_COMPREHENSIVE_URL = "https://forms.gle/XghVDJ1wwiVZaMP86"
SURVEY_WEEKLY_URL = "https://forms.gle/ekW8xgZT9onF2h7b9"

ADMIN_USER = st.secrets.get("ADMIN_USER", "admin_tdtu")
ADMIN_PASSWORD = st.secrets.get("ADMIN_PASSWORD", "se502045@2026")


def hash_password(pwd: str) -> str:
    return hashlib.sha256(pwd.strip().encode("utf-8")).hexdigest()


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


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


# ==============================================================================
# KẾT NỐI GOOGLE SHEETS TRÊN DRIVE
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


def load_tab_df(tab_name: str) -> pd.DataFrame:
    ws = get_spreadsheet().worksheet(tab_name)
    records = ws.get_all_records()
    if not records:
        return pd.DataFrame(columns=ws.row_values(1))
    df = pd.DataFrame(records)
    for col in ["ID", "MSSV", "MaLop", "MaNhom", "NhomDuocGopY"]:
        if col in df.columns:
            df[col] = _normalize_id_series(df, col)
    return df


def append_row(tab_name: str, row_values: list):
    ws = get_spreadsheet().worksheet(tab_name)
    ws.append_row(row_values, value_input_option="USER_ENTERED")


def update_row_by_id(tab_name: str, record_id: str, owner_mssv: str, updates_by_col_index: dict) -> bool:
    """
    Cập nhật dòng theo (ID + MSSV chủ sở hữu).
    CHỈ cho phép chỉnh sửa khi cả ID ở cột 0 và MSSV ở cột 1 đều khớp với tài khoản hiện tại.
    updates_by_col_index: dict {col_index_0_based: new_value}
    """
    ws = get_spreadsheet().worksheet(tab_name)
    rows = ws.get_all_values()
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


def update_student_password(mssv: str, new_pwd_hash: str):
    ws = get_spreadsheet().worksheet("Students")
    df = load_tab_df("Students")
    matches = df.index[df["MSSV"] == mssv].tolist()
    if matches:
        row_idx = matches[0] + 2
        headers = ws.row_values(1)
        ws.update_cell(row_idx, headers.index("PasswordHash") + 1, new_pwd_hash)
        ws.update_cell(row_idx, headers.index("UpdatedAt") + 1, now_str())


# ==============================================================================
# SESSION
# ==============================================================================
if "user" not in st.session_state:
    st.session_state["user"] = None
if "is_admin" not in st.session_state:
    st.session_state["is_admin"] = False


# ==============================================================================
# ĐĂNG NHẬP
# ==============================================================================
def render_login():
    st.title("📘 SE 502045 — Quản lý Phiếu Hành động")
    st.caption(
        "Hệ thống lưu trữ & quản lý Phiếu 1 (AI-Audit Log), "
        "Phiếu 2 (Khảo sát thực tế) và Phiếu 3 (Phản biện đồng đẳng theo chặng)"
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
                    match = df_sv[df_sv["MSSV"] == mssv]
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
                    st.session_state["user"] = {"HoTen": "Giảng viên", "MSSV": "ADMIN"}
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
# GIAO DIỆN SINH VIÊN
# ==============================================================================
def render_student_app():
    user = st.session_state["user"]
    with st.sidebar:
        st.markdown(f"### 👤 {user['HoTen']}")
        st.write(f"**MSSV:** `{user['MSSV']}`")
        st.write(f"**Lớp:** `{user['MaLop'] or 'Chưa xác nhận'}`")
        st.write(f"**Mã nhóm:** `{user['MaNhom'] or 'Chưa đăng ký'}`")
        st.divider()
        render_survey_cards(compact=True)
        st.divider()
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

    st.title("📘 Phiếu Hành động Cá nhân — SE 502045")
    st.caption(f"SV: **{user['HoTen']}** (`{user['MSSV']}`) | Lớp: **`{user['MaLop']}`** | Nhóm: **`{user['MaNhom']}`**")

    df_p1 = load_tab_df("Phieu1_AI_Audit")
    df_p2 = load_tab_df("Phieu2_KhaoSat")
    df_p3 = load_tab_df("Phieu3_PhanBien")

    my_p1 = df_p1[df_p1["MSSV"] == user["MSSV"]].copy() if not df_p1.empty else pd.DataFrame()
    my_p2 = df_p2[df_p2["MSSV"] == user["MSSV"]].copy() if not df_p2.empty else pd.DataFrame()
    my_p3 = df_p3[df_p3["MSSV"] == user["MSSV"]].copy() if not df_p3.empty else pd.DataFrame()

    # Lọc các Phiếu 3 góp ý gửi ĐẾN nhóm hiện tại của sinh viên (chỉ xem, không sửa)
    my_group_code = str(user.get("MaNhom", "")).strip().upper()
    if not df_p3.empty and "NhomDuocGopY" in df_p3.columns and my_group_code:
        target_series = df_p3["NhomDuocGopY"].astype(str).str.strip().str.lstrip("'").str.upper()
        p3_received = df_p3[target_series == my_group_code].copy()
    else:
        p3_received = pd.DataFrame()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Phiếu 1 (AI-Audit Log)", len(my_p1))
    c2.metric("Phiếu 2 (Khảo sát thực tế)", len(my_p2))
    c3.metric("Phiếu 3 đã gửi", len(my_p3))
    c4.metric(f"Nhận xét gửi đến {my_group_code}", len(p3_received))

    t1, t2, t3, t4, t5 = st.tabs([
        "📝 Phiếu 1: AI-Audit Log",
        "🎤 Phiếu 2: Khảo sát thực tế",
        "🤝 Phiếu 3: Phản biện chặng",
        "📋 Khảo sát & QR Code",
        "⚙️ Cập nhật nhóm",
    ])

    # ------------------------------------------------------------------ PHIẾU 1
    with t1:
        st.subheader("Thêm mới Phiếu 1 — Nhật ký kiểm chứng AI")
        st.caption("Quy tắc **AI-Last Rule**: Tự ghi ý tưởng gốc trước khi hỏi AI.")
        with st.expander("👀 Xem mẫu Phiếu 1 đạt chuẩn (Unit 2)"):
            st.markdown(
                """
                - **Tên bài tập / Chức năng:** Viết User Story cho chức năng đặt lịch khám/đăng ký dịch vụ.
                - **1. Ý tưởng gốc (Trước khi hỏi AI):** Người dùng chọn ngày/giờ trống, nhập SĐT và nhận mã xác nhận. Nếu trùng lịch thì báo lỗi để chọn lại giờ khác.
                - **2. Prompt & Tóm tắt đầu ra của AI:** *"Hãy viết 3 User Story cho chức năng đặt lịch."* → AI trả về 3 câu chung chung (đăng ký, xem lịch, hủy lịch), thiếu Acceptance Criteria về trùng giờ hoặc giới hạn hủy.
                - **3. Điểm AI sai / thiếu thực tế:** Bỏ sót ràng buộc **không cho hủy sát giờ** (dưới 2 giờ) và chưa xử lý 2 người bấm chọn cùng một khung giờ cùng lúc.
                - **4. Quyết định cuối & Lý do:** Giữ khung User Story của AI nhưng bổ sung 2 Acceptance Criteria: khóa slot 5 phút khi đang thao tác và chặn hủy nếu còn dưới 2 giờ.
                """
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
            st.markdown("#### Lịch sử Phiếu 1 của tôi")
            show_p1 = [c for c in ["Unit", "TenBaiTap", "YTuongGoc", "DiemAISai", "QuyetDinhCuoi", "UpdatedAt"] if c in my_p1.columns]
            st.dataframe(my_p1[show_p1], use_container_width=True)

            # Chỉ cho phép chỉnh sửa các phiếu do chính MSSV hiện tại tạo ra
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
                cols1 = list(my_p1.columns)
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
                                5: e_u1,
                                6: e_task.strip(),
                                7: e_orig.strip(),
                                8: e_pr.strip(),
                                9: e_err.strip(),
                                10: e_dec.strip(),
                            },
                        )
                        if ok:
                            st.success("Đã cập nhật Phiếu 1 của bạn!")
                            st.rerun()
                        else:
                            st.error("Không có quyền chỉnh sửa hoặc không tìm thấy phiếu.")

            st.download_button(
                "⬇️ Tải Phiếu 1 của tôi (CSV gửi nhóm trưởng)",
                my_p1.to_csv(index=False).encode("utf-8-sig"),
                f"Phieu1_{user['MSSV']}_{user['MaNhom']}.csv",
                "text/csv",
            )

    # ------------------------------------------------------------------ PHIẾU 2
    with t2:
        st.subheader("Thêm mới Phiếu 2 — Khảo sát nhu cầu thực tế")
        st.caption("Nguyên tắc 3 KHÔNG: Không hỏi Có/Không • Không hỏi giả định • Không dùng thuật ngữ chuyên ngành.")
        with st.expander("👀 Xem mẫu Phiếu 2 đạt chuẩn"):
            st.markdown(
                """
                - **Đối tượng được hỏi:** Nhân viên lễ tân / trực quầy tiếp nhận.
                - **Q1 (Rắc rối mất thời gian):** Khách gọi hỏi giờ trống liên tục rồi đổi giờ phút chót, phải gạch xóa sổ tay và nhắn lại bộ phận phụ trách nên dễ sót.
                - **Q2 (Cách xử lý hiện tại):** Ghi tạm ra sổ giấy rồi cuối buổi mới nhập lại Excel chung.
                - **Q3 (Bất tiện nhất):** Không biết ngay ai vừa đổi lịch nếu người trực ca trước chưa kịp cập nhật Excel.
                - **Q4 (Kết quả mong muốn):** Nhìn thấy ngay lịch trống theo ca trong ngày và có nút dời lịch tự báo cho người liên quan.
                - **Đối chiếu Anti-AI:** AI dự đoán người dùng ưu tiên *"chatbot tự động 24/7"*, nhưng người dùng thật cần **màn hình lịch đồng bộ theo ca để tránh trùng/sót** trước khi nghĩ đến chatbot.
                """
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
            st.markdown("#### Lịch sử Phiếu 2 của tôi")
            show_p2 = [c for c in ["DoiTuongHoi", "NgayThucHien", "Q1_KhoKhan", "DoiChieuAI", "UpdatedAt"] if c in my_p2.columns]
            st.dataframe(my_p2[show_p2], use_container_width=True)

            # Chỉ cho phép chỉnh sửa các phiếu do chính MSSV hiện tại tạo ra
            id_col_name = my_p2.columns[0]
            with st.expander("✏️ Chỉnh sửa Phiếu 2 của tôi"):
                p2_ids = my_p2[id_col_name].astype(str).tolist()
                sel_p2_id = st.selectbox(
                    "Chọn Phiếu 2 cần sửa",
                    options=p2_ids,
                    format_func=lambda rid: (
                        f"{rid} — {my_p2.loc[my_p2[id_col_name].astype(str) == rid, my_p2.columns[5]].iloc[0]}"
                    ),
                    key="edit_p2_sel",
                )
                cur2 = my_p2[my_p2[id_col_name].astype(str) == sel_p2_id].iloc[0]
                with st.form("form_edit_p2"):
                    e_role = st.text_input("Đối tượng được hỏi (vai trò)", value=str(cur2.iloc[5]))
                    e_dt = st.text_input("Ngày thực hiện (YYYY-MM-DD)", value=str(cur2.iloc[6]))
                    e_q1 = st.text_area("Q1. Gần đây, khâu nào mất nhiều thời gian hoặc hay gặp rắc rối nhất?", value=str(cur2.iloc[7]))
                    e_q2 = st.text_area("Q2. Hiện tại anh/chị đang giải quyết vấn đề đó bằng cách nào?", value=str(cur2.iloc[8]))
                    e_q3 = st.text_area("Q3. Điều gì ở cách làm hiện tại khiến anh/chị thấy bất tiện nhất?", value=str(cur2.iloc[9]))
                    e_q4 = st.text_area("Q4. Nếu có công cụ hỗ trợ, kết quả nào thực sự giúp anh/chị nhẹ việc hơn?", value=str(cur2.iloc[10]))
                    e_diff = st.text_area("Đối chiếu Anti-AI", value=str(cur2.iloc[11]))
                    if st.form_submit_button("Lưu chỉnh sửa Phiếu 2", type="primary"):
                        ok = update_row_by_id(
                            "Phieu2_KhaoSat",
                            sel_p2_id,
                            user["MSSV"],
                            {
                                5: e_role.strip(),
                                6: e_dt.strip(),
                                7: e_q1.strip(),
                                8: e_q2.strip(),
                                9: e_q3.strip(),
                                10: e_q4.strip(),
                                11: e_diff.strip(),
                            },
                        )
                        if ok:
                            st.success("Đã cập nhật Phiếu 2 của bạn!")
                            st.rerun()
                        else:
                            st.error("Không có quyền chỉnh sửa hoặc không tìm thấy phiếu.")

            st.download_button(
                "⬇️ Tải Phiếu 2 của tôi (CSV gửi nhóm trưởng)",
                my_p2.to_csv(index=False).encode("utf-8-sig"),
                f"Phieu2_{user['MSSV']}_{user['MaNhom']}.csv",
                "text/csv",
            )

    # ------------------------------------------------------------------ PHIẾU 3
    with t3:
        st.subheader("Thêm mới Phiếu 3 — Phản biện & phản hồi đồng đẳng")
        with st.expander("👀 Xem mẫu Phiếu 3 đạt chuẩn (Unit 3)"):
            st.markdown(
                """
                - **Mã nhóm được góp ý:** `0603`
                - **1. Điểm mạnh (Strength):** Sơ đồ Use Case tách rõ 3 vai trò (Khách, Nhân viên, Quản trị) và luồng đặt lịch có ghi chú ràng buộc trạng thái rõ ràng.
                - **2. Lỗ hổng / nghi ngờ AI sao chép (Gap):** Biểu đồ Sequence thanh toán thiếu nhánh xử lý lỗi/timeout; tên một số lớp (`PaymentGatewayAdapter`, `AsyncEventDispatcher`) khá hàn lâm, có thể lấy nguyên mẫu AI mà chưa gắn với phạm vi bài tập.
                - **3. Hành động đề xuất sửa tuần tới:** Bổ sung nhánh `alt` (Thành công / Thất bại) cho Sequence thanh toán và bỏ các lớp trung gian chưa dùng đến.
                                """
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
                    st.success(f"Đã lưu Phiếu 3 gửi đến nhóm `{clean_target}` trên Google Sheets!")
                    st.rerun()

        st.divider()
        st.markdown(f"#### 📥 Nhận xét nhóm tôi (`{my_group_code}`) nhận được ({len(p3_received)} phiếu — Chỉ xem)")
        if p3_received.empty:
            st.info(f"Hiện chưa có phiếu phản biện nào gửi đến mã nhóm `{my_group_code}`.")
        else:
            rec_cols = [
                c for c in ["Unit", "MaNhom", "DiemManh", "LoHongLogic", "DeXuatSua", "UpdatedAt"]
                if c in p3_received.columns
            ]
            st.dataframe(
                p3_received[rec_cols].rename(columns={"MaNhom": "TuNhom"}),
                use_container_width=True,
            )
            st.download_button(
                f"⬇️ Tải nhận xét gửi đến nhóm {my_group_code} (CSV)",
                p3_received[rec_cols].rename(columns={"MaNhom": "TuNhom"}).to_csv(index=False).encode("utf-8-sig"),
                f"Phieu3_NhanDuoc_{my_group_code}.csv",
                "text/csv",
                key="dl_p3_received",
            )

        if not my_p3.empty:
            st.markdown("#### 📤 Lịch sử Phiếu 3 của tôi (đã gửi đi)")
            show_p3 = [c for c in ["Unit", "NhomDuocGopY", "DiemManh", "LoHongLogic", "DeXuatSua", "UpdatedAt"] if c in my_p3.columns]
            st.dataframe(my_p3[show_p3], use_container_width=True)

            # Chỉ cho phép chỉnh sửa các phiếu 3 do chính MSSV hiện tại tạo ra
            id_col_name = my_p3.columns[0]
            with st.expander("✏️ Chỉnh sửa Phiếu 3 tôi đã gửi"):
                p3_ids = my_p3[id_col_name].astype(str).tolist()
                sel_p3_id = st.selectbox(
                    "Chọn Phiếu 3 cần sửa",
                    options=p3_ids,
                    format_func=lambda rid: (
                        f"{rid} → nhóm {my_p3.loc[my_p3[id_col_name].astype(str) == rid, my_p3.columns[6]].iloc[0]}"
                    ),
                    key="edit_p3_sel",
                )
                cur3 = my_p3[my_p3[id_col_name].astype(str) == sel_p3_id].iloc[0]
                with st.form("form_edit_p3"):
                    e_u3 = st.selectbox(
                        "Unit / Chặng",
                        UNIT_OPTIONS,
                        index=UNIT_OPTIONS.index(cur3.iloc[5]) if cur3.iloc[5] in UNIT_OPTIONS else 0,
                    )
                    e_target = st.text_input("Mã nhóm được góp ý", value=str(cur3.iloc[6]))
                    e_s1 = st.text_area("1. Điểm mạnh nhất tôi thấy (Strength)", value=str(cur3.iloc[7]))
                    e_s2 = st.text_area("2. Lỗ hổng logic / nghi ngờ AI sao chép (Gap)", value=str(cur3.iloc[8]))
                    e_s3 = st.text_area("3. Hành động / câu hỏi đề xuất sửa ngay tuần tới", value=str(cur3.iloc[9]))
                    if st.form_submit_button("Lưu chỉnh sửa Phiếu 3", type="primary"):
                        clean_t = e_target.strip().upper().lstrip("'")
                        ok = update_row_by_id(
                            "Phieu3_PhanBien",
                            sel_p3_id,
                            user["MSSV"],
                            {
                                5: e_u3,
                                6: f"'{clean_t}",
                                7: e_s1.strip(),
                                8: e_s2.strip(),
                                9: e_s3.strip(),
                            },
                        )
                        if ok:
                            st.success(f"Đã cập nhật Phiếu 3 gửi đến nhóm `{clean_t}`!")
                            st.rerun()
                        else:
                            st.error("Không có quyền chỉnh sửa hoặc không tìm thấy phiếu.")

            st.download_button(
                "⬇️ Tải Phiếu 3 của tôi (CSV gửi nhóm trưởng)",
                my_p3.to_csv(index=False).encode("utf-8-sig"),
                f"Phieu3_{user['MSSV']}_{user['MaNhom']}.csv",
                "text/csv",
                key="dl_p3_sent",
            )

    with t4:
        render_survey_cards(compact=False)

    with t5:
        render_group_registration(user)


# ==============================================================================
# GIAO DIỆN GIẢNG VIÊN (ADMIN)
# ==============================================================================
def render_admin_app():
    with st.sidebar:
        st.markdown("### 👩‍🏫 Giảng viên (Admin)")
        render_survey_cards(compact=True)
        st.divider()
        if st.button("🔄 Tải lại dữ liệu Sheets", use_container_width=True):
            st.cache_resource.clear()
            st.rerun()
        if st.button("Đăng xuất", use_container_width=True):
            st.session_state["user"] = None
            st.session_state["is_admin"] = False
            st.rerun()

    st.title("📊 Bảng điều khiển Giảng viên — SE 502045")

    def safe_load(tab_name: str) -> pd.DataFrame:
        try:
            return load_tab_df(tab_name)
        except Exception as exc:
            st.warning(f"Không tải được tab `{tab_name}`: {exc}")
            return pd.DataFrame()

    raw_sv = safe_load("Students")
    raw_p1 = safe_load("Phieu1_AI_Audit")
    raw_p2 = safe_load("Phieu2_KhaoSat")
    raw_p3 = safe_load("Phieu3_PhanBien")

    detected_classes = sorted(
        {c for c in _normalize_id_series(raw_sv, "MaLop").tolist() if c}
    )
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

    st.caption(
        f"Đang hiển thị — Lớp: **`{lop_filter}`** | MSSV: **`{mssv_query.strip() or 'Tất cả'}`**"
    )

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Tổng SV", len(df_sv))
    m2.metric("Phiếu 1 đã nộp", len(df_p1))
    m3.metric("Phiếu 2 đã nộp", len(df_p2))
    m4.metric("Phiếu 3 đã nộp", len(df_p3))

    ta, tb, tc, td, te = st.tabs([
        "Students & Nhóm",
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
    with tb:
        st.dataframe(df_p1, use_container_width=True)
        st.download_button(
            "Tải Phiếu 1 CSV",
            df_p1.to_csv(index=False).encode("utf-8-sig"),
            "phieu1_export.csv",
            "text/csv",
        )
    with tc:
        st.dataframe(df_p2, use_container_width=True)
        st.download_button(
            "Tải Phiếu 2 CSV",
            df_p2.to_csv(index=False).encode("utf-8-sig"),
            "phieu2_export.csv",
            "text/csv",
        )
    with td:
        st.dataframe(df_p3, use_container_width=True)
        st.download_button(
            "Tải Phiếu 3 CSV",
            df_p3.to_csv(index=False).encode("utf-8-sig"),
            "phieu3_export.csv",
            "text/csv",
        )
    with te:
        render_survey_cards(compact=False)


if st.session_state["is_admin"]:
    render_admin_app()
elif st.session_state["user"] is not None:
    render_student_app()
else:
    render_login()

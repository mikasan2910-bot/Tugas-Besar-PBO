import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
from datetime import date, datetime, timedelta
from urllib.parse import quote
import streamlit as st

from rental.alat import AlatCamping, AlatMasak, AlatShelter
from rental.exceptions import RentalError
from rental.laporan import Laporan, rupiah
from rental.penyewa import Penyewa, PenyewaPendaki
from rental.penyewaan import Penyewaan
from rental.persistence import load_state, save_state

DB_PATH = os.path.join("data", "rental.db")
USERS_PATH = os.path.join("data", "akun_users.json")
META_PATH = os.path.join("data", "metadata_operasional.json")


def get_secret_or_default(key: str, default: str) -> str:
    try:
        if key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass
    return os.environ.get(key, default)


KODE_RAHASIA_ADMIN = get_secret_or_default("KODE_RAHASIA_ADMIN", "JELAJAH-ADMIN")
WA_ADMIN_NUMBER = get_secret_or_default("WA_ADMIN", "62895380108669")
WA_ADMIN_DISPLAY = "+62 895-3801-08669"

st.set_page_config(
    page_title="Jelajah Alam | Rental Perlengkapan Camping",
    page_icon="⛺",
    layout="wide",
    initial_sidebar_state="collapsed",
)


def hash_password(password: str, salt: str | None = None) -> str:
    """Hash password menggunakan PBKDF2-SHA256 + salt acak."""
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verifikasi password terhadap hash PBKDF2."""
    if not stored_hash or not stored_hash.startswith("pbkdf2$"):
        return False
    parts = stored_hash.split("$", 2)
    if len(parts) != 3:
        return False
    _, salt, _ = parts
    expected = hash_password(password, salt)
    return hmac.compare_digest(expected, stored_hash)


def normalisasi_wa(nomor: str) -> str:
    """Ubah format 08xx / +628xx menjadi format wa.me 628xx."""
    digits = re.sub(r"\D", "", nomor or "")
    if digits.startswith("0"):
        digits = "62" + digits[1:]
    elif digits.startswith("8"):
        digits = "62" + digits
    return digits


def buat_link_wa(nomor_tujuan: str, pesan: str) -> str:
    wa_clean = normalisasi_wa(nomor_tujuan)
    return f"https://wa.me/{wa_clean}?text={quote(pesan)}"


def build_default_users() -> dict:
    return {
        "admin": {
            "password_hash": hash_password("admin123"),
            "nama": "Admin Petugas",
            "role": "Admin",
            "id_penyewa": None,
            "wa": WA_ADMIN_NUMBER,
        },
        "mikail": {
            "password_hash": hash_password("12345"),
            "nama": "Mikail Sani",
            "role": "Admin",
            "id_penyewa": None,
            "wa": WA_ADMIN_NUMBER,
        },
        "penyewa": {
            "password_hash": hash_password("penyewa123"),
            "nama": "Pengunjung Pendaki",
            "role": "Penyewa",
            "id_penyewa": "P00",
            "wa": "6281200000000",
        },
    }


def load_akun_users() -> dict:
    """Muat akun dari JSON dengan migrasi otomatis ke password hash."""
    if os.path.exists(USERS_PATH):
        try:
            with open(USERS_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict) and saved:
                changed = False
                for u, info in saved.items():
                    if "password" in info and "password_hash" not in info:
                        info["password_hash"] = hash_password(info.pop("password"))
                        changed = True
                if changed:
                    save_akun_users(saved)
                return saved
        except Exception:
            pass
    default_users = build_default_users()
    save_akun_users(default_users)
    return default_users


def save_akun_users(akun_dict: dict):
    os.makedirs(os.path.dirname(USERS_PATH), exist_ok=True)
    with open(USERS_PATH, "w", encoding="utf-8") as f:
        json.dump(akun_dict, f, indent=2, ensure_ascii=False)


def load_metadata() -> dict:
    """Muat metadata operasional permanen (WA penyewa, tanggal sewa, pengajuan kembali, denda)."""
    default_meta = {
        "renter_wa": {"P00": "6281200000000"},
        "trx_meta": {},
    }
    if os.path.exists(META_PATH):
        try:
            with open(META_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                default_meta["renter_wa"].update(data.get("renter_wa", {}))
                default_meta["trx_meta"].update(data.get("trx_meta", {}))
        except Exception:
            pass
    return default_meta


def save_metadata(meta_dict: dict):
    os.makedirs(os.path.dirname(META_PATH), exist_ok=True)
    with open(META_PATH, "w", encoding="utf-8") as f:
        json.dump(meta_dict, f, indent=2, ensure_ascii=False)


def get_tarif(alat) -> float:
    for attr in ("tarif_per_hari", "tarif", "harga_per_hari", "harga"):
        if hasattr(alat, attr):
            val = getattr(alat, attr)
            return float(val() if callable(val) else val)
    return 0.0


def get_biaya_gas(alat) -> float:
    for attr in ("biaya_gas", "_biaya_gas", "tambahan_gas"):
        if hasattr(alat, attr):
            val = getattr(alat, attr)
            return float(val() if callable(val) else val)
    return 0.0


def show_notice(pesan: str, tipe: str = "info"):
    mode = st.session_state.get("theme", "light")
    if mode == "dark":
        skema = {
            "info": ("#152938", "#2b5270", "#cde8ff", "ℹ️"),
            "success": ("#142c22", "#285943", "#b8f5d4", "✅"),
            "warning": ("#332612", "#6b4f21", "#ffe0a3", "⚠️"),
            "error": ("#33161a", "#6e2a33", "#ffc7ce", "❌"),
        }
    else:
        skema = {
            "info": ("#e8f2fc", "#b6d4f2", "#0f3254", "ℹ️"),
            "success": ("#e4f5ec", "#addcc3", "#0f472d", "✅"),
            "warning": ("#fef5e4", "#f0d49c", "#613e00", "⚠️"),
            "error": ("#fdebec", "#f2b8be", "#6b141d", "❌"),
        }

    bg, border, txt, ikon = skema.get(tipe, skema["info"])
    st.markdown(
        f"""
        <div style="
            background-color: {bg};
            border: 1px solid {border};
            color: {txt};
            padding: 12px 16px;
            border-radius: 10px;
            font-size: 0.92rem;
            font-weight: 600;
            margin: 0.45rem 0 0.75rem 0;
            line-height: 1.45;
        ">
            <span style="margin-right: 6px;">{ikon}</span>
            <span style="color: {txt} !important;">{pesan}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def apply_theme_css(mode: str):
    if mode == "dark":
        pal = {
            "scheme": "dark only",
            "bg": "#0b1411",
            "card": "#13211c",
            "card_soft": "#192b24",
            "ink": "#f1f6f3",
            "muted": "#b4c5bc",
            "line": "#283e35",
            "eyebrow": "#d7f783",
            "btn_pri_bg": "#173c32",
            "btn_pri_border": "#2d6958",
            "btn_pri_txt": "#ffffff",
            "btn_pri_hover": "#1f5244",
            "btn_sec_bg": "#192b24",
            "btn_sec_txt": "#f1f6f3",
            "btn_sec_hover": "#223930",
            "input_bg": "#101c18",
            "placeholder": "#7f968b",
            "code_bg": "#1d322a",
            "code_txt": "#d7f783",
            "badge_sh_bg": "#193b2d",
            "badge_sh_txt": "#9ef2b8",
            "badge_ms_bg": "#3f2b14",
            "badge_ms_txt": "#ffd08a",
            "badge_um_bg": "#1a2f47",
            "badge_um_txt": "#a8d1ff",
            "alert_bg": "#192b24",
            "alert_border": "#2f4d41",
            "alert_txt": "#f1f6f3",
        }
    else:
        pal = {
            "scheme": "light only",
            "bg": "#f4f6f1",
            "card": "#ffffff",
            "card_soft": "#eef3ef",
            "ink": "#111b16",
            "muted": "#3d4d45",
            "line": "#cfd8cf",
            "eyebrow": "#173c32",
            "btn_pri_bg": "#173c32",
            "btn_pri_border": "#173c32",
            "btn_pri_txt": "#ffffff",
            "btn_pri_hover": "#0e2620",
            "btn_sec_bg": "#ffffff",
            "btn_sec_txt": "#111b16",
            "btn_sec_hover": "#ebf1ec",
            "input_bg": "#ffffff",
            "placeholder": "#6b7b73",
            "code_bg": "#e8eee9",
            "code_txt": "#0e2620",
            "badge_sh_bg": "#dff3e7",
            "badge_sh_txt": "#0f472f",
            "badge_ms_bg": "#feefd6",
            "badge_ms_txt": "#703b00",
            "badge_um_bg": "#e1ebf7",
            "badge_um_txt": "#163766",
            "alert_bg": "#eef3ef",
            "alert_border": "#cfd8cf",
            "alert_txt": "#111b16",
        }

    st.markdown(
        f"""
        <style>
        @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Space+Grotesk:wght@600;700&display=swap');

        :root {{
            color-scheme: {pal['scheme']};
        }}

        html, body, [class*="css"] {{
            font-family: 'DM Sans', sans-serif;
            color: {pal['ink']};
            background-color: {pal['bg']} !important;
        }}

        .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] {{
            background-color: {pal['bg']} !important;
            color: {pal['ink']};
        }}

        [data-testid="stHeader"],
        [data-testid="stToolbar"],
        [data-testid="stSidebar"],
        [data-testid="collapsedControl"],
        #MainMenu,
        footer {{
            display: none !important;
        }}

        .block-container {{
            padding-top: 2.8rem !important;
            padding-bottom: 3rem !important;
            padding-left: 1rem !important;
            padding-right: 1rem !important;
            max-width: 1180px;
        }}

        [data-testid="stMain"] h1:not(.banner-title),
        [data-testid="stMain"] h2,
        [data-testid="stMain"] h3,
        [data-testid="stMain"] h4,
        [data-testid="stMain"] li,
        [data-testid="stMain"] label {{
            color: {pal['ink']} !important;
        }}

        [data-testid="stMain"] [data-testid="stMarkdownContainer"] p:not(.banner-sub) {{
            color: {pal['ink']} !important;
        }}

        [data-testid="stCaptionContainer"] p {{
            color: {pal['muted']} !important;
        }}

        input, textarea {{
            background-color: {pal['input_bg']} !important;
            color: {pal['ink']} !important;
            -webkit-text-fill-color: {pal['ink']} !important;
            caret-color: {pal['ink']} !important;
            border-radius: 10px !important;
        }}

        input::placeholder, textarea::placeholder {{
            color: {pal['placeholder']} !important;
            -webkit-text-fill-color: {pal['placeholder']} !important;
            opacity: 1 !important;
        }}

        [data-baseweb="input"],
        [data-baseweb="base-input"],
        [data-baseweb="select"] > div {{
            background-color: {pal['input_bg']} !important;
            color: {pal['ink']} !important;
            border-color: {pal['line']} !important;
            border-radius: 10px !important;
        }}

        [data-baseweb="select"] span,
        [data-baseweb="select"] div,
        [role="listbox"],
        [role="option"] {{
            background-color: {pal['input_bg']} !important;
            color: {pal['ink']} !important;
        }}

        [role="option"]:hover {{
            background-color: {pal['card_soft']} !important;
        }}

        [data-baseweb="tab-list"] {{
            background-color: transparent !important;
            gap: 8px;
        }}
        button[data-baseweb="tab"] {{
            background-color: transparent !important;
        }}
        button[data-baseweb="tab"] p {{
            color: {pal['muted']} !important;
            font-weight: 600 !important;
        }}
        button[data-baseweb="tab"][aria-selected="true"] p {{
            color: {pal['eyebrow']} !important;
            font-weight: 700 !important;
        }}

        [data-testid="stExpander"] {{
            background-color: {pal['card']} !important;
            border: 1px solid {pal['line']} !important;
            border-radius: 12px !important;
        }}
        [data-testid="stExpander"] summary,
        [data-testid="stExpander"] summary p,
        [data-testid="stExpander"] summary span {{
            color: {pal['ink']} !important;
            font-weight: 600 !important;
        }}

        [data-testid="stAlert"],
        [data-testid="stAlert"] > div,
        [data-testid="stNotification"],
        [data-baseweb="notification"] {{
            background-color: {pal['alert_bg']} !important;
            border: 1px solid {pal['alert_border']} !important;
            border-radius: 10px !important;
        }}
        [data-testid="stAlert"] p,
        [data-testid="stAlert"] span,
        [data-testid="stAlert"] div,
        [data-baseweb="notification"] p,
        [data-baseweb="notification"] span,
        [data-baseweb="notification"] div {{
            color: {pal['alert_txt']} !important;
        }}

        button[kind="primary"],
        button[kind="primaryFormSubmit"],
        [data-testid="stBaseButton-primary"],
        [data-testid="stBaseButton-primaryFormSubmit"],
        [data-testid="stFormSubmitButton"] button {{
            background-color: {pal['btn_pri_bg']} !important;
            border: 1px solid {pal['btn_pri_border']} !important;
            color: #ffffff !important;
            border-radius: 10px !important;
            padding: 0.55rem 1.1rem !important;
            transition: all 0.2s ease !important;
        }}
        button[kind="primary"] p,
        button[kind="primary"] span,
        button[kind="primary"] div,
        button[kind="primaryFormSubmit"] p,
        button[kind="primaryFormSubmit"] span,
        button[kind="primaryFormSubmit"] div,
        [data-testid="stBaseButton-primary"] p,
        [data-testid="stBaseButton-primaryFormSubmit"] p,
        [data-testid="stFormSubmitButton"] button p,
        [data-testid="stFormSubmitButton"] button span,
        [data-testid="stFormSubmitButton"] button div {{
            color: #ffffff !important;
            -webkit-text-fill-color: #ffffff !important;
            font-weight: 700 !important;
        }}
        button[kind="primary"]:hover,
        button[kind="primaryFormSubmit"]:hover,
        [data-testid="stBaseButton-primary"]:hover,
        [data-testid="stBaseButton-primaryFormSubmit"]:hover,
        [data-testid="stFormSubmitButton"] button:hover {{
            background-color: {pal['btn_pri_hover']} !important;
            border-color: {pal['btn_pri_hover']} !important;
        }}
        button[kind="primary"]:disabled,
        button[kind="primaryFormSubmit"]:disabled {{
            opacity: 0.45 !important;
        }}

        button[kind="secondary"],
        button[kind="secondaryFormSubmit"],
        [data-testid="stBaseButton-secondary"],
        [data-testid="stDownloadButton"] button,
        [data-testid="stLinkButton"] a {{
            background-color: {pal['btn_sec_bg']} !important;
            border: 1px solid {pal['line']} !important;
            border-radius: 10px !important;
            transition: all 0.2s ease !important;
            text-decoration: none !important;
        }}
        button[kind="secondary"] p,
        button[kind="secondary"] span,
        button[kind="secondary"] div,
        button[kind="secondaryFormSubmit"] p,
        button[kind="secondaryFormSubmit"] span,
        [data-testid="stBaseButton-secondary"] p,
        [data-testid="stDownloadButton"] button p,
        [data-testid="stDownloadButton"] button span,
        [data-testid="stLinkButton"] a p,
        [data-testid="stLinkButton"] a span {{
            color: {pal['btn_sec_txt']} !important;
            -webkit-text-fill-color: {pal['btn_sec_txt']} !important;
            font-weight: 600 !important;
        }}
        button[kind="secondary"]:hover,
        [data-testid="stBaseButton-secondary"]:hover,
        [data-testid="stDownloadButton"] button:hover,
        [data-testid="stLinkButton"] a:hover {{
            border-color: {pal['eyebrow']} !important;
            background-color: {pal['btn_sec_hover']} !important;
        }}

        [data-testid="stForm"] {{
            background: {pal['card']} !important;
            border: 1px solid {pal['line']} !important;
            border-radius: 14px !important;
            padding: 1.3rem !important;
            box-shadow: 0 4px 16px rgba(0, 0, 0, 0.08);
        }}

        .eyebrow {{
            font-size: 0.74rem;
            font-weight: 700;
            letter-spacing: 0.14em;
            color: {pal['eyebrow']} !important;
            text-transform: uppercase;
            margin-bottom: 0.25rem;
        }}

        .top-navbar {{
            background: linear-gradient(135deg, #0e2620 0%, #173c32 100%) !important;
            padding: 16px 22px;
            border-radius: 16px 16px 0 0;
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 10px;
            border-bottom: 1px solid rgba(215, 247, 131, 0.22);
            width: 100%;
            box-sizing: border-box;
        }}
        .top-navbar.admin-nav {{
            background: linear-gradient(135deg, #101f2b 0%, #173c32 100%) !important;
        }}
        .top-navbar .brand {{
            color: #d7f783 !important;
            font-family: 'Space Grotesk', sans-serif;
            font-weight: 700;
            font-size: 1.2rem;
            letter-spacing: 0.5px;
        }}
        .top-navbar .sub {{
            color: #ffffff !important;
            font-size: 0.84rem;
            background: rgba(255, 255, 255, 0.12);
            padding: 5px 12px;
            border-radius: 999px;
        }}
        .top-navbar .sub b {{
            color: #d7f783 !important;
        }}

        div[data-testid="stHorizontalBlock"]:has(.nav-marker) {{
            background-color: #0e2620 !important;
            padding: 10px 14px;
            border-radius: 0 0 16px 16px;
            margin-top: -16px;
            margin-bottom: 1.6rem;
            gap: 6px;
            align-items: center;
            box-shadow: 0 10px 24px rgba(0, 0, 0, 0.14);
        }}
        div[data-testid="stHorizontalBlock"]:has(.nav-marker) button {{
            width: 100%;
            border-radius: 10px !important;
            border: none !important;
            padding: 0.5rem 0.55rem !important;
            font-size: 0.85rem !important;
            box-shadow: none !important;
        }}
        div[data-testid="stHorizontalBlock"]:has(.nav-marker) button[kind="secondary"] {{
            background-color: transparent !important;
        }}
        div[data-testid="stHorizontalBlock"]:has(.nav-marker) button[kind="secondary"] p,
        div[data-testid="stHorizontalBlock"]:has(.nav-marker) button[kind="secondary"] span {{
            color: #f0f6f2 !important;
            -webkit-text-fill-color: #f0f6f2 !important;
            font-weight: 500 !important;
        }}
        div[data-testid="stHorizontalBlock"]:has(.nav-marker) button[kind="secondary"]:hover {{
            background-color: rgba(215, 247, 131, 0.16) !important;
        }}
        div[data-testid="stHorizontalBlock"]:has(.nav-marker) button[kind="primary"] {{
            background-color: #d7f783 !important;
        }}
        div[data-testid="stHorizontalBlock"]:has(.nav-marker) button[kind="primary"] p,
        div[data-testid="stHorizontalBlock"]:has(.nav-marker) button[kind="primary"] span {{
            color: #0e2620 !important;
            -webkit-text-fill-color: #0e2620 !important;
            font-weight: 700 !important;
        }}

        .login-banner {{
            background: linear-gradient(135deg, #0e2620 0%, #194237 100%) !important;
            padding: 26px 28px;
            border-radius: 16px;
            margin-bottom: 1.2rem;
            border: 1px solid #265749;
            box-shadow: 0 12px 28px rgba(0, 0, 0, 0.16);
        }}
        .login-banner.admin-banner {{
            background: linear-gradient(135deg, #101f2b 0%, #163b32 100%) !important;
            border-color: #2f5c52;
        }}
        .login-banner .tag {{
            display: inline-block;
            background: rgba(215, 247, 131, 0.18);
            color: #d7f783 !important;
            font-size: 0.72rem;
            font-weight: 700;
            letter-spacing: 0.1em;
            padding: 4px 10px;
            border-radius: 999px;
            margin-bottom: 10px;
        }}
        .login-banner .banner-title {{
            color: #d7f783 !important;
            font-family: 'Space Grotesk', sans-serif;
            margin: 0 0 6px 0;
            font-size: 1.65rem;
            line-height: 1.25;
        }}
        .login-banner .banner-sub {{
            color: #eef5f1 !important;
            margin: 0;
            font-size: 0.92rem;
        }}

        .badge-shelter {{
            background: {pal['badge_sh_bg']};
            color: {pal['badge_sh_txt']} !important;
            padding: 3px 10px;
            border-radius: 999px;
            font-size: 0.73rem;
            font-weight: 700;
        }}
        .badge-masak {{
            background: {pal['badge_ms_bg']};
            color: {pal['badge_ms_txt']} !important;
            padding: 3px 10px;
            border-radius: 999px;
            font-size: 0.73rem;
            font-weight: 700;
        }}
        .badge-umum {{
            background: {pal['badge_um_bg']};
            color: {pal['badge_um_txt']} !important;
            padding: 3px 10px;
            border-radius: 999px;
            font-size: 0.73rem;
            font-weight: 700;
        }}

        code {{
            background-color: {pal['code_bg']} !important;
            color: {pal['code_txt']} !important;
            padding: 2px 6px !important;
            border-radius: 6px !important;
            font-weight: 600 !important;
        }}

        pre, pre code {{
            background-color: #111b16 !important;
            color: #f4f6f1 !important;
        }}

        div[data-testid="stMetric"] {{
            background: {pal['card']} !important;
            border: 1px solid {pal['line']} !important;
            padding: 15px 18px;
            border-radius: 14px;
            box-shadow: 0 2px 10px rgba(0, 0, 0, 0.05);
        }}
        div[data-testid="stMetric"] label,
        div[data-testid="stMetric"] [data-testid="stMetricLabel"] p {{
            color: {pal['muted']} !important;
            font-weight: 600 !important;
        }}
        div[data-testid="stMetric"] [data-testid="stMetricValue"] {{
            color: {pal['ink']} !important;
            font-weight: 700 !important;
        }}

        div[data-testid="stVerticalBlockBorderWrapper"] {{
            background: {pal['card']} !important;
            border-radius: 14px !important;
            border-color: {pal['line']} !important;
        }}

        hr {{
            border-color: {pal['line']} !important;
        }}

        @media (max-width: 768px) {{
            .block-container {{
                padding-top: 1.5rem !important;
                padding-left: 0.75rem !important;
                padding-right: 0.75rem !important;
            }}
            .top-navbar {{
                padding: 14px 16px;
            }}
            .top-navbar .brand {{
                font-size: 1.05rem;
            }}
            .login-banner {{
                padding: 20px 20px;
            }}
            .login-banner .banner-title {{
                font-size: 1.4rem;
            }}
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def buat_katalog_awal():
    daftar = [
        AlatShelter("A01", "Tenda Dome Kapasitas 2 Orang", 35000, 8),
        AlatShelter("A02", "Tenda Dome 4 Orang Double Layer", 55000, 6),
        AlatShelter("A03", "Tenda Keluarga Kapasitas 6 Orang", 85000, 3),
        AlatShelter("A04", "Flysheet Waterproof 3x4m + Tali", 15000, 10),
        AlatCamping("A05", "Sleeping Bag Polar Tebal", 15000, 12),
        AlatCamping("A06", "Matras Foil Aluminium Anti Lembab", 8000, 15),
        AlatCamping("A07", "Hammock Single + Webbing Kuat", 12000, 8),
        AlatCamping("A08", "Carrier 60L Ergonomis + Raincover", 30000, 7),
        AlatCamping("A09", "Tracking Pole Lipat (Sepasang)", 15000, 10),
        AlatCamping("A10", "Headlamp LED Rechargeable 500Lm", 12000, 10),
        AlatMasak("M01", "Kompor Portable Mini Windproof", 15000, 10, biaya_gas=5000),
        AlatMasak("M02", "Kompor Kotak Lipat + Pemantik", 18000, 8, biaya_gas=5000),
        AlatMasak("M03", "Nesting TNI / Cooking Set 3 Susun", 15000, 10, biaya_gas=5000),
        AlatMasak("M04", "Cooking Set DS-308 Lengkap", 22000, 6, biaya_gas=5000),
        AlatMasak("M05", "Grill Pan Lipat BBQ Outdoor", 20000, 5, biaya_gas=5000),
        AlatMasak("M06", "Teko Lipat Silikon Tahan Panas 1L", 12000, 7, biaya_gas=5000),
    ]
    return {a.kode: a for a in daftar}


def simpan_semua():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    save_state(
        st.session_state.catalog,
        st.session_state.renters,
        st.session_state.rentals,
        DB_PATH,
    )
    save_metadata(st.session_state.meta)


def reset_seluruh_data():
    for path in (DB_PATH, USERS_PATH, META_PATH):
        if os.path.exists(path):
            os.remove(path)
    for key in ("initialized", "akun_users", "meta", "keranjang", "nota_terakhir"):
        st.session_state.pop(key, None)


def initialize_state():
    if "theme" not in st.session_state:
        st.session_state.theme = "light"

    if "portal_mode" not in st.session_state:
        query_portal = st.query_params.get("portal", "penyewa")
        st.session_state.portal_mode = "admin" if str(query_portal).lower() == "admin" else "penyewa"

    if "meta" not in st.session_state:
        st.session_state.meta = load_metadata()

    if "initialized" not in st.session_state:
        restored = load_state(DB_PATH)
        if restored is not None:
            catalog, renters, _, rentals, report = restored
            st.session_state.catalog = catalog
            st.session_state.renters = renters
            st.session_state.rentals = rentals
            st.session_state.report = report
        else:
            st.session_state.catalog = buat_katalog_awal()
            st.session_state.renters = {}
            st.session_state.rentals = []
            st.session_state.report = Laporan("Jelajah Alam Rental")
            simpan_semua()
        st.session_state.initialized = True

    if "akun_users" not in st.session_state:
        st.session_state.akun_users = load_akun_users()


def toggle_theme():
    st.session_state.theme = "dark" if st.session_state.theme == "light" else "light"


def switch_portal(target: str):
    st.session_state.portal_mode = target
    st.query_params["portal"] = target
    st.rerun()


def get_daftar_alat_transaksi(trx):
    for attr in ("daftar_alat", "items", "_daftar_alat", "_items"):
        if hasattr(trx, attr):
            val = getattr(trx, attr)
            if isinstance(val, dict):
                return list(val.items())
            if isinstance(val, list):
                hasil = []
                for it in val:
                    if isinstance(it, tuple):
                        hasil.append(it)
                    elif hasattr(it, "alat") and hasattr(it, "jumlah"):
                        hasil.append((it.alat, it.jumlah))
                return hasil
    return []


def pastikan_penyewa_demo():
    if "P00" not in st.session_state.renters:
        st.session_state.renters["P00"] = Penyewa("P00", "Pengunjung Pendaki")
        st.session_state.meta["renter_wa"].setdefault("P00", "6281200000000")
        simpan_semua()


def login_sukses(username, akun):
    if akun["role"] == "Penyewa" and akun.get("id_penyewa") == "P00":
        pastikan_penyewa_demo()

    st.session_state.auth = {
        "logged_in": True,
        "username": username,
        "nama": akun["nama"],
        "role": akun["role"],
        "id_penyewa": akun.get("id_penyewa"),
        "wa": akun.get("wa", ""),
    }
    st.session_state.page = "Ringkasan" if akun["role"] == "Admin" else "Katalog Alat"
    st.rerun()


def render_login_penyewa():
    """Portal khusus Pelanggan / Penyewa — tanpa opsi Daftar Admin."""
    _, col_mid, _ = st.columns([1, 1.35, 1])
    with col_mid:
        label_tema = "🌙 Mode Gelap" if st.session_state.theme == "light" else "☀️ Mode Terang"
        col_l, col_r = st.columns([1.8, 1.4])
        with col_l:
            if st.button("🔐 Portal Petugas Admin", key="go_admin_portal", use_container_width=True):
                switch_portal("admin")
        with col_r:
            if st.button(label_tema, key="login_theme_penyewa", use_container_width=True):
                toggle_theme()
                st.rerun()

        st.markdown(
            """
            <div class="login-banner">
                <span class="tag">PORTAL PENYEWA • OUTDOOR RENTAL</span>
                <h1 class="banner-title">▲ JELAJAH ALAM RENTAL</h1>
                <p class="banner-sub">Sewa perlengkapan pendakian & berkemah secara mudah dan cepat</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

        tab_masuk, tab_daftar = st.tabs(["Masuk Akun Penyewa", "Daftar Akun Baru"])

        with tab_masuk:
            with st.form("form_login_penyewa"):
                username = st.text_input("Username Penyewa", placeholder="Masukkan username Anda").strip().lower()
                password = st.text_input("Password", type="password", placeholder="Masukkan kata sandi")
                submit = st.form_submit_button("Masuk ke Aplikasi", type="primary", use_container_width=True)

                if submit:
                    akun_db = st.session_state.akun_users
                    if username not in akun_db or not verify_password(password, akun_db[username].get("password_hash", "")):
                        show_notice("Username atau password tidak sesuai.", "error")
                    elif akun_db[username]["role"] != "Penyewa":
                        show_notice("Akun ini adalah akun Petugas. Silakan masuk melalui Portal Petugas Admin.", "warning")
                    else:
                        login_sukses(username, akun_db[username])

            c_b1, c_b2 = st.columns(2)
            with c_b1:
                if st.button("Demo Penyewa", use_container_width=True):
                    login_sukses("penyewa", st.session_state.akun_users["penyewa"])
            with c_b2:
                st.link_button(
                    f"💬 Tanya Admin ({WA_ADMIN_DISPLAY})",
                    buat_link_wa(WA_ADMIN_NUMBER, "Halo Admin Jelajah Alam Rental, saya ingin bertanya tentang sewa alat camping."),
                    use_container_width=True,
                )

        with tab_daftar:
            with st.form("form_register_penyewa"):
                nama_baru = st.text_input("Nama Lengkap", placeholder="Contoh: Raka Pratama").strip()
                wa_baru = st.text_input("Nomor WhatsApp Aktif", placeholder="Contoh: 0895380108669 / +62 895...").strip()
                user_baru = st.text_input("Username Baru", placeholder="Contoh: raka").strip().lower()
                pass_baru = st.text_input("Password Baru", type="password", placeholder="Minimal 4 karakter")
                tipe_member = st.selectbox(
                    "Jenis Keanggotaan",
                    ["Reguler (Diskon 0%)", "Member Pendaki (Diskon 10%)"],
                )
                daftar_btn = st.form_submit_button("Daftar & Masuk Sekarang", type="primary", use_container_width=True)

                if daftar_btn:
                    akun_db = st.session_state.akun_users
                    wa_clean = normalisasi_wa(wa_baru)
                    if not nama_baru or not wa_baru or not user_baru or not pass_baru:
                        show_notice("Semua kolom wajib diisi termasuk Nomor WhatsApp.", "warning")
                    elif len(wa_clean) < 10:
                        show_notice("Nomor WhatsApp tidak valid (minimal 10 digit angka).", "warning")
                    elif len(pass_baru) < 4:
                        show_notice("Password minimal 4 karakter.", "warning")
                    elif user_baru in akun_db:
                        show_notice("Username sudah terdaftar. Silakan gunakan username lain.", "error")
                    else:
                        try:
                            nomor_baru = len(st.session_state.renters) + 1
                            id_baru = f"P{nomor_baru:02d}"
                            while id_baru in st.session_state.renters:
                                nomor_baru += 1
                                id_baru = f"P{nomor_baru:02d}"

                            if "Member" in tipe_member:
                                obj_penyewa = PenyewaPendaki(id_baru, nama_baru, 10)
                            else:
                                obj_penyewa = Penyewa(id_baru, nama_baru)

                            st.session_state.renters[id_baru] = obj_penyewa
                            st.session_state.meta["renter_wa"][id_baru] = wa_clean
                            simpan_semua()

                            akun_db[user_baru] = {
                                "password_hash": hash_password(pass_baru),
                                "nama": nama_baru,
                                "role": "Penyewa",
                                "id_penyewa": id_baru,
                                "wa": wa_clean,
                            }
                            save_akun_users(akun_db)
                            login_sukses(user_baru, akun_db[user_baru])
                        except RentalError as e:
                            show_notice(str(e), "error")


def render_login_admin():
    """Portal khusus Petugas / Admin — tanpa form Daftar Penyewa."""
    _, col_mid, _ = st.columns([1, 1.35, 1])
    with col_mid:
        label_tema = "🌙 Mode Gelap" if st.session_state.theme == "light" else "☀️ Mode Terang"
        col_l, col_r = st.columns([1.8, 1.4])
        with col_l:
            if st.button("← Kembali ke Portal Penyewa", key="go_penyewa_portal", use_container_width=True):
                switch_portal("penyewa")
        with col_r:
            if st.button(label_tema, key="login_theme_admin", use_container_width=True):
                toggle_theme()
                st.rerun()

        st.markdown(
            """
            <div class="login-banner admin-banner">
                <span class="tag">PORTAL PETUGAS & ADMIN</span>
                <h1 class="banner-title">▲ JELAJAH ALAM — ADMIN</h1>
                <p class="banner-sub">Panel Manajemen Inventaris, Transaksi Penyewaan & Laporan Keuangan</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

        tab_masuk_admin, tab_daftar_admin = st.tabs(["Masuk Petugas Admin", "Registrasi Admin Baru"])

        with tab_masuk_admin:
            with st.form("form_login_admin"):
                username = st.text_input("Username Admin", placeholder="Masukkan username admin (misal: admin / mikail)").strip().lower()
                password = st.text_input("Password Admin", type="password", placeholder="Masukkan kata sandi admin")
                submit = st.form_submit_button("Masuk ke Panel Admin", type="primary", use_container_width=True)

                if submit:
                    akun_db = st.session_state.akun_users
                    if username not in akun_db or not verify_password(password, akun_db[username].get("password_hash", "")):
                        show_notice("Username atau password admin tidak sesuai.", "error")
                    elif akun_db[username]["role"] != "Admin":
                        show_notice("Akses ditolak. Akun ini bukan akun Petugas Admin.", "error")
                    else:
                        login_sukses(username, akun_db[username])

            if st.button("Masuk Cepat Demo Admin", use_container_width=True):
                login_sukses("admin", st.session_state.akun_users["admin"])

        with tab_daftar_admin:
            with st.form("form_register_admin"):
                nama_admin = st.text_input("Nama Petugas Admin", placeholder="Contoh: Mikail Sani").strip()
                user_admin = st.text_input("Username Admin", placeholder="Contoh: mikail_admin").strip().lower()
                pass_admin = st.text_input("Password Admin", type="password", placeholder="Minimal 4 karakter")
                kode_otorisasi = st.text_input(
                    "Kode Otorisasi Pemilik",
                    type="password",
                    placeholder="Masukkan kode akses admin",
                ).strip()
                daftar_admin_btn = st.form_submit_button("Daftarkan Akun Admin", type="primary", use_container_width=True)

                if daftar_admin_btn:
                    akun_db = st.session_state.akun_users
                    if not nama_admin or not user_admin or not pass_admin or not kode_otorisasi:
                        show_notice("Semua kolom wajib diisi.", "warning")
                    elif kode_otorisasi != KODE_RAHASIA_ADMIN:
                        show_notice("Kode Otorisasi salah. Pendaftaran admin ditolak.", "error")
                    elif len(pass_admin) < 4:
                        show_notice("Password minimal 4 karakter.", "warning")
                    elif user_admin in akun_db:
                        show_notice("Username sudah terdaftar. Silakan gunakan username lain.", "error")
                    else:
                        akun_db[user_admin] = {
                            "password_hash": hash_password(pass_admin),
                            "nama": nama_admin,
                            "role": "Admin",
                            "id_penyewa": None,
                            "wa": WA_ADMIN_NUMBER,
                        }
                        save_akun_users(akun_db)
                        login_sukses(user_admin, akun_db[user_admin])


def dashboard():
    st.markdown('<div class="eyebrow">PANEL ADMIN • JELAJAH ALAM</div>', unsafe_allow_html=True)
    st.markdown("## Ringkasan operasional")
    st.caption(f"Kontak Operasional Toko: {WA_ADMIN_DISPLAY} • Pantau penyewaan aktif, pengajuan kembali, dan stok.")

    catalog = st.session_state.catalog
    renters = st.session_state.renters
    rentals = st.session_state.rentals
    report = st.session_state.report
    trx_meta = st.session_state.meta.get("trx_meta", {})

    total_unit = sum(a.stok for a in catalog.values())
    aktif_list = [t for t in rentals if not t.dikembalikan]
    pengajuan_list = [
        t for t in aktif_list
        if trx_meta.get(t.id_penyewaan, {}).get("ajukan_kembali")
    ]
    total_denda = sum(m.get("denda", 0) for m in trx_meta.values())
    omzet_total = report.total_pendapatan() + total_denda

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Stok Tersedia", f"{total_unit} Unit", f"{len(catalog)} Jenis Alat")
    c2.metric("Sedang Disewa", f"{len(aktif_list)} Transaksi", f"{len(pengajuan_list)} Ajukan Kembali")
    c3.metric("Penyewa Terdaftar", f"{len(renters)} Orang")
    c4.metric("Total Pendapatan", rupiah(omzet_total))

    st.divider()

    col_kiri, col_kanan = st.columns([1.4, 1])
    with col_kiri:
        st.markdown("### Transaksi Sedang Berjalan")
        if not aktif_list:
            show_notice("Belum ada penyewaan yang sedang aktif saat ini.", "info")
        else:
            for trx in aktif_list[-6:]:
                m = trx_meta.get(trx.id_penyewaan, {})
                tgl_kembali = m.get("tgl_kembali", "-")
                ajukan = m.get("ajukan_kembali", False)
                status_tag = " 🔔 **MENUNGGU CEK FISIK**" if ajukan else ""
                with st.container(border=True):
                    st.markdown(f"**`{trx.id_penyewaan}`** — {trx.penyewa.nama} ({trx.lama_hari} hari){status_tag}")
                    daftar_it = get_daftar_alat_transaksi(trx)
                    items_str = ", ".join(f"{al.nama} x{jml}" for al, jml in daftar_it)
                    st.caption(f"{items_str} • Jatuh Tempo: **{tgl_kembali}** • Total: **{rupiah(trx.total_bayar())}**")

    with col_kanan:
        st.markdown("### Alat Stok Menipis (≤ 3 Unit)")
        menipis = [a for a in catalog.values() if a.stok <= 3]
        if not menipis:
            show_notice("Semua stok perlengkapan dalam kondisi aman.", "success")
        else:
            for alat in menipis:
                with st.container(border=True):
                    st.markdown(f"**{alat.kode}** — {alat.nama}")
                    st.caption(f"Sisa stok: **{alat.stok} unit** • Tarif: {rupiah(get_tarif(alat))}/hari")

    st.divider()
    with st.expander("⚠️ Pengaturan & Reset Data Sistem (Admin)"):
        st.caption("Menghapus seluruh transaksi, data penyewa tambahan, dan akun baru, lalu mengembalikan katalog ke kondisi awal.")
        konfirmasi_reset = st.checkbox("Saya yakin ingin menghapus seluruh data tersimpan", key="konfirmasi_reset_db")
        if st.button("Reset Seluruh Data ke Awal", type="primary", disabled=not konfirmasi_reset):
            reset_seluruh_data()
            st.session_state.auth = {"logged_in": False}
            st.session_state.portal_mode = "admin"
            st.rerun()


def catalog_page():
    is_admin = st.session_state.auth.get("role") == "Admin"
    eyebrow_txt = "MANAJEMEN KATALOG • ADMIN" if is_admin else "JELAJAH ALAM RENTAL"
    st.markdown(f'<div class="eyebrow">{eyebrow_txt}</div>', unsafe_allow_html=True)
    st.markdown("## Katalog perlengkapan")
    st.caption("Pilih perlengkapan pendakian & camping. Sewa Shelter ≥ 3 hari otomatis diskon 10%.")

    col_f1, col_f2, col_f3 = st.columns([2, 1.2, 1])
    with col_f1:
        cari = st.text_input("Cari nama atau kode alat", placeholder="Contoh: Tenda, Kompor, Carrier...").strip().lower()
    with col_f2:
        kategori = st.selectbox("Filter Kategori", ["Semua Kategori", "Shelter & Tenda", "Alat Masak", "Perlengkapan Umum"])
    with col_f3:
        st.write("")
        st.write("")
        hanya_tersedia = st.checkbox("Hanya stok tersedia", value=False)

    semua_alat = list(st.session_state.catalog.values())
    hasil = []
    for alat in semua_alat:
        is_shelter = isinstance(alat, AlatShelter)
        is_masak = isinstance(alat, AlatMasak)
        if kategori == "Shelter & Tenda" and not is_shelter:
            continue
        if kategori == "Alat Masak" and not is_masak:
            continue
        if kategori == "Perlengkapan Umum" and (is_shelter or is_masak):
            continue
        if hanya_tersedia and alat.stok <= 0:
            continue
        if cari and cari not in alat.nama.lower() and cari not in alat.kode.lower():
            continue
        hasil.append(alat)

    st.caption(f"Menampilkan **{len(hasil)}** dari **{len(semua_alat)}** perlengkapan")

    cols = st.columns(3)
    for idx, alat in enumerate(hasil):
        with cols[idx % 3]:
            with st.container(border=True):
                if isinstance(alat, AlatShelter):
                    badge = '<span class="badge-shelter">SHELTER</span>'
                    ket = "Diskon lama sewa 10% (≥ 3 hari)"
                elif isinstance(alat, AlatMasak):
                    badge = '<span class="badge-masak">ALAT MASAK</span>'
                    ket = f"Termasuk biaya gas {rupiah(get_biaya_gas(alat))}"
                else:
                    badge = '<span class="badge-umum">PERLENGKAPAN</span>'
                    ket = "Tarif standar per hari"

                st.markdown(f"{badge} &nbsp; **`{alat.kode}`**", unsafe_allow_html=True)
                st.markdown(f"#### {alat.nama}")
                st.markdown(f"**{rupiah(get_tarif(alat))}** / hari")
                st.caption(ket)

                if alat.stok > 0:
                    show_notice(f"Tersedia: {alat.stok} unit", "success")
                else:
                    show_notice("Stok habis", "error")

                if is_admin:
                    cs1, cs2 = st.columns(2)
                    with cs1:
                        if st.button("+1 Stok", key=f"plus_{alat.kode}", use_container_width=True):
                            alat.stok += 1
                            simpan_semua()
                            st.rerun()
                    with cs2:
                        if st.button("-1 Stok", key=f"min_{alat.kode}", disabled=alat.stok <= 0, use_container_width=True):
                            alat.stok -= 1
                            simpan_semua()
                            st.rerun()

    if not is_admin:
        st.divider()
        st.link_button(
            f"💬 Konsultasi Ukuran Tenda / Perlengkapan via WhatsApp ({WA_ADMIN_DISPLAY})",
            buat_link_wa(WA_ADMIN_NUMBER, "Halo Admin Jelajah Alam Rental, saya ingin konsultasi perlengkapan camping yang tersedia."),
            use_container_width=True,
        )

    if is_admin:
        st.divider()
        with st.expander("+ Tambah Perlengkapan Baru ke Katalog"):
            with st.form("form_tambah_alat"):
                c1, c2 = st.columns(2)
                kode_baru = c1.text_input("Kode Alat", placeholder="Contoh: A11 atau M07").strip().upper()
                jenis_baru = c2.selectbox("Kategori", ["AlatShelter", "AlatMasak", "AlatCamping"])
                nama_alat = st.text_input("Nama Perlengkapan").strip()
                c3, c4, c5 = st.columns(3)
                tarif_baru = c3.number_input("Tarif / Hari (Rp)", min_value=1000, step=1000, value=15000)
                stok_baru = c4.number_input("Jumlah Stok", min_value=1, step=1, value=5)
                gas_baru = c5.number_input("Biaya Gas (Khusus AlatMasak)", min_value=0, step=1000, value=5000)

                if st.form_submit_button("Simpan Alat Baru", type="primary"):
                    try:
                        if kode_baru in st.session_state.catalog:
                            show_notice("Kode alat sudah terdaftar.", "error")
                        else:
                            if jenis_baru == "AlatShelter":
                                item_baru = AlatShelter(kode_baru, nama_alat, tarif_baru, stok_baru)
                            elif jenis_baru == "AlatMasak":
                                item_baru = AlatMasak(kode_baru, nama_alat, tarif_baru, stok_baru, biaya_gas=gas_baru)
                            else:
                                item_baru = AlatCamping(kode_baru, nama_alat, tarif_baru, stok_baru)
                            st.session_state.catalog[kode_baru] = item_baru
                            simpan_semua()
                            show_notice(f"{nama_alat} berhasil ditambahkan!", "success")
                            st.rerun()
                    except RentalError as e:
                        show_notice(str(e), "error")


def renters_page():
    st.markdown('<div class="eyebrow">PANEL ADMIN • JELAJAH ALAM</div>', unsafe_allow_html=True)
    st.markdown("## Data penyewa")
    st.caption("Daftar pelanggan, kontak WhatsApp, status keanggotaan, dan riwayat belanja.")

    renters = st.session_state.renters
    rentals = st.session_state.rentals
    renter_wa = st.session_state.meta.get("renter_wa", {})

    if not renters:
        show_notice("Data penyewa masih kosong. Silakan tambahkan penyewa baru di bawah ini.", "info")
    else:
        rows = []
        for p in renters.values():
            trx_p = [t for t in rentals if t.penyewa.id_penyewa == p.id_penyewa]
            is_member = isinstance(p, PenyewaPendaki)
            attr_diskon = getattr(p, "persen_diskon", None)
            if callable(attr_diskon):
                nilai_diskon = attr_diskon()
            elif attr_diskon is not None:
                nilai_diskon = attr_diskon
            else:
                nilai_diskon = 10 if is_member else 0

            persen_diskon = int(round(nilai_diskon * 100)) if 0 < float(nilai_diskon) < 1 else int(nilai_diskon)
            wa_p = renter_wa.get(p.id_penyewa, "-")

            rows.append(
                {
                    "ID": p.id_penyewa,
                    "Nama": p.nama,
                    "No. WhatsApp": f"+{wa_p}" if wa_p and wa_p != "-" else "-",
                    "Status": "Member Pendaki" if is_member else "Reguler",
                    "Diskon": f"{persen_diskon}%",
                    "Total transaksi": len(trx_p),
                    "Total belanja": rupiah(sum(t.total_bayar() for t in trx_p)),
                }
            )
        st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()
    st.markdown("### Tambah Penyewa Baru (Walk-In)")
    with st.form("form_tambah_penyewa"):
        c1, c2, c3, c4 = st.columns([0.9, 1.7, 1.5, 1.4])
        id_p = c1.text_input("ID Penyewa", value=f"P{len(renters) + 1:02d}").strip().upper()
        nama_p = c2.text_input("Nama Lengkap", placeholder="Nama penyewa").strip()
        wa_p = c3.text_input("No. WhatsApp", placeholder="0895380108669").strip()
        tipe_p = c4.selectbox("Keanggotaan", ["Reguler (0%)", "Member Pendaki (10%)"])

        if st.form_submit_button("Simpan Penyewa", type="primary"):
            try:
                wa_clean = normalisasi_wa(wa_p)
                if id_p in renters:
                    show_notice("ID penyewa sudah digunakan.", "error")
                elif len(wa_clean) < 10:
                    show_notice("Nomor WhatsApp penyewa wajib diisi (minimal 10 digit).", "warning")
                else:
                    baru = (
                        PenyewaPendaki(id_p, nama_p, 10)
                        if "Member" in tipe_p
                        else Penyewa(id_p, nama_p)
                    )
                    st.session_state.renters[id_p] = baru
                    st.session_state.meta["renter_wa"][id_p] = wa_clean
                    simpan_semua()
                    show_notice(f"Penyewa {nama_p} berhasil disimpan.", "success")
                    st.rerun()
            except RentalError as e:
                show_notice(str(e), "error")


def rental_page():
    user = st.session_state.auth
    is_penyewa = user.get("role") == "Penyewa"
    eyebrow_txt = "PORTAL PENYEWA • JELAJAH ALAM" if is_penyewa else "PANEL ADMIN • JELAJAH ALAM"
    st.markdown(f'<div class="eyebrow">{eyebrow_txt}</div>', unsafe_allow_html=True)
    st.markdown("## Sewa perlengkapan" if is_penyewa else "## Transaksi sewa")
    st.caption("Pilih perlengkapan, tentukan tanggal pengambilan & durasi, lalu konfirmasi pesanan.")

    renters_all = list(st.session_state.renters.values())
    if is_penyewa and user.get("id_penyewa") in st.session_state.renters:
        renters = [st.session_state.renters[user["id_penyewa"]]]
    else:
        renters = renters_all

    katalog_tersedia = [a for a in st.session_state.catalog.values() if a.stok > 0]

    if not renters:
        show_notice("Belum ada data penyewa terdaftar. Tambahkan penyewa terlebih dahulu di menu Data Penyewa.", "warning")
        return

    if not katalog_tersedia:
        show_notice("Seluruh stok alat sedang habis disewa.", "error")
        return

    if "keranjang" not in st.session_state:
        st.session_state.keranjang = []

    col_kiri, col_kanan = st.columns([1.3, 1])

    with col_kiri:
        st.markdown("### 1. Pilih Perlengkapan")
        with st.form("form_tambah_keranjang"):
            pilihan_alat = st.selectbox(
                "Pilih Alat",
                katalog_tersedia,
                format_func=lambda a: f"[{a.kode}] {a.nama} — {rupiah(get_tarif(a))}/hari (Stok: {a.stok})",
            )
            qty = st.number_input("Jumlah Unit", min_value=1, max_value=pilihan_alat.stok, value=1, step=1)
            if st.form_submit_button("+ Tambah ke Keranjang", use_container_width=True):
                sudah_ada = False
                for item in st.session_state.keranjang:
                    if item["alat"].kode == pilihan_alat.kode:
                        if item["jumlah"] + qty <= pilihan_alat.stok:
                            item["jumlah"] += qty
                        else:
                            show_notice("Total jumlah melebihi stok tersedia.", "error")
                        sudah_ada = True
                        break
                if not sudah_ada:
                    st.session_state.keranjang.append({"alat": pilihan_alat, "jumlah": qty})
                st.rerun()

        if st.session_state.keranjang:
            st.markdown("### Daftar Item Dipilih")
            for idx, item in enumerate(st.session_state.keranjang):
                with st.container(border=True):
                    ci1, ci2 = st.columns([4, 1])
                    ci1.markdown(
                        f"**{item['alat'].nama}** (`{item['alat'].kode}`) — "
                        f"**{item['jumlah']} unit** × {rupiah(get_tarif(item['alat']))}/hari"
                    )
                    if ci2.button("Hapus", key=f"del_cart_{idx}"):
                        st.session_state.keranjang.pop(idx)
                        st.rerun()

    with col_kanan:
        st.markdown("### 2. Detail Penyewaan")
        with st.container(border=True):
            if is_penyewa:
                penyewa_terpilih = renters[0]
                status_member = "Member Pendaki (Diskon 10%)" if isinstance(penyewa_terpilih, PenyewaPendaki) else "Reguler"
                wa_aktif = st.session_state.meta["renter_wa"].get(penyewa_terpilih.id_penyewa, "-")
                st.markdown(f"**Penyewa:** {penyewa_terpilih.nama} (`{penyewa_terpilih.id_penyewa}`)")
                st.caption(f"Keanggotaan: {status_member} • WA: +{wa_aktif}")
            else:
                penyewa_terpilih = st.selectbox(
                    "Pilih Penyewa",
                    renters,
                    format_func=lambda p: f"{p.id_penyewa} — {p.nama} ({'Member Pendaki' if isinstance(p, PenyewaPendaki) else 'Reguler'})",
                )

            tgl_mulai = st.date_input("Tanggal Pengambilan Alat", value=date.today(), min_value=date.today())
            lama_hari = st.number_input("Lama Sewa (Hari)", min_value=1, max_value=30, value=2, step=1)
            tgl_kembali = tgl_mulai + timedelta(days=int(lama_hari))
            st.caption(f"Jadwal Pengembalian (Jatuh Tempo): **{tgl_kembali.strftime('%d-%m-%Y')}**")

            jaminan = st.selectbox("Jaminan Identitas saat Pengambilan", ["KTP Asli", "SIM Asli", "Kartu Mahasiswa / Pelajar"])

            if st.session_state.keranjang:
                try:
                    preview_trx = Penyewaan("PREVIEW", penyewa_terpilih, lama_hari)
                    for it in st.session_state.keranjang:
                        preview_trx.tambah_alat(it["alat"], it["jumlah"])

                    st.divider()
                    st.write(f"Subtotal Alat: **{rupiah(preview_trx.subtotal())}**")
                    st.write(f"Diskon Keanggotaan: **- {rupiah(preview_trx.diskon())}**")
                    st.markdown(f"### Total Bayar: {rupiah(preview_trx.total_bayar())}")

                    btn_label = "Konfirmasi Booking Sewa" if is_penyewa else "Proses Transaksi Sewa"
                    if st.button(btn_label, type="primary", use_container_width=True):
                        no_trx = len(st.session_state.rentals) + 1
                        id_trx = f"S{no_trx:02d}"
                        while any(t.id_penyewaan == id_trx for t in st.session_state.rentals):
                            no_trx += 1
                            id_trx = f"S{no_trx:02d}"

                        trx_baru = Penyewaan(id_trx, penyewa_terpilih, lama_hari)
                        for it in st.session_state.keranjang:
                            trx_baru.tambah_alat(it["alat"], it["jumlah"])

                        trx_baru.proses()
                        st.session_state.rentals.append(trx_baru)
                        st.session_state.report.catat(trx_baru)

                        daftar_str = ", ".join(f"{it['alat'].nama} x{it['jumlah']}" for it in st.session_state.keranjang)
                        st.session_state.meta["trx_meta"][id_trx] = {
                            "tgl_mulai": tgl_mulai.strftime("%Y-%m-%d"),
                            "tgl_kembali": tgl_kembali.strftime("%Y-%m-%d"),
                            "jaminan": jaminan,
                            "ajukan_kembali": False,
                            "denda": 0,
                        }

                        st.session_state.keranjang = []
                        nota_teks = (
                            f"{st.session_state.report.cetak_nota(trx_baru)}\n"
                            f"Ambil    : {tgl_mulai.strftime('%d-%m-%Y')}\n"
                            f"Kembali  : {tgl_kembali.strftime('%d-%m-%Y')}\n"
                            f"Jaminan  : {jaminan}\n"
                            f"WA Toko  : {WA_ADMIN_DISPLAY}"
                        )
                        st.session_state.nota_terakhir = {
                            "id": id_trx,
                            "teks": nota_teks,
                            "wa_pesan": (
                                f"Halo Admin Jelajah Alam Rental, saya *{penyewa_terpilih.nama}* "
                                f"telah membuat pesanan sewa *{id_trx}*:\n"
                                f"- Alat: {daftar_str}\n"
                                f"- Ambil: {tgl_mulai.strftime('%d-%m-%Y')} | Kembali: {tgl_kembali.strftime('%d-%m-%Y')} ({lama_hari} hari)\n"
                                f"- Total: {rupiah(trx_baru.total_bayar())}\n"
                                f"Mohon konfirmasi kesiapan barang. Terima kasih!"
                            ),
                        }
                        simpan_semua()
                        st.rerun()
                except RentalError as e:
                    show_notice(str(e), "error")
            else:
                show_notice("Tambahkan minimal 1 perlengkapan ke keranjang untuk melihat rincian biaya.", "info")

        if st.session_state.get("nota_terakhir"):
            nota_obj = st.session_state.nota_terakhir
            with st.expander("Lihat & Unduh Bukti / Nota Sewa", expanded=True):
                st.code(nota_obj["teks"], language="text")
                st.download_button(
                    "Unduh Bukti Sewa (.txt)",
                    data=nota_obj["teks"],
                    file_name=f"nota_{nota_obj['id']}_jelajah_alam.txt",
                    mime="text/plain",
                    use_container_width=True,
                )
                if is_penyewa:
                    st.link_button(
                        f"📲 Kirim Bukti Booking ke WhatsApp Admin ({WA_ADMIN_DISPLAY})",
                        buat_link_wa(WA_ADMIN_NUMBER, nota_obj["wa_pesan"]),
                        use_container_width=True,
                    )


def returns_page():
    user = st.session_state.auth
    is_penyewa = user.get("role") == "Penyewa"
    eyebrow_txt = "RIWAYAT & PENGEMBALIAN SAYA" if is_penyewa else "PANEL ADMIN • VERIFIKASI PENGEMBALIAN"
    st.markdown(f'<div class="eyebrow">{eyebrow_txt}</div>', unsafe_allow_html=True)
    st.markdown("## Sewa saya & pengembalian" if is_penyewa else "## Pengembalian & verifikasi alat")
    st.caption(
        "Ajukan pengembalian saat Anda hendak menyerahkan alat ke toko. Stok akan otomatis diperbarui setelah Admin memeriksa fisik barang."
        if is_penyewa
        else "Verifikasi kelengkapan fisik barang yang dikembalikan penyewa, hitung denda keterlambatan/kerusakan, dan pulihkan stok."
    )

    rentals = st.session_state.rentals
    trx_meta = st.session_state.meta.get("trx_meta", {})
    renter_wa = st.session_state.meta.get("renter_wa", {})

    if is_penyewa and user.get("id_penyewa"):
        rentals = [t for t in rentals if t.penyewa.id_penyewa == user["id_penyewa"]]

    aktif_list = [t for t in rentals if not t.dikembalikan]
    selesai_list = [t for t in rentals if t.dikembalikan]

    c1, c2, c3 = st.columns(3)
    c1.metric("Sedang Disewa (Aktif)", f"{len(aktif_list)} Transaksi")
    c2.metric("Sudah Selesai", f"{len(selesai_list)} Transaksi")
    total_unit_keluar = sum(
        sum(jml for _, jml in get_daftar_alat_transaksi(t)) for t in aktif_list
    )
    c3.metric("Total Unit Disewa", f"{total_unit_keluar} Unit")

    st.divider()

    if not aktif_list:
        show_notice("Tidak ada perlengkapan yang sedang disewa saat ini.", "success")
    else:
        hasil = aktif_list
        if not is_penyewa:
            cari = st.text_input(
                "Cari Transaksi Aktif",
                placeholder="Ketik ID transaksi (S01, S02...) atau nama penyewa...",
            ).strip().lower()
            hasil = [
                t for t in aktif_list
                if cari in t.id_penyewaan.lower() or cari in t.penyewa.nama.lower()
            ]
            if not hasil:
                show_notice("Tidak ada transaksi aktif yang sesuai dengan kata kunci pencarian.", "warning")

        hari_ini = date.today()
        for trx in hasil:
            m = trx_meta.setdefault(trx.id_penyewaan, {})
            tgl_mulai_str = m.get("tgl_mulai", "-")
            tgl_kembali_str = m.get("tgl_kembali", "-")
            ajukan_kembali = m.get("ajukan_kembali", False)

            hari_telat = 0
            if tgl_kembali_str and tgl_kembali_str != "-":
                try:
                    dt_kembali = datetime.strptime(tgl_kembali_str, "%Y-%m-%d").date()
                    if hari_ini > dt_kembali:
                        hari_telat = (hari_ini - dt_kembali).days
                except ValueError:
                    pass

            with st.container(border=True):
                col_info, col_aksi = st.columns([2.8, 1.7])
                with col_info:
                    badge_status = ""
                    if hari_telat > 0:
                        badge_status += f" ⚠️ **TERLAMBAT {hari_telat} HARI**"
                    if ajukan_kembali:
                        badge_status += " 🔔 **PENGAJUAN PENGEMBALIAN**"

                    st.markdown(f"### `{trx.id_penyewaan}` — {trx.penyewa.nama}{badge_status}")
                    status_lbl = "Member Pendaki" if isinstance(trx.penyewa, PenyewaPendaki) else "Reguler"
                    st.caption(
                        f"Status: **{status_lbl}** • "
                        f"Ambil: **{tgl_mulai_str}** • Jatuh Tempo: **{tgl_kembali_str}** ({trx.lama_hari} Hari) • "
                        f"Biaya Sewa: **{rupiah(trx.total_bayar())}**"
                    )
                    daftar_it = get_daftar_alat_transaksi(trx)
                    rincian = " • ".join(f"**{al.nama}** ({jml} unit)" for al, jml in daftar_it)
                    st.markdown(f"Perlengkapan: {rincian}")

                    if not is_penyewa:
                        wa_cust = renter_wa.get(trx.penyewa.id_penyewa, "")
                        if wa_cust and len(wa_cust) >= 10:
                            pesan_ingatkan = (
                                f"Halo Kak *{trx.penyewa.nama}*, kami dari *Jelajah Alam Rental* mengingatkan "
                                f"untuk transaksi sewa *{trx.id_penyewaan}* dengan jadwal pengembalian *{tgl_kembali_str}*. Terima kasih!"
                            )
                            st.link_button(
                                f"💬 Hubungi Penyewa via WA (+{wa_cust})",
                                buat_link_wa(wa_cust, pesan_ingatkan),
                            )

                with col_aksi:
                    if is_penyewa:
                        if ajukan_kembali:
                            show_notice("Pengajuan pengembalian terkirim. Silakan serahkan alat ke toko untuk dicek Admin.", "info")
                        else:
                            cek_ajukan = st.checkbox("Saya siap menyerahkan alat ke toko", key=f"ajk_{trx.id_penyewaan}")
                            if st.button(
                                "Ajukan Pengembalian",
                                key=f"btn_ajk_{trx.id_penyewaan}",
                                type="primary",
                                disabled=not cek_ajukan,
                                use_container_width=True,
                            ):
                                m["ajukan_kembali"] = True
                                m["waktu_ajukan"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                                simpan_semua()
                                st.rerun()

                        st.link_button(
                            "📲 Konfirmasi Pengembalian via WA Admin",
                            buat_link_wa(
                                WA_ADMIN_NUMBER,
                                f"Halo Admin Jelajah Alam Rental, saya *{trx.penyewa.nama}* ingin mengembalikan alat untuk transaksi *{trx.id_penyewaan}*.",
                            ),
                            use_container_width=True,
                        )
                    else:
                        estimasi_denda = hari_telat * 15000
                        denda_nominal = st.number_input(
                            "Denda Telat/Rusak (Rp)",
                            min_value=0,
                            step=5000,
                            value=estimasi_denda,
                            key=f"denda_{trx.id_penyewaan}",
                        )
                        cek = st.checkbox("Fisik alat dicek lengkap & bersih", key=f"cek_{trx.id_penyewaan}")
                        if st.button(
                            "Verifikasi & Terima Barang",
                            key=f"ret_{trx.id_penyewaan}",
                            type="primary",
                            disabled=not cek,
                            use_container_width=True,
                        ):
                            try:
                                trx.kembalikan()
                                m["denda"] = int(denda_nominal)
                                m["ajukan_kembali"] = False
                                m["waktu_selesai"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                                simpan_semua()
                                st.toast(f"{trx.id_penyewaan} terverifikasi. Stok alat otomatis bertambah!")
                                st.rerun()
                            except RentalError as e:
                                show_notice(str(e), "error")

    if selesai_list:
        with st.expander(f"Riwayat Penyewaan Selesai ({len(selesai_list)} Transaksi)"):
            for trx in reversed(selesai_list[-15:]):
                daftar_it = get_daftar_alat_transaksi(trx)
                rincian = ", ".join(f"{al.nama} x{jml}" for al, jml in daftar_it)
                denda_trx = trx_meta.get(trx.id_penyewaan, {}).get("denda", 0)
                info_denda = f" + Denda {rupiah(denda_trx)}" if denda_trx > 0 else ""
                st.markdown(
                    f"- **`{trx.id_penyewaan}`** | {trx.penyewa.nama} ({trx.lama_hari} hari) — "
                    f"**{rupiah(trx.total_bayar())}{info_denda}** — _{rincian}_"
                )


def report_page():
    st.markdown('<div class="eyebrow">PANEL ADMIN • JELAJAH ALAM</div>', unsafe_allow_html=True)
    st.markdown("## Laporan & rekapitulasi")
    st.caption("Ringkasan pendapatan, alat terlaris, dan riwayat seluruh transaksi penyewaan.")

    rentals = st.session_state.rentals
    report = st.session_state.report
    trx_meta = st.session_state.meta.get("trx_meta", {})
    total_denda = sum(m.get("denda", 0) for m in trx_meta.values())
    total_omzet = report.total_pendapatan() + total_denda

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Transaksi", f"{report.jumlah_penyewaan()} Transaksi")
    c2.metric("Transaksi Selesai", f"{sum(1 for t in rentals if t.dikembalikan)} Transaksi")
    c3.metric("Alat Terlaris", report.alat_terlaris() or "-")
    c4.metric("Total Omzet + Denda", rupiah(total_omzet))

    st.divider()

    if not rentals:
        show_notice("Belum ada riwayat transaksi untuk ditampilkan.", "info")
    else:
        rows = []
        for t in reversed(rentals):
            daftar_it = get_daftar_alat_transaksi(t)
            m = trx_meta.get(t.id_penyewaan, {})
            denda_t = m.get("denda", 0)
            rows.append(
                {
                    "ID Transaksi": t.id_penyewaan,
                    "Penyewa": t.penyewa.nama,
                    "Keanggotaan": "Member Pendaki" if isinstance(t.penyewa, PenyewaPendaki) else "Reguler",
                    "Tgl Ambil": m.get("tgl_mulai", "-"),
                    "Jatuh Tempo": m.get("tgl_kembali", "-"),
                    "Durasi": f"{t.lama_hari} Hari",
                    "Rincian Item": ", ".join(f"{al.nama} ({jml})" for al, jml in daftar_it),
                    "Biaya Sewa": rupiah(t.total_bayar()),
                    "Denda": rupiah(denda_t),
                    "Total Akhir": rupiah(t.total_bayar() + denda_t),
                    "Status": "Selesai" if t.dikembalikan else ("Ajukan Kembali" if m.get("ajukan_kembali") else "Disewa"),
                }
            )
        st.dataframe(rows, use_container_width=True, hide_index=True)

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

        col_dl1, col_dl2 = st.columns(2)
        with col_dl1:
            st.download_button(
                "Unduh Laporan Transaksi (.csv / Excel)",
                data=buf.getvalue(),
                file_name=f"laporan_rental_{datetime.now().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with col_dl2:
            st.download_button(
                "Unduh Rekap Teks (.txt)",
                data=report.cetak_rekap(),
                file_name=f"rekap_jelajah_alam_{datetime.now().strftime('%Y%m%d')}.txt",
                mime="text/plain",
                use_container_width=True,
            )

        with st.expander("Pratinjau Rekap Laporan Teks"):
            st.code(report.cetak_rekap(), language="text")


def main():
    initialize_state()
    apply_theme_css(st.session_state.theme)

    if "auth" not in st.session_state or not st.session_state.auth.get("logged_in"):
        if st.session_state.portal_mode == "admin":
            render_login_admin()
        else:
            render_login_penyewa()
        return

    user = st.session_state.auth
    is_admin = user["role"] == "Admin"

    if is_admin:
        menus = ["Ringkasan", "Katalog Alat", "Data Penyewa", "Transaksi Sewa", "Pengembalian", "Laporan"]
        nav_cls = "top-navbar admin-nav"
        brand_label = "▲ JELAJAH ALAM • ADMIN"
    else:
        menus = ["Katalog Alat", "Sewa Perlengkapan", "Sewa Saya"]
        nav_cls = "top-navbar"
        brand_label = "▲ JELAJAH ALAM RENTAL"

    if "page" not in st.session_state or st.session_state.page not in menus:
        st.session_state.page = menus[0]

    st.markdown(
        f"""
        <div class="{nav_cls}">
            <div class="brand">{brand_label}</div>
            <div class="sub">Halo, <b>{user['nama']}</b> • {user['role']}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    label_tema = "🌙 Gelap" if st.session_state.theme == "light" else "☀️ Terang"
    nav_items = menus + [label_tema, "Keluar"]
    cols = st.columns([1.08] * len(menus) + [0.85, 0.75])
    for i, item in enumerate(nav_items):
        with cols[i]:
            if i == 0:
                st.markdown('<span class="nav-marker"></span>', unsafe_allow_html=True)
            if item == label_tema:
                if st.button(item, key="nav_theme", type="secondary", use_container_width=True):
                    toggle_theme()
                    st.rerun()
            elif item == "Keluar":
                if st.button("Keluar", key="nav_logout", type="secondary", use_container_width=True):
                    role_sebelumnya = "admin" if is_admin else "penyewa"
                    st.session_state.auth = {"logged_in": False}
                    st.session_state.portal_mode = role_sebelumnya
                    st.rerun()
            else:
                is_active = st.session_state.page == item
                if st.button(
                    item,
                    key=f"nav_{item}",
                    type="primary" if is_active else "secondary",
                    use_container_width=True,
                ):
                    st.session_state.page = item
                    st.rerun()

    halaman_map = {
        "Ringkasan": dashboard,
        "Katalog Alat": catalog_page,
        "Data Penyewa": renters_page,
        "Transaksi Sewa": rental_page,
        "Sewa Perlengkapan": rental_page,
        "Pengembalian": returns_page,
        "Sewa Saya": returns_page,
        "Laporan": report_page,
    }
    halaman_map[st.session_state.page]()


if __name__ == "__main__":
    main()
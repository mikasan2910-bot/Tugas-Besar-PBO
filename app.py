"""Dashboard Streamlit untuk Rental Alat Camping Jelajah Alam."""
from datetime import datetime
import re
import sqlite3

import streamlit as st

from rental import (
    AlatCamping,
    AlatMasak,
    AlatShelter,
    DaftarPenyewa,
    Laporan,
    Penyewa,
    PenyewaPendaki,
    Penyewaan,
    RentalError,
    rupiah,
)
from rental.persistence import load_state, save_state


st.set_page_config(
    page_title="Jelajah Alam | Rental",
    page_icon="⛰️",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Space+Grotesk:wght@500;600;700&display=swap');
    :root {
        --forest: #173c32;
        --forest-deep: #0e2620;
        --leaf: #d7f783;
        --paper: #f7f8f3;
        --card: #ffffff;
        --ink: #111b16;
        --muted: #3f4e47;
        --line: #c9d2c7;
    }
    html, body, [class*="css"] { font-family: 'DM Sans', sans-serif; color: var(--ink); }
    .stApp, [data-testid="stHeader"] { background: var(--paper) !important; color: var(--ink); }

    /* Teks gelap kontras tinggi untuk seluruh konten utama */
    [data-testid="stMain"] h1,
    [data-testid="stMain"] h2,
    [data-testid="stMain"] h3,
    [data-testid="stMain"] p,
    [data-testid="stMain"] strong,
    [data-testid="stMain"] label,
    [data-testid="stMain"] [data-testid="stExpander"] summary,
    [data-testid="stMain"] [data-testid="stExpander"] summary * {
        color: var(--ink) !important;
    }

    /* Kotak Expander (misal: Daftarkan penyewa) -> latar putih terang & garis tegas */
    [data-testid="stMain"] [data-testid="stExpander"] {
        background: var(--card) !important;
        border: 1.5px solid var(--line) !important;
        border-radius: 7px !important;
    }
    [data-testid="stMain"] [data-testid="stExpander"] summary {
        background: #eef2ea !important;
        border-radius: 6px !important;
    }

    /* Kotak notifikasi (info, success, warning, error) -> latar terang + teks hitam + garis tepi kiri tebal (ramah buta warna) */
    [data-testid="stMain"] [data-testid="stAlert"],
    [data-testid="stMain"] [data-baseweb="notification"] {
        background: #edf2f7 !important;
        border: 1px solid #9fb3c8 !important;
        border-left: 6px solid #1d4ed8 !important;
        border-radius: 6px !important;
    }
    [data-testid="stMain"] [data-testid="stAlert"] *,
    [data-testid="stMain"] [data-baseweb="notification"] * {
        color: #0f172a !important;
        font-weight: 500 !important;
    }

    /* Sidebar tetap gelap pekat dengan teks putih terang */
    [data-testid="stSidebar"] { background: var(--forest-deep) !important; }
    [data-testid="stSidebar"] * { color: #f8faf7 !important; }
    [data-testid="stSidebar"] [data-testid="stRadio"] label { padding: .38rem .2rem; }
    .brand-mark { color: var(--leaf) !important; font: 700 1.2rem 'Space Grotesk', sans-serif; }

    /* Banner sambutan */
    .welcome { background: var(--forest); padding: 1.4rem 1.6rem; border-radius: 7px; margin: .4rem 0 1.4rem; }
    .welcome .eyebrow { color: var(--leaf) !important; }
    .welcome h2 { color: #ffffff !important; margin: .2rem 0 .35rem; }
    .welcome p { color: #e2ebe5 !important; margin: 0; }

    /* Tombol utama -> hijau tua pekat dengan teks putih terang */
    [data-testid="stMain"] div.stButton > button,
    [data-testid="stMain"] div.stFormSubmitButton > button {
        background: var(--forest) !important;
        border: 1.5px solid var(--forest-deep) !important;
        color: #ffffff !important;
        font-weight: 600 !important;
    }
    [data-testid="stMain"] div.stButton > button *,
    [data-testid="stMain"] div.stFormSubmitButton > button * {
        color: #ffffff !important;
    }
    [data-testid="stMain"] div.stButton > button:hover,
    [data-testid="stMain"] div.stFormSubmitButton > button:hover {
        background: var(--forest-deep) !important;
    }

    /* Tipografi & kartu metrik */
    h1, h2, h3 { font-family: 'Space Grotesk', sans-serif !important; letter-spacing: 0 !important; }
    h1 { font-size: 2rem !important; }
    h2 { font-size: 1.35rem !important; }
    h3 { font-size: 1.05rem !important; }
    [data-testid="stMetric"] { background: var(--card); border: 1.5px solid var(--line); padding: 1rem 1.1rem; border-radius: 6px; }
    [data-testid="stMetricLabel"], [data-testid="stMetricLabel"] * { color: var(--muted) !important; font-size: .85rem; font-weight: 600; }
    [data-testid="stMetricValue"], [data-testid="stMetricValue"] * { font-family: 'Space Grotesk', sans-serif; color: var(--forest-deep) !important; font-size: 1.25rem !important; }
    .eyebrow { color: var(--muted) !important; text-transform: uppercase; font-size: .75rem; font-weight: 700; letter-spacing: 1px; }
    .stock-low { color: #9a3412 !important; font-weight: 700; text-decoration: underline; }
    </style>
    """,
    unsafe_allow_html=True,
)


def initialize_state():
    if "catalog" not in st.session_state:
        restored = load_state()
        if restored is not None:
            (st.session_state.catalog, st.session_state.renters,
             st.session_state.registry, st.session_state.rentals,
             st.session_state.report) = restored
            demo_renters = {
                ("P01", "Raka Pratama"),
                ("P02", "Dinda Lestari"),
            }
            for renter_id in list(st.session_state.renters):
                renter = st.session_state.renters[renter_id]
                if (renter.id_penyewa, renter.nama) in demo_renters:
                    del st.session_state.renters[renter_id]

            registry = DaftarPenyewa()
            for renter in st.session_state.renters.values():
                registry.daftarkan(renter)
            st.session_state.registry = registry
        else:
            st.session_state.catalog = {
                "A01": AlatShelter("A01", "Tenda Dome 4 Orang", 40000, 3, kapasitas_orang=4),
                "A02": AlatShelter("A02", "Sleeping Bag", 10000, 10),
                "A03": AlatMasak("A03", "Kompor Portable", 8000, 4, biaya_gas=5000),
                "A04": AlatCamping("A04", "Headlamp", 5000, 12),
            }
            registry = DaftarPenyewa()
            st.session_state.registry = registry
            st.session_state.renters = {}
            st.session_state.rentals = []
            st.session_state.report = Laporan("Jelajah Alam Rental")
    st.session_state.setdefault("draft", [])
    st.session_state.setdefault("flash_success", None)
    st.session_state.setdefault("last_receipt", None)


def persist_state():
    try:
        save_state(
            st.session_state.catalog,
            st.session_state.renters,
            st.session_state.rentals,
        )
    except (OSError, sqlite3.Error) as error:
        st.error(f"Perubahan belum tersimpan ke database lokal: {error}")


def active_renters():
    """Penyewa aktif: belum pernah transaksi atau masih memiliki sewa terbuka."""
    open_renter_ids = {
        rental.penyewa.id_penyewa
        for rental in st.session_state.rentals
        if not rental.dikembalikan
    }
    return {
        renter_id: renter
        for renter_id, renter in st.session_state.renters.items()
        if not renter.riwayat or renter_id in open_renter_ids
    }


def show_flash_messages():
    if st.session_state.flash_success:
        st.success(st.session_state.flash_success)
        st.session_state.flash_success = None


def page_header(title, subtitle):
    st.markdown(
        f'<div class="eyebrow">Jelajah Alam Rental</div><h1>{title}</h1>'
        f'<p style="color:#718078;margin-top:-.6rem">{subtitle}</p>',
        unsafe_allow_html=True,
    )


def dashboard():
    page_header("Ringkasan operasional", "Pantau penyewaan, ketersediaan alat, dan aktivitas hari ini.")
    st.markdown(
        "<div class='welcome'><div class='eyebrow' style='color:#c9ef72'>RUANG OPERASIONAL</div>"
        "<h2>Siap untuk petualangan berikutnya?</h2>"
        "<p>Kelola inventaris dan transaksi rental dalam satu tempat.</p></div>",
        unsafe_allow_html=True,
    )
    rentals = st.session_state.rentals
    open_rentals = [r for r in rentals if not r.dikembalikan]
    report = st.session_state.report
    row1 = st.columns(2)
    row1[0].metric("Jenis alat", len(st.session_state.catalog))
    row1[1].metric("Penyewa", len(st.session_state.renters))
    row2 = st.columns(2)
    row2[0].metric("Belum kembali", len(open_rentals))
    row2[1].metric("Pendapatan tercatat", rupiah(report.total_pendapatan()))

    left, right = st.columns([1.25, 1])
    with left:
        st.subheader("Transaksi terbaru")
        if rentals:
            rows = [{
                "ID sewa": rental.id_penyewaan,
                "Penyewa": rental.penyewa.nama,
                "Durasi": f"{rental.lama_hari} hari",
                "Total": rupiah(rental.total_bayar()),
                "Status": "Dikembalikan" if rental.dikembalikan else "Disewa",
            } for rental in reversed(rentals[-6:])]
            st.dataframe(rows, width="stretch", hide_index=True)
        else:
            st.info("Belum ada transaksi. Mulai dari menu Transaksi Sewa.")
    with right:
        st.subheader("Stok perlu diperhatikan")
        low_stock = [item for item in st.session_state.catalog.values() if item.stok <= 2]
        if low_stock:
            for item in low_stock:
                st.markdown(
                    f"**{item.nama}**  \n<span class='stock-low'>Sisa {item.stok} unit</span>",
                    unsafe_allow_html=True,
                )
        else:
            st.success("Semua stok tersedia dalam jumlah aman.")


def catalog_page():
    page_header("Katalog alat", "Inventaris dan tarif sewa per hari.")
    show_flash_messages()
    catalog = st.session_state.catalog
    rows = [{
        "Kode": item.kode,
        "Nama alat": item.nama,
        "Kategori": item.jenis(),
        "Tarif / hari": rupiah(item.tarif_per_hari),
        "Stok tersedia": item.stok,
        "Detail": (f"Kapasitas {item.kapasitas_orang} orang" if isinstance(item, AlatShelter)
                   else f"Biaya gas {rupiah(item.biaya_gas)}" if isinstance(item, AlatMasak) else "-"),
    } for item in catalog.values()]
    st.dataframe(rows, width="stretch", hide_index=True)

    with st.expander("Tambah alat ke katalog"):
        with st.container():
            col1, col2 = st.columns(2)
            code = col1.text_input("Kode alat", placeholder="A05", key="cat_code")
            name = col2.text_input("Nama alat", key="cat_name")
            category = col1.selectbox("Kategori", ["Umum", "Shelter", "Masak"], key="cat_type")
            rate = col2.number_input("Tarif per hari (Rp)", min_value=1, step=1000, value=10000, key="cat_rate")
            stock = col1.number_input("Stok awal", min_value=0, step=1, value=1, key="cat_stock")
            extra = None
            if category == "Shelter":
                extra = col2.number_input("Kapasitas orang", min_value=1, step=1, value=2, key="cat_cap")
            elif category == "Masak":
                extra = col2.number_input("Biaya gas (Rp)", min_value=0, step=1000, value=5000, key="cat_gas")

            if st.button("Tambah alat", type="primary", key="btn_add_equipment"):
                normalized_code = code.strip().upper()
                clean_name = name.strip()
                if not normalized_code or not clean_name:
                    st.error("Kode dan nama alat wajib diisi.")
                elif normalized_code in catalog:
                    st.error(f"Kode {normalized_code} sudah digunakan.")
                else:
                    try:
                        if category == "Shelter":
                            item = AlatShelter(normalized_code, clean_name, rate, stock, kapasitas_orang=extra)
                        elif category == "Masak":
                            item = AlatMasak(normalized_code, clean_name, rate, stock, biaya_gas=extra)
                        else:
                            item = AlatCamping(normalized_code, clean_name, rate, stock)
                        catalog[normalized_code] = item
                        persist_state()
                        st.session_state.flash_success = f"{clean_name} berhasil ditambahkan."
                        st.rerun()
                    except RentalError as error:
                        st.error(str(error))


def renters_page():
    page_header("Data penyewa", "Daftar pelanggan dan status keanggotaan.")
    show_flash_messages()
    all_renters = st.session_state.renters
    renters = active_renters()
    rows = [{
        "ID": renter.id_penyewa,
        "Nama": renter.nama,
        "Status": renter.status(),
        "Diskon": f"{renter.persen_diskon():g}%",
        "Total transaksi": len(renter.riwayat),
        "Total belanja": rupiah(renter.total_sewa()),
    } for renter in renters.values()]
    st.dataframe(rows, width="stretch", hide_index=True)

    with st.expander("Daftarkan penyewa"):
        with st.container():
            col1, col2 = st.columns(2)
            renter_id = col1.text_input("ID penyewa", placeholder="P03", key="renter_id")
            renter_name = col2.text_input("Nama lengkap", key="renter_name")
            member = col1.toggle("Member Pendaki", key="renter_member")
            discount = col2.number_input(
                "Diskon member (%)", min_value=0, max_value=100, value=10,
                disabled=not member, key="renter_discount",
            )
            if st.button("Daftarkan penyewa", type="primary", key="btn_add_renter"):
                normalized_id = renter_id.strip().upper()
                clean_name = renter_name.strip()
                if not normalized_id or not clean_name:
                    st.error("ID dan nama penyewa wajib diisi.")
                elif not re.fullmatch(r"P(?:0[1-9]|[1-9][0-9]|100)", normalized_id):
                    st.error("ID penyewa harus menggunakan format P01 sampai P100.")
                elif normalized_id in all_renters:
                    st.error(f"ID {normalized_id} sudah terdaftar.")
                else:
                    try:
                        renter = (PenyewaPendaki(normalized_id, clean_name, discount)
                                  if member else Penyewa(normalized_id, clean_name))
                        st.session_state.registry.daftarkan(renter)
                        all_renters[normalized_id] = renter
                        persist_state()
                        st.session_state.flash_success = f"{clean_name} berhasil didaftarkan."
                        st.rerun()
                    except RentalError as error:
                        st.error(str(error))


def rental_page():
    page_header("Transaksi sewa", "Susun keranjang, cek total, lalu proses penyewaan.")
    show_flash_messages()

    if st.session_state.last_receipt:
        st.code(st.session_state.last_receipt)
        st.session_state.last_receipt = None

    renters = active_renters()
    catalog = st.session_state.catalog
    if not renters or not catalog:
        st.warning("Tambahkan penyewa dan alat terlebih dahulu.")
        return

    controls = st.columns([1.3, 1, 1])
    renter_id = controls[0].selectbox("Penyewa", list(renters), format_func=lambda key: f"{renters[key].nama} · {key}")
    days = controls[1].number_input("Lama sewa (hari)", min_value=1, max_value=Penyewaan.MAKS_HARI, value=1, step=1)
    rental_id = f"SWA-{datetime.now():%y%m%d}-{len(st.session_state.rentals) + 1:03d}"
    controls[2].text_input("ID transaksi", value=rental_id, disabled=True)

    st.subheader("Pilih alat")
    with st.container(border=True):
        available_codes = list(catalog)
        item_cols = st.columns([2, 1, 1])
        code = item_cols[0].selectbox("Alat", available_codes, format_func=lambda key: f"{catalog[key].nama} · {key}")
        item_cols[0].caption(f"Stok tersedia: {catalog[code].stok} unit")
        quantity = item_cols[1].number_input("Jumlah", min_value=1, step=1, value=1)
        item_cols[2].markdown(f"**{rupiah(catalog[code].tarif_sewa(days))}**\n\nper unit / transaksi")
        if st.button("Tambah ke keranjang", key="btn_add_draft"):
            existing = sum(qty for item_code, qty in st.session_state.draft if item_code == code)
            if not catalog[code].tersedia(existing + quantity):
                st.error(f"Stok {catalog[code].nama} tidak cukup. Tersedia {catalog[code].stok} unit.")
            else:
                st.session_state.draft.append((code, quantity))
                st.rerun()

    draft = st.session_state.draft
    if draft:
        renter = renters[renter_id]
        subtotal = sum(catalog[item_code].tarif_sewa(days) * qty for item_code, qty in draft)
        discount = subtotal * renter.persen_diskon() / 100
        cart_rows = [{
            "Alat": catalog[item_code].nama,
            "Jumlah": qty,
            "Tarif sewa / unit": rupiah(catalog[item_code].tarif_sewa(days)),
            "Total": rupiah(catalog[item_code].tarif_sewa(days) * qty),
        } for item_code, qty in draft]
        st.subheader("Keranjang sewa")
        st.dataframe(cart_rows, width="stretch", hide_index=True)
        totals = st.columns(3)
        totals[0].metric("Subtotal", rupiah(subtotal))
        totals[1].metric(f"Diskon ({renter.persen_diskon():g}%)", f"- {rupiah(discount)}")
        totals[2].metric("Total bayar", rupiah(subtotal - discount))

        action_col, clear_col, _ = st.columns([1.3, 1.5, 3.2])
        if action_col.button("Proses transaksi", type="primary", width="stretch"):
            try:
                rental = Penyewaan(rental_id, renter, days)
                for item_code, qty in draft:
                    rental.tambah_alat(catalog[item_code], qty)
                rental.proses()
                st.session_state.report.catat(rental)
                st.session_state.rentals.append(rental)
                st.session_state.draft = []
                persist_state()
                st.session_state.flash_success = "Transaksi berhasil diproses dan stok telah diperbarui."
                st.session_state.last_receipt = st.session_state.report.cetak_nota(rental)
                st.rerun()
            except RentalError as error:
                st.error(str(error))
        if clear_col.button("Kosongkan keranjang", width="stretch"):
            st.session_state.draft = []
            st.rerun()
    else:
        st.info("Keranjang masih kosong. Tambahkan alat untuk memulai transaksi.")


def returns_page():
    page_header("Pengembalian", "Catat alat kembali dan perbarui stok inventaris.")
    show_flash_messages()
    open_rentals = [rental for rental in st.session_state.rentals if not rental.dikembalikan]
    if not open_rentals:
        st.info("Tidak ada penyewaan yang menunggu pengembalian.")
        return
    for rental in open_rentals:
        with st.container(border=True):
            details = st.columns([1.2, 1.3, 2, 1])
            details[0].markdown(f"**{rental.id_penyewaan}**  \n{rental.lama_hari} hari")
            details[1].markdown(f"**{rental.penyewa.nama}**  \n{rupiah(rental.total_bayar())}")
            details[2].write(", ".join(f"{item['alat'].nama} × {item['jumlah']}" for item in rental.item))
            if details[3].button("Terima kembali", key=f"return_{rental.id_penyewaan}", type="primary"):
                try:
                    rental.kembalikan()
                    persist_state()
                    st.session_state.flash_success = f"{rental.id_penyewaan} selesai dikembalikan."
                    st.rerun()
                except RentalError as error:
                    st.error(str(error))


def report_page():
    page_header("Laporan", "Ringkasan pendapatan dan pergerakan alat.")
    report = st.session_state.report
    metrics = st.columns(3)
    metrics[0].metric("Jumlah penyewaan", report.jumlah_penyewaan())
    metrics[1].metric("Total pendapatan", rupiah(report.total_pendapatan()))
    metrics[2].metric("Alat terlaris", report.alat_terlaris() or "-")
    st.subheader("Unit alat yang disewa")
    summary = report.rekap_alat()
    if summary:
        st.bar_chart(summary, color="#527e50")
    else:
        st.info("Laporan akan terisi setelah transaksi pertama diproses.")
    with st.expander("Tampilkan rekap teks"):
        st.code(report.cetak_rekap())


def main():
    initialize_state()

    with st.sidebar:
        st.markdown(
            "<div class='brand-mark'>⛰ JELAJAH ALAM</div>"
            "<div style='color:#b6c8bc;font-size:.8rem;margin:.25rem 0 1.5rem'>Sistem rental perlengkapan</div>",
            unsafe_allow_html=True,
        )
        page = st.radio(
            "MENU UTAMA",
            ["Ringkasan", "Katalog Alat", "Data Penyewa", "Transaksi Sewa", "Pengembalian", "Laporan"],
            label_visibility="visible",
        )
        st.markdown(
            "<div style='position:fixed;bottom:1.5rem;color:#91a99b;font-size:.75rem'>JELAJAH ALAM RENTAL · LOKAL</div>",
            unsafe_allow_html=True,
        )

    {
        "Ringkasan": dashboard,
        "Katalog Alat": catalog_page,
        "Data Penyewa": renters_page,
        "Transaksi Sewa": rental_page,
        "Pengembalian": returns_page,
        "Laporan": report_page,
    }[page]()


if __name__ == "__main__":
    main()
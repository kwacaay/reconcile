import os
import pandas as pd
import streamlit as st
import core

st.set_page_config(page_title="ReconcileFlow", layout="wide")

# Halaman masuk: isi di bawahnya hanya tampil setelah login Google.
if not st.user.is_logged_in:
    _, mid, _ = st.columns([1, 2, 1])
    with mid:
        st.title("ReconcileFlow")
        st.write("Masuk untuk mulai merekonsiliasi payout dan invoice.")
        st.button("Masuk dengan Google", type="primary", on_click=st.login, width="stretch")
        st.caption("Setelah masuk, isi API key Gemini milikmu di sidebar.")
    st.stop()

st.sidebar.write(f"Masuk sebagai {st.user.get('email', 'pengguna Google')}")
st.sidebar.button("Keluar", on_click=st.logout)

if not os.path.exists(core.DB):
    core.reset_demo()

def q(sql, args=()):
    with core.connect() as c:
        return pd.read_sql_query(sql, c, params=args)

st.title("ReconcileFlow")
st.caption("Agen rekonsiliasi payout dan invoice untuk penjual UMKM. Perubahan penting menunggu persetujuanmu.")
if st.sidebar.button("Reset data demo"):
    core.reset_demo(); st.session_state.clear(); st.rerun()

api_key = st.sidebar.text_input("API key Gemini kamu", type="password",
    help="Buat di https://aistudio.google.com/apikey. Tidak disimpan ke database.").strip()
has_key = bool(api_key)
if not has_key:
    st.sidebar.info("Isi API key untuk menjalankan agen.")

pending = q("SELECT * FROM actions WHERE status='PENDING_APPROVAL'")
a, b, d = st.columns(3)
a.metric("Menunggu keputusan", len(pending))
b.metric("Order lunas", int((q("SELECT status FROM orders").status == "PAID").sum()))
d.metric("Keputusan tercatat", len(q("SELECT * FROM approval_audit_logs WHERE event IN ('APPROVED','REJECTED')")))

t1, t2, t3 = st.tabs(["1. Beri tugas", "2. Jejak agen", "3. Persetujuan"])
with t1:
    s = st.file_uploader("Settlement marketplace (CSV, kosong = data contoh)", type="csv")
    i = st.file_uploader("Invoice supplier (CSV, kosong = data contoh)", type="csv")
    goal = st.text_area("Instruksi untuk agen", max_chars=500,
        value="Rekonsiliasi payout dan invoice minggu ini, buat laporan, lalu ajukan pengiriman ringkasannya.")
    if st.button("Jalankan agen", type="primary", disabled=not has_key):
        try:
            run = core.start_run(s.getvalue().decode("utf-8-sig") if s else core.SETTLEMENT,
                                 i.getvalue().decode("utf-8-sig") if i else core.INVOICES)
            st.session_state.run = run
            with st.spinner("Agen bekerja..."):
                import agent
                st.session_state.answer = agent.run_agent(run, goal, api_key)
            st.rerun()
        except ValueError as e:
            st.error(f"Berkas ditolak: {e}")
        except Exception as e:
            st.error(f"Agen gagal ({type(e).__name__}). Cek API key atau kuota, lalu coba lagi.")
    if "answer" in st.session_state:
        st.success(st.session_state.answer)
        left = core.unchecked(st.session_state.run)
        if left:
            st.warning(f"{len(left)} baris belum diperiksa agen. Jalankan lagi dengan instruksi yang mencakupnya.")
with t2:
    run = st.session_state.get("run")
    if run:
        st.dataframe(q("SELECT tool,args,result FROM tool_trace WHERE run_id=?", (run,)), hide_index=True)
        with core.connect() as c:
            st.download_button("Unduh laporan", core.generate_reconciliation_report(c, run), "rekonsiliasi.csv")
    else:
        st.info("Belum ada tugas yang dijalankan.")
with t3:
    if pending.empty:
        st.info("Tidak ada yang menunggu persetujuan.")
    for x in pending.itertuples():
        with st.container(border=True):
            st.markdown(f"**{x.ref}**: {x.kind.replace('_',' ').lower()}")
            st.text(f"{x.detail}" + (f"\nNilai/selisih: Rp{x.diff:,}" if x.diff else ""))
            reason = st.text_input("Alasan", key=f"r{x.id}")
            yes, no = st.columns(2)
            ok, nok = yes.button("Setujui", key=f"y{x.id}", type="primary"), no.button("Tolak", key=f"n{x.id}")
            if ok or nok:
                try:
                    core.decide(int(x.id), ok, reason); st.rerun()
                except ValueError as e:
                    st.error(str(e))
    st.subheader("Status order"); st.dataframe(q("SELECT * FROM orders"), hide_index=True)
    st.subheader("Audit log"); st.dataframe(q("SELECT * FROM approval_audit_logs"), hide_index=True)

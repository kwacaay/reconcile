# ReconcileFlow
Agen AI rekonsiliasi payout marketplace dan invoice supplier untuk penjual UMKM.

## Key features
Instruksi bahasa alami, rencana dan tool calling oleh agen, deteksi anomali, persetujuan manusia, audit log.

## Tech stack
Python, Streamlit, SQLite, Gemini API (google-genai). Versi library ada di `requirements.txt`.

## System prerequisites
Python 3.10+ dan API key dari Google AI Studio.

## Environment variables
- `GEMINI_API_KEY` (wajib)
- `GEMINI_MODEL` (opsional, default `gemini-3.8-flash`)
- `WEBHOOK_URL` (opsional, kanal uji; jika kosong, pengiriman disimulasikan)

## Getting started
`pip install -r requirements.txt`, isi environment variable, lalu `streamlit run app.py`

## Usage example
Klik "Jalankan agen" dengan data contoh, lihat jejak tool, lalu setujui ORD-001 beserta alasannya.

## Demo credentials
Tidak perlu login. Semua data fiktif. Tombol "Reset data demo" ada di sidebar.

## License & acknowledgments
Lisensi: (pilih, misalnya MIT). Pustaka: Streamlit, pandas, google-genai. Bantuan AI: Claude (dideklarasikan).

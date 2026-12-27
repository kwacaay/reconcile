    wants_send = any(word in request_text for word in ("kirim", "pengiriman", "ajukan pengiriman"))
    if wants_send:
        with core.connect() as c:
            result = core.propose(
                c, run, "KIRIM_LAPORAN", f"run-{run}", 0,
                "Ringkasan laporan rekonsiliasi tersedia untuk ditinjau dan disetujui."
            )
        _log(run, "ajukan_pengiriman_laporan", {"ringkasan": "Ringkasan laporan rekonsiliasi"}, result)

    local_summary = _fallback_summary(run)
    # Gemini hanya dipanggil satu kali untuk membuat ringkasan. Jika lambat/gagal,
    # hasil pemeriksaan dan laporan tetap tersedia menggunakan ringkasan lokal.
    try:
        client = genai.Client(http_options=types.HttpOptions(timeout=30000))
        prompt = (
            f"Instruksi pengguna: {instruction[:500]}\n\n"
            f"Hasil pemeriksaan settlement: {json.dumps(settlement_results, ensure_ascii=False)}\n"
            f"Hasil pemeriksaan invoice: {json.dumps(invoice_results, ensure_ascii=False)}\n"
            f"Isi laporan CSV:\n{report[:6000]}\n\n"
            "Buat ringkasan singkat. Sebutkan bahwa pengiriman (jika diajukan) masih menunggu persetujuan."
        )
        response = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM,
                temperature=0.2,
                max_output_tokens=400,
            ),
        )
        if response.text and response.text.strip():
            return response.text.strip()
    except Exception as exc:
        _log(run, "ringkasan_gemini", {}, f"Fallback: {type(exc).__name__}")

    return local_summary + "\n\n(Ringkasan otomatis digunakan karena Gemini tidak merespons tepat waktu.)"


# Nina Kos - Sistem Informasi Manajemen Kos (versi lengkap)

Teknologi: Python Flask, Jinja2, Tailwind CSS (CDN), Neon PostgreSQL atau SQLite, Pillow, Vercel.

## Jalankan di laptop (paling mudah, tanpa akun apa pun)
1. `pip install -r requirements.txt`
2. `python app.py`
3. Buka http://127.0.0.1:5000

Database SQLite (ninakos.db) dan data contoh dibuat otomatis. Perlu internet untuk memuat Tailwind dan font.

## Akun uji coba (data contoh disamarkan)
- Pemilik: `pemilik` / `kos12345`
- Penghuni: `penghuni-kamar1` / `kos12345`

## Fitur
Pemilik: dasbor, kamar, penghuni (akun penghuni otomatis + kirim WhatsApp), pembayaran, pengeluaran, keluhan, laporan bulanan (Unduh PDF), upload KTP/bukti.
Penghuni: tagihan, riwayat pembayaran, kirim keluhan (hanya data milik sendiri).

## Online (opsional): Vercel + Neon
1. Buat proyek Neon, salin connection string (pooled).
2. Dari laptop: set DATABASE_URL dan SECRET_KEY, lalu `python app.py seed` sekali.
3. Push ke GitHub, import ke Vercel, isi DATABASE_URL dan SECRET_KEY di Environment Variables, Deploy.
Jalur PostgreSQL belum diuji; cek kuota gratis Neon dan Vercel sebelum deploy. Ganti password akun uji coba sebelum dipakai sungguhan.

Pengaturan opsional halaman penghuni (environment variable): OWNER_WA (nomor WhatsApp pemilik) dan INFO_BAYAR (teks cara pembayaran).

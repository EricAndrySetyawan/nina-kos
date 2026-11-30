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
- Halaman masuk: `/login/admin` untuk pemilik dan `/login/penghuni` untuk penghuni. `/login` menampilkan pilihan jenis akun.

## Fitur
Pemilik: dasbor, tambah/edit/hapus kamar, kelola penghuni (edit, perpanjang sewa, pindah kamar, checkout, reset password), verifikasi bukti transfer, koreksi pembayaran/pengeluaran, pengingat jatuh tempo via WhatsApp, keluhan, laporan bulanan PDF/Excel, upload KTP/bukti.
Penghuni: tagihan, riwayat pembayaran, unggah bukti transfer untuk diverifikasi pemilik, kirim keluhan (hanya data milik sendiri).

Pengajuan pembayaran penghuni tidak langsung melunasi tagihan; pemilik harus memeriksa bukti dan menyetujuinya pada menu Pembayaran. Pengingat jatuh tempo dikirim manual lewat tautan WhatsApp dari menu Pengingat, tanpa layanan email.

Saat aplikasi dijalankan pada database lama, tabel pengajuan pembayaran baru dibuat otomatis; data kos yang sudah ada tetap dipertahankan.

## Online (opsional): Vercel + Neon
1. Buat proyek Neon, salin connection string (pooled).
2. Dari laptop: set DATABASE_URL dan SECRET_KEY, lalu `python app.py seed` sekali.
3. Push ke GitHub, import ke Vercel, isi DATABASE_URL dan SECRET_KEY di Environment Variables, Deploy.
Jalur PostgreSQL belum diuji; cek kuota gratis Neon dan Vercel sebelum deploy. Ganti password akun uji coba sebelum dipakai sungguhan.

Pengaturan opsional halaman penghuni (environment variable): OWNER_WA (nomor WhatsApp pemilik) dan INFO_BAYAR (teks cara pembayaran).

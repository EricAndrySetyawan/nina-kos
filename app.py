"""Nina Kos - prototipe SIM kos (Flask + Neon PostgreSQL / SQLite lokal). Jalankan: pip install -r requirements.txt && python app.py"""
import sqlite3, secrets, calendar, os, time, io, sys
from datetime import date
from functools import wraps
from urllib.parse import quote
from PIL import Image, ImageOps
from flask import Response, Flask, g, request, session, redirect, render_template, flash, abort
from jinja2 import DictLoader
from werkzeug.security import generate_password_hash as H, check_password_hash as C

app = Flask(__name__); app.secret_key = os.environ.get("SECRET_KEY", "ganti-ini")
URL = os.environ.get("DATABASE_URL"); PG = bool(URL)      # ada DATABASE_URL -> Neon (PostgreSQL); kosong -> SQLite lokal
if PG:
    import psycopg
    from psycopg.rows import dict_row
    if app.secret_key == "ganti-ini": raise RuntimeError("Isi SECRET_KEY di environment variable.")
    app.config["SESSION_COOKIE_SECURE"] = True
DB = os.environ.get("DB_PATH", "ninakos.db")
rp = lambda n: "Rp " + f"{int(n or 0):,}".replace(",", ".")
app.jinja_env.filters["rp"] = rp
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024   # maks. 4 MB per permintaan
_w = "".join(ch for ch in os.environ.get("OWNER_WA", "") if ch.isdigit())
OWNER_WA = ("62" + _w[1:] if _w.startswith("0") else _w)   # nomor WhatsApp pemilik (opsional)
INFO_BAYAR = os.environ.get("INFO_BAYAR", "Pembayaran dapat dilakukan tunai atau transfer. Tanyakan rincian rekening kepada pemilik kos.")
GAGAL = {}   # percobaan login gagal per IP (di serverless hanya berlaku per instance)
def simpan_file(f):
    """Kecilkan gambar (maks. 1200 px, JPEG kualitas 75) lalu simpan di tabel berkas (database).
    PDF disimpan apa adanya (maks. 1 MB). Mengembalikan id berkas (teks) atau None."""
    if not f or not f.filename: return None
    isi = f.read(); ext = f.filename.rsplit(".", 1)[-1].lower()
    if ext == "pdf" and len(isi) <= 1024 * 1024: tipe = "application/pdf"
    elif ext in ("jpg", "jpeg", "png"):
        try:
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(isi))).convert("RGB"); im.thumbnail((1200, 1200))
            out = io.BytesIO(); im.save(out, "JPEG", quality=75, optimize=True); isi, tipe = out.getvalue(), "image/jpeg"
        except Exception: return None
    else: return None
    return str(run("INSERT INTO berkas(data,tipe) VALUES(?,?)", (isi, tipe)))
SCHEMA = """
CREATE TABLE IF NOT EXISTS penghuni(id_penghuni INTEGER PRIMARY KEY, nama TEXT, no_hp TEXT, asal_kampus TEXT, foto_ktp TEXT);
CREATE TABLE IF NOT EXISTS kamar(id_kamar INTEGER PRIMARY KEY, nomor_kamar TEXT, tarif_bulanan INT, fasilitas TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS pengguna(id_pengguna INTEGER PRIMARY KEY, id_penghuni INT UNIQUE REFERENCES penghuni, nama TEXT, username TEXT UNIQUE, password_hash TEXT, peran TEXT, wajib_ganti_password INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS sewa(id_sewa INTEGER PRIMARY KEY, id_penghuni INT REFERENCES penghuni, id_kamar INT REFERENCES kamar, tanggal_masuk TEXT, tanggal_keluar TEXT, tarif_sewa INT, status TEXT);
CREATE TABLE IF NOT EXISTS tagihan(id_tagihan INTEGER PRIMARY KEY, id_sewa INT REFERENCES sewa, periode TEXT, jatuh_tempo TEXT, jumlah INT, status TEXT, UNIQUE(id_sewa, periode));
CREATE TABLE IF NOT EXISTS pembayaran(id_pembayaran INTEGER PRIMARY KEY, id_tagihan INT REFERENCES tagihan, id_pengguna INT REFERENCES pengguna, tanggal_bayar TEXT, jumlah_bayar INT, metode TEXT, bukti_bayar TEXT);
CREATE TABLE IF NOT EXISTS kategori_pengeluaran(id_kategori INTEGER PRIMARY KEY, nama_kategori TEXT);
CREATE TABLE IF NOT EXISTS pengeluaran(id_pengeluaran INTEGER PRIMARY KEY, id_kategori INT REFERENCES kategori_pengeluaran, id_pengguna INT REFERENCES pengguna, tanggal TEXT, jumlah INT, keterangan TEXT);
CREATE TABLE IF NOT EXISTS berkas(id_berkas INTEGER PRIMARY KEY, data BLOB, tipe TEXT);
CREATE TABLE IF NOT EXISTS keluhan(id_keluhan INTEGER PRIMARY KEY, id_kamar INT REFERENCES kamar, id_penghuni INT REFERENCES penghuni, tanggal_lapor TEXT, deskripsi TEXT, status TEXT, tanggal_selesai TEXT);
"""

PK = {"penghuni": "id_penghuni", "kamar": "id_kamar", "pengguna": "id_pengguna", "sewa": "id_sewa", "tagihan": "id_tagihan", "pembayaran": "id_pembayaran",
      "kategori_pengeluaran": "id_kategori", "pengeluaran": "id_pengeluaran", "keluhan": "id_keluhan", "berkas": "id_berkas"}
def sql_pg(sql):
    """Ubah SQL gaya SQLite menjadi PostgreSQL: placeholder ? -> %s dan INSERT OR IGNORE -> ON CONFLICT DO NOTHING."""
    sql = sql.replace("?", "%s")
    if "INSERT OR IGNORE" in sql: sql = sql.replace("INSERT OR IGNORE", "INSERT") + " ON CONFLICT DO NOTHING"
    return sql
def db():
    if "db" not in g:
        if PG: g.db = psycopg.connect(URL, row_factory=dict_row)
        else: g.db = sqlite3.connect(DB); g.db.row_factory = sqlite3.Row; g.db.execute("PRAGMA foreign_keys=ON")
    return g.db
def q(sql, a=()):
    if PG:
        with db().cursor() as c: c.execute(sql_pg(sql), a); return c.fetchall()
    return db().execute(sql, a).fetchall()
def q1(sql, a=()): r = q(sql, a); return r[0] if r else None
def run(sql, a=()):
    """Jalankan perintah tulis; untuk INSERT mengembalikan id baru (RETURNING di PostgreSQL, lastrowid di SQLite)."""
    if PG:
        sql = sql_pg(sql); tbl = sql.split("INTO")[1].split("(")[0].strip() if sql.lstrip().startswith("INSERT") else None
        if tbl and "ON CONFLICT" not in sql: sql += f" RETURNING {PK[tbl]}"
        with db().cursor() as c:
            c.execute(sql, a); r = c.fetchone() if (tbl and "RETURNING" in sql) else None
        db().commit(); return r[PK[tbl]] if r else None
    c = db().execute(sql, a); db().commit(); return c.lastrowid
def buat_skema():
    if PG:
        for st in SCHEMA.replace("INTEGER PRIMARY KEY", "SERIAL PRIMARY KEY").replace("BLOB", "BYTEA").split(";"):
            if st.strip(): run(st)
    else: db().executescript(SCHEMA)
@app.teardown_appcontext
def close(_):
    d = g.pop("db", None)
    if d: d.close()

# ---------- Aturan bisnis ----------
def jatuh_tempo(masuk, periode):
    """Jatuh tempo = tanggal yang sama dengan tanggal masuk (maks. 28 agar aman di semua bulan)."""
    return f"{periode}-{min(int(masuk[8:10]), 28):02d}"
def buat_tagihan(periode):
    """Buat tagihan bulan ini untuk semua sewa aktif (tanpa duplikat) lalu tandai yang menunggak."""
    for s in q("SELECT * FROM sewa WHERE status='aktif' AND substr(tanggal_masuk,1,7)<=?", (periode,)):
        run("INSERT OR IGNORE INTO tagihan(id_sewa,periode,jatuh_tempo,jumlah,status) VALUES(?,?,?,?, 'belum_bayar')",
            (s["id_sewa"], periode, jatuh_tempo(s["tanggal_masuk"], periode), s["tarif_sewa"]))
    run("UPDATE tagihan SET status='menunggak' WHERE status='belum_bayar' AND jatuh_tempo<?", (date.today().isoformat(),))
def bayar(id_tagihan, uid, tgl, metode, bukti=None):
    t = q1("SELECT * FROM tagihan WHERE id_tagihan=?", (id_tagihan,))
    run("INSERT INTO pembayaran(id_tagihan,id_pengguna,tanggal_bayar,jumlah_bayar,metode,bukti_bayar) VALUES(?,?,?,?,?,?)", (id_tagihan, uid, tgl, t["jumlah"], metode, bukti))
    run("UPDATE tagihan SET status='lunas' WHERE id_tagihan=?", (id_tagihan,))
def bulan_lalu(n):
    t = date.today(); m = t.year * 12 + t.month - 1 - n
    return f"{m // 12}-{m % 12 + 1:02d}"
def total(tabel, kol, tgl, per): return q1(f"SELECT COALESCE(SUM({kol}),0) s FROM {tabel} WHERE substr({tgl},1,7)=?", (per,))["s"]

# ---------- Login & hak akses ----------
def wajib(peran):
    def dec(f):
        @wraps(f)
        def w(*a, **k):
            if "uid" not in session: return redirect("/login")
            if session["peran"] != peran: return redirect("/saya") if request.path == "/" else abort(403)
            return f(*a, **k)
        return w
    return dec
@app.before_request
def csrf():
    """Tolak form POST tanpa token CSRF yang cocok dengan sesi."""
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]: abort(400)
@app.before_request
def paksa_ganti():
    if session.get("ganti") and request.endpoint not in ("ganti_password", "logout", "static"): return redirect("/ganti-password")
def halaman_galat(kode, judul, pesan):
    """Halaman galat yang ramah, dengan tombol kembali ke halaman yang sesuai peran."""
    home = "/" if session.get("peran") == "pemilik" else "/saya" if session.get("peran") else "/login"
    return render_template("galat.html", kode=kode, judul=judul, pesan=pesan, home=home), kode
@app.errorhandler(403)
def dilarang(_): return halaman_galat(403, "Halaman tidak dapat diakses", "Halaman ini hanya untuk pemilik kos. Akun Anda tidak memiliki izin untuk membukanya.")
@app.errorhandler(400)
def sesi_habis(_): return halaman_galat(400, "Sesi berakhir", "Form sudah kedaluwarsa. Muat ulang halaman, lalu coba lagi.")
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ip = request.remote_addr; n = [t for t in GAGAL.get(ip, []) if time.time() - t < 300]
        if len(n) >= 5: flash("Terlalu banyak percobaan. Coba lagi 5 menit lagi."); return render_template("login.html")
        u = q1("SELECT * FROM pengguna WHERE username=?", (request.form["username"],))
        if u and C(u["password_hash"], request.form["password"]):
            session.update(uid=u["id_pengguna"], peran=u["peran"], nama=u["nama"], ganti=bool(u["wajib_ganti_password"]))
            return redirect("/" if u["peran"] == "pemilik" else "/saya")
        GAGAL[ip] = n + [time.time()]; flash("Username atau password salah.")
    return render_template("login.html")
@app.route("/logout")
def logout(): session.clear(); return redirect("/login")
@app.route("/ganti-password", methods=["GET", "POST"])
def ganti_password():
    if "uid" not in session: return redirect("/login")
    if request.method == "POST" and len(request.form["baru"]) >= 6:
        run("UPDATE pengguna SET password_hash=?, wajib_ganti_password=0 WHERE id_pengguna=?", (H(request.form["baru"]), session["uid"]))
        session["ganti"] = False; flash("Password diganti."); return redirect("/" if session["peran"] == "pemilik" else "/saya")
    return render_template("ganti.html")

# ---------- Pemilik ----------
@app.route("/")
@wajib("pemilik")
def beranda():
    per = bulan_lalu(0); buat_tagihan(per)
    masuk, keluar = total("pembayaran", "jumlah_bayar", "tanggal_bayar", per), total("pengeluaran", "jumlah", "tanggal", per)
    grafik = [(bulan_lalu(i), total("pembayaran", "jumlah_bayar", "tanggal_bayar", bulan_lalu(i))) for i in range(5, -1, -1)]
    tagih = q("""SELECT t.*, p.nama, p.no_hp, k.nomor_kamar FROM tagihan t JOIN sewa s USING(id_sewa) JOIN penghuni p USING(id_penghuni)
                 JOIN kamar k USING(id_kamar) WHERE t.status!='lunas' AND t.periode=? ORDER BY t.jatuh_tempo""", (per,))
    wa = {t["id_tagihan"]: "https://wa.me/62" + t["no_hp"].lstrip("0") + "?text=" + quote(f"Halo {t['nama']}, mengingatkan sewa kamar {t['nomor_kamar']} {rp(t['jumlah'])} jatuh tempo {t['jatuh_tempo']}. Terima kasih - Nina Kos") for t in tagih}
    return render_template("beranda.html", masuk=masuk, keluar=keluar, grafik=grafik, tagih=tagih, wa=wa, maks=max([v for _, v in grafik] + [1]),
                           kosong=q("SELECT * FROM kamar WHERE status='kosong'"), terisi=q1("SELECT COUNT(*) c FROM kamar WHERE status='terisi'")["c"],
        total_kamar=q1("SELECT COUNT(*) c FROM kamar")["c"], renov=q1("SELECT COUNT(*) c FROM kamar WHERE status='renovasi'")["c"],
        recent=q("""SELECT pb.tanggal_bayar, pb.jumlah_bayar, p.nama, k.nomor_kamar FROM pembayaran pb JOIN tagihan t USING(id_tagihan) JOIN sewa s USING(id_sewa)
                    JOIN penghuni p USING(id_penghuni) JOIN kamar k USING(id_kamar) ORDER BY pb.id_pembayaran DESC LIMIT 5"""))
@app.route("/kamar")
@wajib("pemilik")
def kamar():
    return render_template("kamar.html", rows=q("""SELECT k.*, (SELECT p.nama FROM sewa s JOIN penghuni p USING(id_penghuni)
                           WHERE s.id_kamar=k.id_kamar AND s.status='aktif') AS penghuni FROM kamar k"""))
@app.route("/penghuni")
@wajib("pemilik")
def penghuni():
    cari = request.args.get("q", "")
    return render_template("penghuni.html", cari=cari, rows=q("""SELECT p.*, k.nomor_kamar, s.tanggal_masuk FROM sewa s JOIN penghuni p USING(id_penghuni)
        JOIN kamar k USING(id_kamar) WHERE s.status='aktif' AND LOWER(p.nama) LIKE LOWER(?) ORDER BY k.id_kamar""", (f"%{cari}%",)))
@app.route("/penghuni/tambah", methods=["GET", "POST"])
@wajib("pemilik")
def tambah():
    kosong = q("SELECT * FROM kamar WHERE status='kosong'")
    if request.method == "POST":
        f = request.form
        if not f["nama"].strip() or int(f["tarif"]) <= 0: flash("Nama dan tarif wajib diisi."); return redirect("/penghuni/tambah")
        pid = run("INSERT INTO penghuni(nama,no_hp,asal_kampus,foto_ktp) VALUES(?,?,?,?)", (f["nama"], f["no_hp"], f["kampus"], simpan_file(request.files.get("ktp"))))
        run("INSERT INTO sewa(id_penghuni,id_kamar,tanggal_masuk,tarif_sewa,status) VALUES(?,?,?,?, 'aktif')", (pid, f["kamar"], f["masuk"], f["tarif"]))
        run("UPDATE kamar SET status='terisi' WHERE id_kamar=?", (f["kamar"],))
        no = q1("SELECT nomor_kamar FROM kamar WHERE id_kamar=?", (f["kamar"],))["nomor_kamar"]
        user, pw = f"penghuni-kamar{no}", secrets.token_urlsafe(6)   # akun otomatis + password sementara
        if q1("SELECT 1 FROM pengguna WHERE username=?", (user,)): user += f"-{pid}"
        run("INSERT INTO pengguna(id_penghuni,nama,username,password_hash,peran,wajib_ganti_password) VALUES(?,?,?,?, 'penghuni',1)", (pid, f["nama"], user, H(pw)))
        buat_tagihan(bulan_lalu(0))
        pesan = f"Halo {f['nama']}, akun Nina Kos Anda: username {user}, password sementara {pw}. Login di {request.host_url}"
        return render_template("akun.html", user=user, pw=pw, wa="https://wa.me/62" + f["no_hp"].lstrip("0") + "?text=" + quote(pesan))
    return render_template("tambah.html", kosong=kosong, hariini=date.today().isoformat())
@app.route("/bayar", methods=["GET", "POST"])
@wajib("pemilik")
def bayar_page():
    if request.method == "POST":
        bayar(request.form["tagihan"], session["uid"], request.form["tanggal"], request.form["metode"], simpan_file(request.files.get("bukti"))); flash("Pembayaran tersimpan."); return redirect("/bayar")
    return render_template("bayar.html", hariini=date.today().isoformat(), rows=q("""SELECT t.*, p.nama, k.nomor_kamar FROM tagihan t JOIN sewa s USING(id_sewa)
        JOIN penghuni p USING(id_penghuni) JOIN kamar k USING(id_kamar) WHERE t.status!='lunas' ORDER BY t.jatuh_tempo"""))
@app.route("/pengeluaran", methods=["GET", "POST"])
@wajib("pemilik")
def pengeluaran():
    if request.method == "POST":
        if int(request.form["jumlah"]) <= 0: flash("Jumlah harus lebih dari 0.")
        else: run("INSERT INTO pengeluaran(id_kategori,id_pengguna,tanggal,jumlah,keterangan) VALUES(?,?,?,?,?)",
                  (request.form["kategori"], session["uid"], request.form["tanggal"], request.form["jumlah"], request.form["ket"])); flash("Pengeluaran tersimpan.")
        return redirect("/pengeluaran")
    per = bulan_lalu(0)
    return render_template("pengeluaran.html", hariini=date.today().isoformat(), kat=q("SELECT * FROM kategori_pengeluaran"), per=per,
        total=total("pengeluaran", "jumlah", "tanggal", per), rows=q("""SELECT e.*, c.nama_kategori FROM pengeluaran e JOIN kategori_pengeluaran c USING(id_kategori)
        WHERE substr(tanggal,1,7)=? ORDER BY tanggal DESC""", (per,)))

@app.route("/file/<id_berkas>")
@wajib("pemilik")
def file(id_berkas):
    """Berkas KTP/bukti diambil dari database dan hanya bisa dibuka pemilik."""
    b = q1("SELECT data,tipe FROM berkas WHERE id_berkas=?", (id_berkas,))
    if not b: abort(404)
    return Response(bytes(b["data"]), mimetype=b["tipe"])
@app.route("/keluhan", methods=["GET", "POST"])
@wajib("pemilik")
def keluhan():
    if request.method == "POST" and request.form["status"] in ("baru", "diproses", "selesai"):
        st = request.form["status"]
        run("UPDATE keluhan SET status=?, tanggal_selesai=? WHERE id_keluhan=?", (st, date.today().isoformat() if st == "selesai" else None, request.form["id"]))
        flash("Status diperbarui."); return redirect("/keluhan")
    return render_template("keluhan.html", rows=q("""SELECT l.*, k.nomor_kamar, p.nama FROM keluhan l JOIN kamar k USING(id_kamar)
        LEFT JOIN penghuni p USING(id_penghuni) ORDER BY id_keluhan DESC"""))
@app.route("/laporan")
@wajib("pemilik")
def laporan():
    per = request.args.get("bulan", bulan_lalu(0)); masuk, keluar = total("pembayaran", "jumlah_bayar", "tanggal_bayar", per), total("pengeluaran", "jumlah", "tanggal", per)
    kat = q("SELECT c.nama_kategori n, SUM(e.jumlah) s FROM pengeluaran e JOIN kategori_pengeluaran c USING(id_kategori) WHERE substr(e.tanggal,1,7)=? GROUP BY 1 ORDER BY 2 DESC", (per,))
    hunian = round(q1("SELECT COUNT(*) c FROM kamar WHERE status='terisi'")["c"] * 100 / q1("SELECT COUNT(*) c FROM kamar")["c"])
    tunggak = q("""SELECT t.*, p.nama, k.nomor_kamar FROM tagihan t JOIN sewa s USING(id_sewa) JOIN penghuni p USING(id_penghuni) JOIN kamar k USING(id_kamar)
                   WHERE t.periode=? AND t.status!='lunas'""", (per,))
    return render_template("laporan.html", per=per, masuk=masuk, keluar=keluar, kat=kat, hunian=hunian, tunggak=tunggak, bulan=[bulan_lalu(i) for i in range(12)], maks=max([r["s"] for r in kat] + [1]))

# ---------- Portal penghuni (hanya data milik sendiri) ----------
@app.route("/saya", methods=["GET", "POST"])
@wajib("penghuni")
def saya():
    pid = q1("SELECT id_penghuni FROM pengguna WHERE id_pengguna=?", (session["uid"],))["id_penghuni"]
    s = q1("SELECT * FROM sewa WHERE id_penghuni=? AND status='aktif'", (pid,))
    if request.method == "POST" and s and request.form["isi"].strip():   # id penghuni & kamar diambil dari sewa, bukan dari form
        run("INSERT INTO keluhan(id_kamar,id_penghuni,tanggal_lapor,deskripsi,status) VALUES(?,?,?,?, 'baru')", (s["id_kamar"], pid, date.today().isoformat(), request.form["isi"]))
        flash("Keluhan terkirim."); return redirect("/saya")
    tag = q("SELECT * FROM tagihan WHERE id_sewa IN (SELECT id_sewa FROM sewa WHERE id_penghuni=?) ORDER BY periode DESC LIMIT 6", (pid,))
    sisa = (date.fromisoformat(tag[0]["jatuh_tempo"]) - date.today()).days if tag and tag[0]["status"] != "lunas" else None
    info = q1("SELECT k.nomor_kamar, k.fasilitas, s.tanggal_masuk, s.tarif_sewa FROM sewa s JOIN kamar k USING(id_kamar) WHERE s.id_penghuni=? AND s.status='aktif'", (pid,))
    return render_template("saya.html", info=info, sisa=sisa, owner_wa=OWNER_WA, info_bayar=INFO_BAYAR, tag=tag, keluhan=q("SELECT * FROM keluhan WHERE id_penghuni=? ORDER BY id_keluhan DESC", (pid,)),
                           kamar=q1("SELECT nomor_kamar FROM kamar WHERE id_kamar=?", (s["id_kamar"],))["nomor_kamar"] if s else "-")

# ---------- Tampilan (Jinja) ----------
BADGE = "{% macro b(s) %}<span class='inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold {{ {'lunas':'bg-emerald-100 text-emerald-700','terisi':'bg-emerald-100 text-emerald-700','selesai':'bg-emerald-100 text-emerald-700','belum_bayar':'bg-amber-100 text-amber-700','diproses':'bg-amber-100 text-amber-700','menunggak':'bg-red-100 text-red-700','baru':'bg-red-100 text-red-700','kosong':'bg-slate-100 text-slate-600','renovasi':'bg-orange-100 text-orange-700'}.get(s,'bg-slate-100 text-slate-600') }}'>{{ s|replace('_',' ')|capitalize }}</span>{% endmacro %}{% macro h(t,sub='') %}<div class='mb-5'><h1 class='!mb-0 text-2xl sm:text-3xl'>{{ t }}</h1>{% if sub %}<p class='text-slate-500 mt-1'>{{ sub }}</p>{% endif %}</div>{% endmacro %}"
BTN = "block w-full text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3.5 shadow-sm transition"
INP = "w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600"
CARD = "bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4"
HEAD = r"""<!doctype html><html lang=id><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Nina Kos</title>
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel=stylesheet><script src=https://cdn.tailwindcss.com></script>
<script>tailwind.config={theme:{extend:{fontFamily:{sans:['"Plus Jakarta Sans"','Inter','system-ui','sans-serif']},colors:{emerald:{50:'#F1F6F1',100:'#E8F1E8',200:'#CFE0CF',300:'#A8BFA8',400:'#7FA088',500:'#3F7A5B',600:'#2F5A46',700:'#244B3A',800:'#1C3B2E',900:'#142B21'},slate:{50:'#F7F8F5',100:'#EFF1ED',200:'#E3E7E0',300:'#CDD3CB',400:'#9AA39D',500:'#68736D',600:'#56615B',700:'#3F4A44',800:'#27322D',900:'#18231F'}}}}}</script>
<style>body{font-family:'Plus Jakarta Sans',system-ui,sans-serif;background:#F7F8F5;color:#27322D}h1,h2{color:#18231F}h1{font-size:1.5rem;font-weight:800;letter-spacing:-.02em;margin:.25rem 0 1rem}</style>"""
TAIL = r"""<script>const mb=document.getElementById('mb'),sb=document.getElementById('sb'),ov=document.getElementById('ov');if(mb){const t=()=>{sb.classList.toggle('-translate-x-full');ov.classList.toggle('hidden')};mb.onclick=t;ov.onclick=t}document.querySelectorAll('form[method=post]').forEach(f=>{let i=document.createElement('input');i.type='hidden';i.name='csrf';i.value='{{ session.csrf }}';f.appendChild(i)})</script></html>"""
T = {
"ganti.html": BADGE + """{% extends 'base.html' %}{% block c %}{{ h('Ganti password', 'Gunakan minimal 6 karakter.') }}<form method=post class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4"><input name=baru type=password minlength=6 placeholder="Password baru" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required><button class="block w-full text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3.5 shadow-sm transition">Simpan</button></form>{% endblock %}""",
"kamar.html": BADGE + """{% extends 'base.html' %}{% block w %}max-w-5xl{% endblock %}{% block c %}{{ h('Kamar', 'Status 12 kamar Nina Kos') }}<div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-4">{% for k in rows %}<div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-4 border-t-4 {{ {'terisi':'border-t-emerald-500','kosong':'border-t-slate-300','renovasi':'border-t-orange-400'}[k.status] }}"><div class="text-sm text-slate-500">Kamar</div><div class="text-3xl font-bold">{{ k.nomor_kamar }}</div><div class="mt-2">{{ b(k.status) }}</div><div class="text-sm text-slate-600 mt-2 truncate">{{ k.penghuni or 'Belum ada penghuni' }}</div><div class="text-xs text-slate-400">{{ k.tarif_bulanan|rp }}/bulan</div></div>{% endfor %}</div>{% endblock %}""",
"penghuni.html": BADGE + """{% extends 'base.html' %}{% block w %}max-w-4xl{% endblock %}{% block c %}<div class="flex items-start justify-between gap-3"><div>{{ h('Penghuni', 'Daftar penghuni aktif') }}</div><a href=/penghuni/tambah class="shrink-0 bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl px-4 py-3">+ Tambah</a></div><form class="flex gap-2 mb-4"><input name=q value="{{ cari }}" placeholder="Cari nama penghuni..." class="flex-1 border border-slate-300 rounded-xl px-4 py-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600"><button class="bg-white border border-slate-300 rounded-xl px-5 font-medium">Cari</button></form><div class="grid sm:grid-cols-2 gap-3">{% for p in rows %}<div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4 flex gap-3 items-center !p-4 !mb-0"><div class="w-10 h-10 shrink-0 rounded-full bg-emerald-50 text-emerald-700 grid place-items-center font-semibold">{{ p.nama[-1] }}</div><div class="min-w-0 flex-1"><div class="font-semibold truncate">{{ p.nama }}</div><div class="text-sm text-slate-500">Kamar {{ p.nomor_kamar }} &middot; masuk {{ p.tanggal_masuk }}</div><div class="text-xs text-slate-400 truncate">{{ p.asal_kampus }}</div></div>{% if p.foto_ktp %}<a href="/file/{{ p.foto_ktp }}" target=_blank class="text-sm text-emerald-700 font-medium">KTP</a>{% endif %}</div>{% else %}<p class="text-slate-500">Tidak ada penghuni ditemukan.</p>{% endfor %}</div>{% endblock %}""",
"tambah.html": BADGE + """{% extends 'base.html' %}{% block c %}{{ h('Tambah penghuni', 'Akun login penghuni dibuat otomatis setelah disimpan.') }}<form method=post enctype=multipart/form-data class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4"><input name=nama placeholder="Nama lengkap" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required><input name=no_hp placeholder="No. HP (untuk WhatsApp)" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required><input name=kampus placeholder="Asal kampus" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600"><label class="text-sm text-slate-500">Foto KTP (jpg/png/pdf)</label><input name=ktp type=file accept="image/*,.pdf" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600"><label class="text-sm text-slate-500">Kamar</label><select name=kamar class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required>{% for k in kosong %}<option value="{{ k.id_kamar }}">Kamar {{ k.nomor_kamar }}</option>{% endfor %}</select><div class="grid grid-cols-2 gap-3"><div><label class="text-sm text-slate-500">Tanggal masuk</label><input name=masuk type=date value="{{ hariini }}" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required></div><div><label class="text-sm text-slate-500">Tarif/bulan</label><input name=tarif type=number value=500000 class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required></div></div><button class="block w-full text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3.5 shadow-sm transition">Simpan penghuni</button></form>{% endblock %}""",
"akun.html": BADGE + """{% extends 'base.html' %}{% block c %}{{ h('Penghuni tersimpan', 'Akun dibuat otomatis. Info ini hanya tampil sekali.') }}<div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4"><div class="text-sm text-slate-500">Username</div><div class="text-xl font-bold mb-3">{{ user }}</div><div class="text-sm text-slate-500">Password sementara</div><div class="text-xl font-bold">{{ pw }}</div></div><a class="block w-full text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3.5 shadow-sm transition mb-3" href="{{ wa }}" target=_blank>Kirim lewat WhatsApp</a><a class="block text-center text-slate-600 underline" href=/penghuni>Kembali ke daftar penghuni</a>{% endblock %}""",
"bayar.html": BADGE + """{% extends 'base.html' %}{% block w %}max-w-5xl{% endblock %}{% block c %}{{ h('Pembayaran', 'Catat pembayaran sewa yang masuk') }}<div class="grid lg:grid-cols-2 gap-4 items-start"><form method=post enctype=multipart/form-data class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4"><h2 class="font-semibold text-lg mb-3">Catat pembayaran</h2><label class="text-sm text-slate-500">Tagihan</label><select name=tagihan class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required>{% for t in rows %}<option value="{{ t.id_tagihan }}">{{ t.nama }} - Kamar {{ t.nomor_kamar }} - {{ t.periode }} - {{ t.jumlah|rp }}</option>{% endfor %}</select><label class="text-sm text-slate-500">Tanggal bayar</label><input name=tanggal type=date value="{{ hariini }}" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600"><label class="text-sm text-slate-500">Metode</label><select name=metode class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600"><option value=tunai>Tunai</option><option value=transfer>Transfer</option></select><label class="text-sm text-slate-500">Bukti transfer (opsional)</label><input name=bukti type=file accept="image/*,.pdf" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600"><button class="block w-full text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3.5 shadow-sm transition">Simpan pembayaran</button></form><div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4"><div class="flex justify-between mb-2"><h2 class="font-semibold text-lg">Belum lunas</h2><span class="text-sm text-slate-500">{{ rows|length }} tagihan</span></div>{% for t in rows %}<div class="flex items-center gap-3 py-3 {{ 'border-t border-slate-100' if not loop.first }}"><div class="w-10 h-10 shrink-0 rounded-full bg-emerald-50 text-emerald-700 grid place-items-center font-semibold">{{ t.nama[-1] }}</div><div class="flex-1 min-w-0"><div class="font-medium truncate">{{ t.nama }} <span class="text-slate-400 font-normal">Kamar {{ t.nomor_kamar }}</span></div><div class="text-sm text-slate-500">{{ t.periode }} &middot; {{ t.jumlah|rp }}</div></div>{{ b(t.status) }}</div>{% else %}<p class="text-slate-500">Semua tagihan sudah lunas.</p>{% endfor %}</div></div>{% endblock %}""",
"pengeluaran.html": BADGE + """{% extends 'base.html' %}{% block w %}max-w-5xl{% endblock %}{% block c %}{{ h('Pengeluaran', 'Bulan ' ~ per) }}<div class="grid lg:grid-cols-5 gap-4 items-start"><div class="lg:col-span-2"><div class="rounded-2xl p-5 bg-emerald-700 text-white shadow-sm mb-4"><div class="text-sm text-emerald-100">Total pengeluaran</div><div class="text-2xl font-bold">{{ total|rp }}</div></div><form method=post class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4"><h2 class="font-semibold text-lg mb-3">Catat pengeluaran</h2><select name=kategori class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600">{% for k in kat %}<option value="{{ k.id_kategori }}">{{ k.nama_kategori }}</option>{% endfor %}</select><input name=tanggal type=date value="{{ hariini }}" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600"><input name=jumlah type=number placeholder="Jumlah (Rp)" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required><input name=ket placeholder="Keterangan" class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600"><button class="block w-full text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3.5 shadow-sm transition">Simpan</button></form></div><div class="lg:col-span-3 C">{% for e in rows %}<div class="flex items-center justify-between gap-3 py-3 {{ 'border-t border-slate-100' if not loop.first }}"><div><span class="inline-block px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-700 text-xs font-semibold">{{ e.nama_kategori }}</span><div class="text-sm text-slate-500 mt-1">{{ e.tanggal }} {{ e.keterangan }}</div></div><div class="font-semibold">{{ e.jumlah|rp }}</div></div>{% else %}<p class="text-slate-500">Belum ada pengeluaran bulan ini.</p>{% endfor %}</div></div>{% endblock %}""",
"keluhan.html": BADGE + """{% extends 'base.html' %}{% block w %}max-w-4xl{% endblock %}{% block c %}{{ h('Keluhan & perawatan', 'Laporan kerusakan dari penghuni') }}<div class="grid sm:grid-cols-2 gap-3">{% for k in rows %}<div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4 !mb-0"><div class="flex justify-between items-start"><div class="font-semibold">Kamar {{ k.nomor_kamar }} <span class="text-slate-400 font-normal">{{ k.nama or '' }}</span></div>{{ b(k.status) }}</div><p class="my-2">{{ k.deskripsi }}</p><div class="text-xs text-slate-400">{{ k.tanggal_lapor }}{% if k.tanggal_selesai %} &middot; selesai {{ k.tanggal_selesai }}{% endif %}</div><form method=post class="flex gap-2 mt-3"><input type=hidden name=id value="{{ k.id_keluhan }}"><select name=status class="border border-slate-300 rounded-xl p-2 flex-1 bg-white">{% for s in ['baru','diproses','selesai'] %}<option {{ 'selected' if s==k.status }}>{{ s }}</option>{% endfor %}</select><button class="bg-emerald-700 text-white rounded-xl px-4 font-medium">Simpan</button></form></div>{% else %}<p class="text-slate-500">Belum ada keluhan.</p>{% endfor %}</div>{% endblock %}""",
"laporan.html": BADGE + """{% extends 'base.html' %}{% block w %}max-w-4xl{% endblock %}{% block c %}<div class="flex flex-wrap items-end justify-between gap-3 mb-4"><div>{{ h('Laporan bulanan', 'Nina Kos - ' ~ per) }}</div><form class="print:hidden flex gap-2"><select name=bulan class="border border-slate-300 rounded-xl px-3 py-2 bg-white">{% for m in bulan %}<option {{ 'selected' if m==per }}>{{ m }}</option>{% endfor %}</select><button class="bg-white border border-slate-300 rounded-xl px-4 font-medium">Tampilkan</button></form></div><div class="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-4"><div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4 !mb-0"><div class="text-sm text-slate-500">Pemasukan</div><div class="text-xl font-bold">{{ masuk|rp }}</div></div><div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4 !mb-0"><div class="text-sm text-slate-500">Pengeluaran</div><div class="text-xl font-bold">{{ keluar|rp }}</div></div><div class="rounded-2xl p-5 bg-emerald-700 text-white"><div class="text-sm text-emerald-100">Laba</div><div class="text-xl font-bold">{{ (masuk-keluar)|rp }}</div></div><div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4 !mb-0"><div class="text-sm text-slate-500">Tingkat hunian</div><div class="text-xl font-bold">{{ hunian }}%</div></div></div><div class="grid md:grid-cols-2 gap-4"><div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4 !mb-0"><h2 class="font-semibold mb-3">Pengeluaran per kategori</h2>{% for r in kat %}<div class="mb-3 text-sm"><div class="flex justify-between"><span>{{ r.n }}</span><span>{{ r.s|rp }}</span></div><div class="bg-slate-100 rounded h-2 mt-1"><div class="bg-emerald-600 h-2 rounded" style="width:{{ (r.s/maks*100)|int }}%"></div></div></div>{% else %}<p class="text-slate-500">Tidak ada data.</p>{% endfor %}</div><div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5 mb-4 !mb-0"><h2 class="font-semibold mb-3">Tunggakan</h2>{% for t in tunggak %}<div class="flex justify-between items-center py-2 {{ 'border-t border-slate-100' if not loop.first }}"><span>{{ t.nama }} <span class="text-slate-400">Kamar {{ t.nomor_kamar }}</span></span><span>{{ t.jumlah|rp }} {{ b(t.status) }}</span></div>{% else %}<p class="text-slate-500">Tidak ada tunggakan.</p>{% endfor %}</div></div><button onclick=print() class="print:hidden mt-4 block w-full text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3.5 shadow-sm transition">Unduh PDF</button><p class="print:hidden text-sm text-slate-400 mt-2 text-center">Pilih "Simpan sebagai PDF" pada jendela cetak.</p>{% endblock %}""",
"base.html": HEAD + """<body class="min-h-screen">{% set own = session.peran=='pemilik' %}
{% if own %}{% set links = [('/','Ringkasan','M3 11l9-8 9 8v10a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z'),('/kamar','Kamar','M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z'),('/penghuni','Penghuni','M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8'),('/bayar','Pembayaran','M2 6h20v12H2zM2 10h20'),('/pengeluaran','Pengeluaran','M12 3v14m0 0l-5-5m5 5l5-5M4 21h16'),('/keluhan','Keluhan','M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z'),('/laporan','Laporan','M3 3v18h18M7 15v3M12 9v9M17 5v13')] %}
<div id=ov class="hidden fixed inset-0 bg-black/40 z-40 lg:hidden"></div>
<aside id=sb class="fixed inset-y-0 left-0 z-50 w-64 bg-emerald-700 text-white flex flex-col -translate-x-full lg:translate-x-0 transition-transform print:hidden"><div class="h-16 px-5 flex items-center gap-3 border-b border-white/10"><span class="grid place-items-center w-9 h-9 rounded-xl bg-white text-emerald-700 font-extrabold">N</span><span class="font-bold text-lg">Nina Kos</span></div>
<nav class="flex-1 p-3 space-y-1 overflow-y-auto">{% for u,n,d in links %}<a href="{{ u }}" class="flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium {{ 'bg-white text-emerald-700' if (request.path==u or (u!='/' and request.path.startswith(u))) else 'text-emerald-100 hover:bg-white/10' }}">ICON{{ n }}</a>{% endfor %}</nav>
<div class="p-3 border-t border-white/10"><div class="flex items-center gap-3 px-2 py-2"><div class="w-9 h-9 rounded-full bg-emerald-300 text-emerald-800 grid place-items-center font-bold">{{ session.nama[0] }}</div><div class="min-w-0"><div class="text-sm font-semibold truncate">{{ session.nama }}</div><div class="text-xs text-emerald-200">Pemilik kos</div></div></div><a href=/ganti-password class="block px-3 py-2 text-sm text-emerald-100 hover:bg-white/10 rounded-lg">Ganti password</a><a href=/logout class="block px-3 py-2 text-sm text-emerald-100 hover:bg-white/10 rounded-lg">Keluar</a></div></aside>
<div class="lg:pl-64"><header class="sticky top-0 z-30 h-16 bg-slate-50/90 backdrop-blur border-b border-slate-200 px-4 flex items-center justify-between print:hidden"><button id=mb class="lg:hidden p-2 -ml-2 rounded-lg hover:bg-slate-100" aria-label=Menu><svg width=24 height=24 viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2 stroke-linecap=round><path d="M4 6h16M4 12h16M4 18h16"/></svg></button><span class="lg:hidden font-bold text-emerald-700">Nina Kos</span><span class="text-sm font-medium text-slate-700 ml-auto">{{ session.nama }}</span></header>
{% elif session.peran %}<header class="bg-white border-b border-slate-200"><div class="max-w-4xl mx-auto px-4 h-16 flex items-center justify-between"><span class="flex items-center gap-2 font-bold text-lg text-emerald-700"><span class="grid place-items-center w-9 h-9 rounded-xl bg-emerald-700 text-white">N</span>Nina Kos</span><span class="flex items-center gap-3 text-sm"><span class="hidden sm:block text-slate-500">{{ session.nama }}</span><a href=/logout class="font-medium text-red-500 hover:bg-red-50 rounded-lg px-3 py-2">Keluar</a></span></div></header>{% endif %}
<main class="{% block w %}max-w-3xl{% endblock %} mx-auto px-4 py-6">{% for m in get_flashed_messages() %}<div class="bg-emerald-50 border border-emerald-200 text-emerald-800 p-3 rounded-xl mb-4">{{ m }}</div>{% endfor %}{% block c %}{% endblock %}</main>{% if own %}</div>{% endif %}""".replace("ICON", '<svg class="w-5 h-5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="{{ d }}"/></svg>') + TAIL,
"login.html": HEAD + """<body><div class="min-h-screen grid lg:grid-cols-2"><div class="hidden lg:flex relative overflow-hidden flex-col justify-between bg-emerald-700 text-white p-12"><div class="absolute -right-24 -top-24 w-96 h-96 rounded-full bg-white/5"></div><div class="absolute -left-20 bottom-10 w-72 h-72 rounded-full bg-white/5"></div><div class="relative flex items-center gap-3"><span class="grid place-items-center w-10 h-10 rounded-xl bg-white text-emerald-700 font-extrabold">N</span><span class="font-bold text-xl">Nina Kos</span></div><div class="relative"><h2 class="!text-white text-4xl font-extrabold leading-tight mb-4">Kelola kos lebih tertata, tagihan lebih tepat waktu.</h2><p class="text-emerald-100 max-w-md">Pantau kamar, penghuni, pembayaran, dan pengeluaran dalam satu tempat.</p></div><p class="relative text-sm text-emerald-200">Sistem Informasi Manajemen Kos</p></div>
<div class="flex items-center justify-center p-6"><div class="w-full max-w-sm"><div class="lg:hidden flex items-center gap-2 font-bold text-lg text-emerald-700 mb-8"><span class="grid place-items-center w-9 h-9 rounded-xl bg-emerald-700 text-white">N</span>Nina Kos</div><h1 class="!mb-1 text-3xl">Selamat datang</h1><p class="text-slate-500 mb-6">Masuk untuk melanjutkan ke akun Anda.</p>{% for m in get_flashed_messages() %}<div class="bg-red-50 border border-red-200 text-red-700 rounded-xl p-3 mb-4 text-sm">{{ m }}</div>{% endfor %}
<form method=post><label class="text-sm font-medium text-slate-700">Username</label><input name=username autocomplete=username class="w-full border border-slate-300 rounded-xl px-4 py-3 mt-1 mb-4 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required><label class="text-sm font-medium text-slate-700">Password</label><div class="relative mt-1 mb-5"><input id=pw name=password type=password autocomplete=current-password class="w-full border border-slate-300 rounded-xl px-4 py-3 pr-24 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" required><button type=button onclick="pw.type=pw.type=='password'?'text':'password'" class="absolute right-3 top-3 text-sm font-medium text-emerald-700">Tampilkan</button></div><button class="block w-full text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3.5 shadow-sm">Masuk</button></form><p class="text-xs text-slate-400 mt-6 text-center">Hanya untuk pemilik dan penghuni kos.</p></div></div></div>""" + TAIL,
"beranda.html": BADGE + """{% extends 'base.html' %}{% block w %}max-w-6xl{% endblock %}{% block c %}
<div class="flex flex-wrap items-end justify-between gap-3 mb-6"><div>{{ h('Selamat datang, ' ~ session.nama, 'Ringkasan operasional kos bulan ini') }}</div><div class="flex gap-2"><a href=/pengeluaran class="bg-white border border-slate-300 hover:bg-slate-50 font-semibold rounded-xl px-4 py-2.5 text-sm">Catat pengeluaran</a><a href=/bayar class="bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl px-4 py-2.5 text-sm">Catat pembayaran</a></div></div>
<div class="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">{% for lbl,val,note in [('Total kamar', total_kamar, renov ~ ' renovasi'),('Kamar terisi', terisi, 'dari ' ~ total_kamar ~ ' kamar'),('Kamar kosong', kosong|length, 'siap disewa'),('Pemasukan bulan ini', masuk|rp, 'laba ' ~ ((masuk-keluar)|rp))] %}<div class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><div class="text-sm text-slate-500">{{ lbl }}</div><div class="text-2xl font-extrabold text-slate-900 mt-1">{{ val }}</div><div class="text-xs text-slate-400 mt-1">{{ note }}</div></div>{% endfor %}</div>
<div class="grid lg:grid-cols-3 gap-4 mb-4"><section class="lg:col-span-2 bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><h2 class="font-bold text-lg">Pemasukan 6 bulan terakhir</h2><p class="text-sm text-slate-500 mb-4">Pengeluaran bulan ini {{ keluar|rp }}</p><div class="flex items-end gap-3 h-48">{% for p,v in grafik %}<div class="flex-1 h-full flex flex-col items-center gap-1"><span class="text-[11px] text-slate-500">{{ (v/1000000)|round(1) }}jt</span><div class="flex-1 w-full flex items-end"><div class="w-full rounded-t-lg bg-emerald-700" style="height:{{ [(v/maks*100)|int, 3]|max }}%"></div></div><span class="text-xs text-slate-500">{{ p[5:] }}</span></div>{% endfor %}</div></section>
<section class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><h2 class="font-bold text-lg mb-4">Status hunian</h2>{% set tp = (terisi*100/total_kamar) if total_kamar else 0 %}{% set kp = (kosong|length*100/total_kamar) if total_kamar else 0 %}<div class="relative w-36 h-36 mx-auto"><svg viewBox="0 0 36 36" class="w-full h-full -rotate-90"><circle cx=18 cy=18 r=15.9155 fill=none stroke="#E3E7E0" stroke-width=4 /><circle cx=18 cy=18 r=15.9155 fill=none stroke="#244B3A" stroke-width=4 stroke-dasharray="{{ tp }} {{ 100-tp }}" /><circle cx=18 cy=18 r=15.9155 fill=none stroke="#A8BFA8" stroke-width=4 stroke-dasharray="{{ kp }} {{ 100-kp }}" stroke-dashoffset="{{ -tp }}" /></svg><div class="absolute inset-0 grid place-items-center text-2xl font-extrabold text-slate-900">{{ tp|round|int }}%</div></div>
<div class="mt-5 space-y-2 text-sm"><div class="flex justify-between"><span class="flex items-center gap-2"><i class="w-3 h-3 rounded-full bg-emerald-700"></i>Terisi</span><b>{{ terisi }}</b></div><div class="flex justify-between"><span class="flex items-center gap-2"><i class="w-3 h-3 rounded-full bg-emerald-300"></i>Kosong</span><b>{{ kosong|length }}</b></div><div class="flex justify-between"><span class="flex items-center gap-2"><i class="w-3 h-3 rounded-full bg-slate-200"></i>Renovasi</span><b>{{ renov }}</b></div></div></section></div>
<div class="grid lg:grid-cols-3 gap-4"><section class="lg:col-span-2 bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><div class="flex items-center justify-between mb-2"><h2 class="font-bold text-lg">Perlu ditagih</h2><span class="text-sm text-slate-500">{{ tagih|length }} tagihan</span></div>
{% for t in tagih %}<div class="flex items-center gap-3 py-3 {{ 'border-t border-slate-100' if not loop.first }}"><div class="w-10 h-10 shrink-0 rounded-full bg-emerald-100 text-emerald-700 grid place-items-center font-semibold">{{ t.nama[-1] }}</div><div class="flex-1 min-w-0"><div class="font-semibold truncate">{{ t.nama }} <span class="text-slate-400 font-normal">Kamar {{ t.nomor_kamar }}</span></div><div class="text-sm text-slate-500 flex flex-wrap items-center gap-2">Jatuh tempo {{ t.jatuh_tempo }} {{ b(t.status) }}</div></div><a href="{{ wa[t.id_tagihan] }}" target=_blank class="shrink-0 text-sm font-semibold text-emerald-700 border border-emerald-200 hover:bg-emerald-50 rounded-lg px-3 py-2">Ingatkan WA</a></div>{% else %}<p class="text-slate-500 py-6 text-center">Semua tagihan bulan ini sudah lunas.</p>{% endfor %}</section>
<section class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><h2 class="font-bold text-lg mb-2">Aktivitas terbaru</h2>{% for r in recent %}<div class="py-3 {{ 'border-t border-slate-100' if not loop.first }}"><div class="text-sm"><b>{{ r.nama }}</b> membayar {{ r.jumlah_bayar|rp }}</div><div class="text-xs text-slate-400">Kamar {{ r.nomor_kamar }} &middot; {{ r.tanggal_bayar }}</div></div>{% else %}<p class="text-slate-500 py-6 text-center">Belum ada pembayaran.</p>{% endfor %}</section></div>{% endblock %}""",
"saya.html": BADGE + """{% extends 'base.html' %}{% block w %}max-w-4xl{% endblock %}{% block c %}{{ h('Halo, ' ~ session.nama, 'Kamar ' ~ kamar) }}<div class="grid lg:grid-cols-3 gap-4 items-start"><div class="lg:col-span-2 space-y-4">
{% if tag %}<section class="rounded-2xl p-6 bg-emerald-700 text-white shadow-sm"><div class="text-sm text-emerald-100">Tagihan {{ tag[0].periode }}</div><div class="text-3xl font-extrabold my-1">{{ tag[0].jumlah|rp }}</div><div class="text-sm text-emerald-100 flex flex-wrap items-center gap-2">Jatuh tempo {{ tag[0].jatuh_tempo }} {{ b(tag[0].status) }}</div>{% if sisa is not none %}<div class="mt-3 inline-block bg-white/15 rounded-lg px-3 py-1 text-sm font-medium">{{ (sisa ~ ' hari lagi') if sisa>=0 else ('Terlambat ' ~ (-sisa) ~ ' hari') }}</div>{% endif %}</section>{% endif %}
<section class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><h2 class="font-bold text-lg mb-2">Riwayat pembayaran</h2>{% for t in tag %}<div class="flex justify-between items-center py-2.5 {{ 'border-t border-slate-100' if not loop.first }}"><span>{{ t.periode }} &middot; {{ t.jumlah|rp }}</span>{{ b(t.status) }}</div>{% else %}<p class="text-slate-500">Belum ada tagihan.</p>{% endfor %}</section>
<section class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><h2 class="font-bold text-lg mb-3">Keluhan saya</h2><form method=post><textarea name=isi class="w-full border border-slate-300 rounded-xl px-4 py-3 mb-3 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600" placeholder="Tulis keluhan, misalnya kran air macet" required></textarea><button class="block w-full text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3 shadow-sm">Kirim keluhan</button></form>{% for k in keluhan %}<div class="border-t border-slate-100 mt-4 pt-3 flex justify-between gap-3"><div>{{ k.deskripsi }}<div class="text-xs text-slate-400">{{ k.tanggal_lapor }}</div></div>{{ b(k.status) }}</div>{% endfor %}</section></div>
<div class="space-y-4">{% if info %}<section class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><h2 class="font-bold text-lg mb-3">Info kamar</h2><dl class="text-sm space-y-2"><div class="flex justify-between"><dt class="text-slate-500">Kamar</dt><dd class="font-semibold">{{ info.nomor_kamar }}</dd></div><div class="flex justify-between"><dt class="text-slate-500">Tarif/bulan</dt><dd class="font-semibold">{{ info.tarif_sewa|rp }}</dd></div><div class="flex justify-between"><dt class="text-slate-500">Masuk sejak</dt><dd class="font-semibold">{{ info.tanggal_masuk }}</dd></div><div><dt class="text-slate-500">Fasilitas</dt><dd class="font-medium mt-0.5">{{ info.fasilitas }}</dd></div></dl></section>{% endif %}
<section class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><h2 class="font-bold text-lg mb-2">Cara pembayaran</h2><p class="text-sm text-slate-600">{{ info_bayar }}</p></section>
<section class="bg-white rounded-2xl border border-slate-200 shadow-sm p-5"><h2 class="font-bold text-lg mb-2">Hubungi pemilik</h2>{% if owner_wa %}<a href="https://wa.me/{{ owner_wa }}?text=Halo%20Pak%20Maksum%2C%20saya%20{{ session.nama|urlencode }}%20(Kamar%20{{ kamar }})" target=_blank class="block text-center bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl py-3">Chat WhatsApp</a>{% else %}<p class="text-sm text-slate-500">Nomor WhatsApp pemilik belum diatur.</p>{% endif %}</section>
<a class="block text-center text-sm text-slate-500 underline" href=/ganti-password>Ganti password</a></div></div>{% endblock %}""",
"galat.html": "{% extends 'base.html' %}{% block c %}<div class='min-h-[50vh] grid place-items-center'><div class='bg-white rounded-2xl border border-slate-200 shadow-sm p-8 max-w-md text-center'><div class='text-5xl font-extrabold text-emerald-700 mb-2'>{{ kode }}</div><h1 class='!mb-2'>{{ judul }}</h1><p class='text-slate-500 mb-6'>{{ pesan }}</p><a href='{{ home }}' class='inline-block bg-emerald-700 hover:bg-emerald-800 text-white font-semibold rounded-xl px-6 py-3'>Kembali</a> <a href=/logout class='inline-block text-slate-500 underline px-4'>Ganti akun</a></div></div>{% endblock %}",
}
app.jinja_loader = DictLoader(T)

# ---------- Data contoh (disamarkan) ----------
def seed():
    with app.app_context():
        buat_skema()
        if q1("SELECT 1 FROM pengguna"): return
        run("INSERT INTO pengguna(nama,username,password_hash,peran) VALUES('Pak Maksum','pemilik',?, 'pemilik')", (H("kos12345"),))
        for k in ["Listrik", "Air", "Wifi", "Kebersihan", "Perawatan", "Renovasi", "Lainnya"]: run("INSERT INTO kategori_pengeluaran(nama_kategori) VALUES(?)", (k,))
        terisi = [1, 2, 3, 5, 6, 7, 8, 10]
        for n in range(1, 13):
            run("INSERT INTO kamar(nomor_kamar,tarif_bulanan,fasilitas,status) VALUES(?,?,?,?)",
                (str(n), 500000, "Kasur, lemari, kipas angin, wifi", "terisi" if n in terisi else "renovasi" if n == 12 else "kosong"))
        for i, n in enumerate(terisi):
            pid = run("INSERT INTO penghuni(nama,no_hp,asal_kampus) VALUES(?,?,?)", (f"Penghuni {'ABCDEFGH'[i]}", f"081200000{i:03d}", "Universitas Negeri Semarang"))
            run("INSERT INTO sewa(id_penghuni,id_kamar,tanggal_masuk,tarif_sewa,status) VALUES(?,?,?,500000,'aktif')", (pid, n, f"{2023 + i // 3}-{(i * 3) % 12 + 1:02d}-{3 + i * 3:02d}"))
            run("INSERT INTO pengguna(id_penghuni,nama,username,password_hash,peran) VALUES(?,?,?,?, 'penghuni')", (pid, f"Penghuni {'ABCDEFGH'[i]}", f"penghuni-kamar{n}", H("kos12345")))
        for j in range(5, -1, -1):
            per = bulan_lalu(j); buat_tagihan(per)
            for t in q("SELECT * FROM tagihan WHERE periode=?", (per,)):
                if j > 0 or t["id_sewa"] not in (3, 6):
                    bayar(t["id_tagihan"], 1, per + "-" + t["jatuh_tempo"][8:], "transfer" if t["id_sewa"] % 2 else "tunai")
            for kat, jml in [(1, 1800000), (2, 350000), (3, 400000), (4, 300000)]:
                run("INSERT INTO pengeluaran(id_kategori,id_pengguna,tanggal,jumlah,keterangan) VALUES(?,1,?,?,'Rutin')", (kat, per + "-10", jml))
        for kmr, teks, st in [(3, "Atap bocor", "diproses"), (5, "Kipas rusak", "baru"), (8, "Kran air macet", "selesai")]:
            run("INSERT INTO keluhan(id_kamar,tanggal_lapor,deskripsi,status) VALUES(?,?,?,?)", (kmr, bulan_lalu(0) + "-02", teks, st))

if __name__ == "__main__":
    seed()
    if sys.argv[1:] != ["seed"]: app.run(debug=True)   # 'python app.py seed' hanya mengisi database

# Cara Aktifkan Notifikasi Lock Screen (iPhone & iPad) — Gratis di Cloudflare

Folder `push-worker/` ini membuat **RoseLock (`roselock.liliebeworld.my.id`)** bisa mengirim **Push Notification beneran ke Lock Screen iPhone & iPad** walau aplikasi sedang tertutup!

## Langkah 1 — Install RoseLock ke Home Screen (WAJIB untuk iPhone/iPad!)
1. Buka **`https://roselock.liliebeworld.my.id`** di **Safari** (iOS / iPadOS 16.4+).
2. Tap tombol **Share** (ikon kotak + panah ke atas) → pilih **Add to Home Screen** → **Add**.
3. Buka RoseLock lewat **ikon baru di Home Screen** kamu.

## Langkah 2 — Deploy Cloudflare Worker (Gratis, 2 Menit!)
Kamu bisa pakai **Cloudflare Dashboard** (tanpa terminal):
1. Buka **Cloudflare Dashboard → Storage & Databases → KV** → klik **Create a namespace** → beri nama `ROSELOCK_PUSH`.
2. Buka **Workers & Pages → Create → Create Worker** → beri nama `roselock-push` → klik **Deploy**.
3. Klik **Edit code**, hapus isi default, lalu copy-paste seluruh isi file `push-worker/worker.js` → klik **Deploy**.
4. Masuk ke tab **Settings** di Worker `roselock-push`:
   - **Bindings → Add → KV namespace**: Variable name = `ROSELOCK_PUSH`, pilih namespace `ROSELOCK_PUSH`.
   - **Triggers → Cron Triggers → Add Cron Trigger**: isi `*/5 * * * *` (cek jadwal tiap 5 menit).
   - **Variables and Secrets → Add (Type: Secret)** untuk 2 key VAPID:
     - `VAPID_PUBLIC_KEY`
     - `VAPID_PRIVATE_KEY`
     *(Generate sekali lewat `node push-worker/generate-vapid.mjs`, atau pakai generator VAPID P-256 mana saja).*

## Langkah 3 — Sambungkan di Settings RoseLock
1. Buka app **RoseLock** dari Home Screen iPhone/iPad.
2. Masuk ke **Settings (ikon gear) → Reminders & Notifications**.
3. Masukkan URL Worker kamu (misal `https://roselock-push.<subdomain>.workers.dev`) di kolom **Push Worker URL**.
4. Tap **Enable Notifications ♡** → pilih **Allow** saat iOS meminta izin notifikasi.
5. Tap **Test Notif** — notifikasi *"RoseLock ♡ Notifikasi Aktif!"* langsung muncul di Lock Screen kamu!

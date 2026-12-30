// RoseLock Web Push Cloudflare Worker (Zero External Dependencies!)
// Supports Apple Safari iOS/iPadOS 16.4+ PWA Push, Android Chrome, and Desktop Browsers.
// Implements RFC 8292 (VAPID ES256) + RFC 8291 (aes128gcm) natively via Web Crypto API.
// Auto-deployed from GitHub push-worker/ (v1.1)
//
// Bindings required in Cloudflare:
// - KV Namespace: ROSELOCK_PUSH
// - Secrets / Env Vars:
//     VAPID_PUBLIC_KEY  (base64url 65-byte uncompressed P-256 public key)
//     VAPID_PRIVATE_KEY (base64url 32-byte P-256 private scalar d)
//     VAPID_SUBJECT     (optional, default "mailto:hello@liliebeworld.my.id")
// - Cron Trigger: */5 * * * *  (every 5 minutes)

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type"
};

function jsonRes(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json", ...CORS_HEADERS }
  });
}

// ---- Base64URL & Byte Helpers ----
function b64uEncode(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let bin = "";
  for (let i = 0; i < arr.length; i++) bin += String.fromCharCode(arr[i]);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}
function b64uDecode(str) {
  const s = String(str || "").replace(/-/g, "+").replace(/_/g, "/");
  const pad = s.length % 4 ? "=".repeat(4 - (s.length % 4)) : "";
  const bin = atob(s + pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
function concatBytes(...parts) {
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(total);
  let off = 0;
  for (const p of parts) { out.set(p, off); off += p.length; }
  return out;
}
async function hmacSha256(keyBytes, dataBytes) {
  const k = await crypto.subtle.importKey("raw", keyBytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", k, dataBytes));
}
async function hkdfExtractExpand(salt, ikm, info, length) {
  const prk = await hmacSha256(salt, ikm);
  const t1 = await hmacSha256(prk, concatBytes(info, new Uint8Array([1])));
  return t1.slice(0, length);
}

// ---- RFC 8292: VAPID ES256 Authorization Header ----
async function buildVapidHeader(endpoint, env) {
  const pubRaw = b64uDecode(env.VAPID_PUBLIC_KEY);
  if (pubRaw.length !== 65 || pubRaw[0] !== 4) throw new Error("Invalid VAPID_PUBLIC_KEY (expected 65-byte uncompressed P-256 key)");
  const x = b64uEncode(pubRaw.slice(1, 33));
  const y = b64uEncode(pubRaw.slice(33, 65));
  const d = env.VAPID_PRIVATE_KEY.trim();

  const privKey = await crypto.subtle.importKey(
    "jwk",
    { kty: "EC", crv: "P-256", x, y, d, ext: true },
    { name: "ECDSA", namedCurve: "P-256" },
    false,
    ["sign"]
  );

  const origin = new URL(endpoint).origin;
  const enc = new TextEncoder();
  const headerB64 = b64uEncode(enc.encode(JSON.stringify({ typ: "JWT", alg: "ES256" })));
  const payloadB64 = b64uEncode(enc.encode(JSON.stringify({
    aud: origin,
    exp: Math.floor(Date.now() / 1000) + 12 * 3600,
    sub: env.VAPID_SUBJECT || "mailto:hello@liliebeworld.my.id"
  })));
  const unsigned = `${headerB64}.${payloadB64}`;
  const sig = new Uint8Array(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, privKey, enc.encode(unsigned)));
  return `vapid t=${unsigned}.${b64uEncode(sig)}, k=${env.VAPID_PUBLIC_KEY.trim()}`;
}

// ---- RFC 8291: Web Push aes128gcm Payload Encryption ----
async function encryptWebPushPayload(subscription, payloadObj) {
  const uaPubBytes = b64uDecode(subscription.keys.p256dh);
  const authSecret = b64uDecode(subscription.keys.auth);

  const uaPubKey = await crypto.subtle.importKey(
    "raw", uaPubBytes, { name: "ECDH", namedCurve: "P-256" }, false, []
  );
  const asKeys = await crypto.subtle.generateKey(
    { name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]
  );
  const asPubBytes = new Uint8Array(await crypto.subtle.exportKey("raw", asKeys.publicKey));
  const sharedSecret = new Uint8Array(await crypto.subtle.deriveBits(
    { name: "ECDH", public: uaPubKey }, asKeys.privateKey, 256
  ));

  const enc = new TextEncoder();
  const keyInfo = concatBytes(enc.encode("WebPush: info\0"), uaPubBytes, asPubBytes);
  const ikm = await hkdfExtractExpand(authSecret, sharedSecret, keyInfo, 32);

  const salt = crypto.getRandomValues(new Uint8Array(16));
  const cek = await hkdfExtractExpand(salt, ikm, enc.encode("Content-Encoding: aes128gcm\0"), 16);
  const nonce = await hkdfExtractExpand(salt, ikm, enc.encode("Content-Encoding: nonce\0"), 12);

  const aesKey = await crypto.subtle.importKey("raw", cek, { name: "AES-GCM" }, false, ["encrypt"]);
  const plaintext = concatBytes(enc.encode(JSON.stringify(payloadObj)), new Uint8Array([2]));
  const ciphertext = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce }, aesKey, plaintext));

  const rs = new Uint8Array(4);
  new DataView(rs.buffer).setUint32(0, 4096, false);
  return concatBytes(salt, rs, new Uint8Array([asPubBytes.length]), asPubBytes, ciphertext);
}

async function sendWebPush(subscription, payloadObj, env) {
  const body = await encryptWebPushPayload(subscription, payloadObj);
  const authHeader = await buildVapidHeader(subscription.endpoint, env);
  const res = await fetch(subscription.endpoint, {
    method: "POST",
    headers: {
      "Authorization": authHeader,
      "Content-Type": "application/octet-stream",
      "Content-Encoding": "aes128gcm",
      "TTL": "86400",
      "Urgency": "high"
    },
    body
  });
  return res.status;
}

// ---- Timezone & Reminder Evaluation Helpers ----
function getLocalParts(nowDate, tz) {
  let zone = tz || "Asia/Jakarta";
  let parts;
  try {
    parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: zone,
      year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hour12: false
    }).formatToParts(nowDate);
  } catch {
    parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Jakarta",
      year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hour12: false
    }).formatToParts(nowDate);
  }
  const map = {};
  for (const p of parts) map[p.type] = p.value;
  const h = parseInt(map.hour === "24" ? "0" : map.hour, 10);
  const m = parseInt(map.minute, 10);
  return {
    iso: `${map.year}-${map.month}-${map.day}`,
    hhmm: `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`,
    mins: h * 60 + m
  };
}

function hhmmToMins(s) {
  if (!s || !String(s).includes(":")) return -1;
  const [h, m] = String(s).split(":").map(Number);
  return isNaN(h) || isNaN(m) ? -1 : h * 60 + m;
}

function isInQuietHours(curMins, startStr, endStr) {
  const s = hhmmToMins(startStr), e = hhmmToMins(endStr);
  if (s < 0 || e < 0 || s === e) return false;
  if (s < e) return curMins >= s && curMins < e;
  return curMins >= s || curMins < e;
}

function withinWindow(curMins, targetMins, win = 8) {
  if (targetMins < 0) return false;
  const diff = curMins - targetMins;
  return diff >= 0 && diff <= win;
}

function daysBetweenIso(a, b) {
  const t0 = Date.parse(a + "T00:00:00Z");
  const t1 = Date.parse(b + "T00:00:00Z");
  if (isNaN(t0) || isNaN(t1)) return null;
  return Math.round((t1 - t0) / 86400000);
}

async function processScheduledReminders(env) {
  if (!env.ROSELOCK_PUSH || !env.VAPID_PUBLIC_KEY || !env.VAPID_PRIVATE_KEY) return;
  const list = await env.ROSELOCK_PUSH.list({ prefix: "dev:" });
  const now = new Date();

  for (const k of list.keys) {
    const raw = await env.ROSELOCK_PUSH.get(k.name);
    if (!raw) continue;
    let rec;
    try { rec = JSON.parse(raw); } catch { continue; }
    if (!rec?.subscription?.endpoint || !rec.reminders?.enabled) continue;

    const loc = getLocalParts(now, rec.timezone);
    const rem = rec.reminders;
    if (isInQuietHours(loc.mins, rem.quietStart || "22:30", rem.quietEnd || "07:00")) continue;

    if (!rec.sentLog || rec.sentLog.date !== loc.iso) {
      rec.sentLog = { date: loc.iso, keys: [] };
    }
    const sent = new Set(rec.sentLog.keys || []);
    const toSend = [];

    // 1. Meds & Vitamins
    if (rem.medsEnabled !== false && Array.isArray(rem.meds)) {
      for (const m of rem.meds) {
        const tm = hhmmToMins(m.time);
        const tag = `med:${m.id}:${m.time}`;
        if (!sent.has(tag) && withinWindow(loc.mins, tm, 9)) {
          toSend.push({
            tag,
            title: "RoseLock · Waktunya Vitamin/Obat ♡",
            body: `${m.name}${m.dose ? ` (${m.dose})` : ""}${m.mealTiming ? ` · ${m.mealTiming}` : ""}`,
            url: "./?tab=meds"
          });
        }
      }
    }

    // 2. Pet Feeding (Lily, Liebe, Lulu, Lala)
    if (rem.petsEnabled !== false && Array.isArray(rem.pets) && rem.pets.length) {
      const petMins = hhmmToMins(rem.petTime || "10:00");
      const dueNames = rem.pets
        .filter(p => !p.premolt && p.nextDueIso && p.nextDueIso <= loc.iso)
        .map(p => p.name);
      const tag = `pets:${loc.iso}`;
      if (dueNames.length && !sent.has(tag) && withinWindow(loc.mins, petMins, 12)) {
        toSend.push({
          tag,
          title: "RoseLock · Jadwal Makan Pet ♡",
          body: `${dueNames.join(", ")} waktunya makan hari ini!`,
          url: "./?tab=pets"
        });
      }
    }

    // 3. Water Hydration Reminders
    const wInt = parseInt(rem.waterIntervalHrs, 10) || 0;
    if (wInt > 0) {
      for (let h = 9; h <= 21; h += wInt) {
        const tm = h * 60;
        const tag = `water:${h}`;
        if (!sent.has(tag) && withinWindow(loc.mins, tm, 9)) {
          toSend.push({
            tag,
            title: "RoseLock · Minum Air Dulu Yuk ♡",
            body: "Jangan lupa minum segelas air biar tetap segar!",
            url: "./?open=water"
          });
        }
      }
    }

    // 4. Concerts & Events (H-7, H-1, & Day-of at 09:00)
    if (rem.eventsEnabled !== false && Array.isArray(rem.events)) {
      const evMorning = 9 * 60;
      for (const ev of rem.events) {
        if (!ev.date) continue;
        const diff = daysBetweenIso(loc.iso, ev.date);
        if (diff === 7 || diff === 1 || diff === 0) {
          const tag = `ev:${ev.id}:h${diff}`;
          if (!sent.has(tag) && withinWindow(loc.mins, evMorning, 14)) {
            const label = diff === 0 ? "HARI INI!" : `H-${diff}`;
            toSend.push({
              tag,
              title: `RoseLock · ${label} ${ev.title}`,
              body: ev.venue ? `Venue: ${ev.venue}${ev.gateTime ? ` · Gate ${ev.gateTime}` : ""}` : "Cek tiket & packing checklist kamu ♡",
              url: "./?tab=events"
            });
          }
        }
      }
    }

    let expired = false;
    let changed = false;
    for (const item of toSend) {
      try {
        const st = await sendWebPush(rec.subscription, item, env);
        if (st === 404 || st === 410) { expired = true; break; }
        if (st >= 200 && st < 300) { sent.add(item.tag); changed = true; }
      } catch {}
    }

    if (expired) {
      await env.ROSELOCK_PUSH.delete(k.name);
    } else if (changed) {
      rec.sentLog.keys = Array.from(sent);
      await env.ROSELOCK_PUSH.put(k.name, JSON.stringify(rec));
    }
  }
}

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS_HEADERS });
    const url = new URL(request.url);

    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/health")) {
      return jsonRes({ ok: true, service: "roselock-push-worker", configured: !!(env.VAPID_PUBLIC_KEY && env.VAPID_PRIVATE_KEY && env.ROSELOCK_PUSH) });
    }

    if (request.method === "GET" && url.pathname === "/vapid-public-key") {
      if (!env.VAPID_PUBLIC_KEY) return jsonRes({ error: "VAPID_PUBLIC_KEY secret not set" }, 500);
      return jsonRes({ publicKey: env.VAPID_PUBLIC_KEY.trim() });
    }

    if (request.method === "POST" && url.pathname === "/sync") {
      try {
        const body = await request.json();
        if (!body?.deviceId || !body?.subscription?.endpoint) return jsonRes({ error: "Missing deviceId or subscription" }, 400);
        const key = "dev:" + String(body.deviceId).replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 64);
        const existingRaw = await env.ROSELOCK_PUSH.get(key);
        const existing = existingRaw ? JSON.parse(existingRaw) : {};
        const rec = {
          deviceId: body.deviceId,
          subscription: body.subscription,
          timezone: body.timezone || "Asia/Jakarta",
          reminders: body.reminders || { enabled: true },
          sentLog: existing.sentLog || null,
          updatedAt: Date.now()
        };
        await env.ROSELOCK_PUSH.put(key, JSON.stringify(rec));
        return jsonRes({ ok: true });
      } catch (err) {
        return jsonRes({ error: String(err) }, 500);
      }
    }

    if (request.method === "POST" && url.pathname === "/unsubscribe") {
      try {
        const body = await request.json();
        if (body?.deviceId) {
          const key = "dev:" + String(body.deviceId).replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 64);
          await env.ROSELOCK_PUSH.delete(key);
        }
        return jsonRes({ ok: true });
      } catch (err) {
        return jsonRes({ error: String(err) }, 500);
      }
    }

    if (request.method === "POST" && url.pathname === "/test") {
      try {
        const body = await request.json();
        if (!body?.subscription?.endpoint) return jsonRes({ error: "Missing subscription" }, 400);
        const st = await sendWebPush(body.subscription, {
          title: "RoseLock ♡ Notifikasi Aktif!",
          body: "Berhasil! Pengingat obat, pet, air minum & konser bakal muncul di Lock Screen kamu ♡",
          tag: "roselock-test-" + Date.now(),
          url: "./"
        }, env);
        return jsonRes({ ok: st >= 200 && st < 300, status: st }, st >= 200 && st < 300 ? 200 : 502);
      } catch (err) {
        return jsonRes({ error: String(err) }, 500);
      }
    }

    return jsonRes({ error: "Not found" }, 404);
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(processScheduledReminders(env));
  }
};

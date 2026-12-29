// Generate P-256 VAPID keypair for RoseLock Push Worker (Node 18+)
import { webcrypto } from "node:crypto";

const { subtle } = webcrypto;
const b64u = (buf) => Buffer.from(buf).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");

const kp = await subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
const pubRaw = new Uint8Array(await subtle.exportKey("raw", kp.publicKey));
const privJwk = await subtle.exportKey("jwk", kp.privateKey);

console.log("=== RoseLock VAPID Keys (Simpan sebagai Secret di Cloudflare Worker) ===");
console.log("VAPID_PUBLIC_KEY=" + b64u(pubRaw));
console.log("VAPID_PRIVATE_KEY=" + privJwk.d);

'use strict';
// Runs the Blood Warriors WhatsApp bot on an ordinary WhatsApp number, linked by QR code
// like WhatsApp Web. The conversation itself stays in backend/whatsapp_bot.py:
//
//   phone -> this bridge -> POST {BACKEND_URL}/whatsapp/personal -> bot
//   bot   -> POST this bridge /send                             -> phone
//
// To keep the number safe, the bridge only replies: it never writes to someone who has not
// messaged it first, and with WHATSAPP_ALLOWED set it ignores everyone else.

const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const path = require('path');
const qrcode = require('qrcode-terminal');
const { Client, LocalAuth, MessageMedia, Poll } = require('whatsapp-web.js');
const { asMenu, tidy, locationMenu, mapsCoordinates, shortMapsLink } = require('./format');

// Images the bot can send. welcome.png is made by make-welcome.js from assets/welcome-card.html.
const IMAGES = {};
try {
  IMAGES.welcome = MessageMedia.fromFilePath(path.join(__dirname, 'assets', 'welcome.png'));
} catch (_) {
  console.error('assets/welcome.png is missing: the first message goes out as text only.');
}

const ROOT = path.resolve(__dirname, '..');
loadEnv(path.join(ROOT, 'backend', '.env'));

const SECRET = process.env.WHATSAPP_BRIDGE_SECRET || '';
const PORT = Number(process.env.WHATSAPP_BRIDGE_PORT || 3001);
const BACKEND_URL = (process.env.BACKEND_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const ALLOWED = new Set((process.env.WHATSAPP_ALLOWED || '').split(',').map(digits).filter(Boolean));
const CHATS_FILE = path.join(ROOT, 'data', 'whatsapp_personal_chats.json');
const MEDIA_TTL_MS = 10 * 60 * 1000;
const MAX_MEDIA = 50;
const MAX_BODY = 64 * 1024;

if (SECRET.length < 16) {
  console.error('Set WHATSAPP_BRIDGE_SECRET (at least 16 characters) in backend/.env first.');
  process.exit(1);
}

// Phone number (digits only) -> WhatsApp chat id, for everyone who has messaged the bot.
const chats = readJson(CHATS_FILE, {});
const media = new Map(); // id -> {data: Buffer, type, at}
const polls = new Map(); // phone -> {id}: the one open menu poll whose tap still counts
let ready = false;
let sending = Promise.resolve(); // sends go out one at a time, in order

// With WHATSAPP_BOT_NUMBER set, link by typing a code on the phone instead of scanning a QR code.
const BOT_NUMBER = digits(process.env.WHATSAPP_BOT_NUMBER);

const client = new Client({
  authStrategy: new LocalAuth({ dataPath: path.join(__dirname, '.wwebjs_auth') }),
  puppeteer: { headless: true, args: ['--no-sandbox', '--disable-setuid-sandbox'] },
  ...(BOT_NUMBER ? { pairWithPhoneNumber: { phoneNumber: BOT_NUMBER, showNotification: true } } : {}),
});

client.on('qr', qr => {
  if (BOT_NUMBER) return; // linking by code instead
  console.log('\nOn the bot phone open WhatsApp > Settings > Linked devices > Link a device, and scan:\n');
  qrcode.generate(qr, { small: true });
});
client.on('code', code => {
  console.log(`\nOn the bot phone open WhatsApp > Settings > Linked devices > Link a device >` +
    ` "Link with phone number instead", and type this code:\n\n    ${code}\n`);
});
client.on('authenticated', () => {
  console.log('Linked. Loading chats...');
  watchConnection();
});
client.on('auth_failure', m => console.error('Login failed:', m, '- delete whatsapp-personal/.wwebjs_auth and scan again.'));
client.on('loading_screen', percent => console.log(`Loading WhatsApp: ${percent}%`));
// Errors inside whatsapp-web.js's own startup are otherwise silent.
process.on('unhandledRejection', e => console.error('WhatsApp startup error:', e && e.stack ? e.stack.split('\n').slice(0, 4).join(' | ') : e));
client.on('ready', () => goLive());

function goLive(how = '') {
  if (ready) return;
  ready = true;
  console.log(`Bot is live${how}. Backend: ${BACKEND_URL}. ` +
    (ALLOWED.size ? `Answering only: ${[...ALLOWED].join(', ')}` : 'Answering anyone who writes first.'));
}

// When 'ready' is skipped, whatsapp-web.js also stopped before hooking up incoming messages,
// so the bot could send but never hear anything. Do those last startup steps here (the same
// ones the library runs just before 'ready'), logging whichever one fails.
async function finishStartup() {
  const lib = path.join(require.resolve('whatsapp-web.js'), '..', 'src');
  const page = client.pupPage;
  try {
    const injected = await page.evaluate(() => typeof window.WWebJS !== 'undefined');
    if (!injected) await page.evaluate(require(path.join(lib, 'util', 'Injected', 'Utils')).LoadUtils);
  } catch (e) {
    console.error('Could not load WhatsApp helpers:', e.message);
  }
  try {
    const ClientInfo = require(path.join(lib, 'structures', 'ClientInfo'));
    client.info = new ClientInfo(client, await page.evaluate(() => {
      const me = window.require('WAWebUserPrefsMeUser');
      return { ...window.require('WAWebConnModel').Conn.serialize(), wid: me.getMaybeMePnUser() || me.getMaybeMeLidUser() };
    }));
  } catch (e) {
    console.error('Could not read the linked account (not needed to reply):', e.message);
  }
  try {
    const InterfaceController = require(path.join(lib, 'util', 'InterfaceController'));
    client.interface = new InterfaceController(client);
    await client.attachEventListeners();
    console.log('Incoming messages hooked up.');
  } catch (e) {
    console.error('Could not hook up incoming messages:', e.message);
  }
}

// After some WhatsApp Web updates the 'ready' event never fires although the connection
// works. Check the connection every 5 seconds and go live once WhatsApp says CONNECTED.
let watching = null;
function watchConnection() {
  if (watching) return;
  let checks = 0;
  watching = setInterval(async () => {
    if (ready) { clearInterval(watching); watching = null; return; }
    checks += 1;
    try {
      const state = await client.getState();
      if (state === 'CONNECTED') {
        await finishStartup();
        return goLive(' (connected; WhatsApp skipped its ready signal)');
      }
      if (checks % 6 === 0) console.log(`Still waiting for WhatsApp (state: ${state || 'starting'})...`);
    } catch (_) { /* the page is still loading */ }
  }, 5000);
}
client.on('disconnected', reason => {
  ready = false;
  console.error('WhatsApp logged out:', reason, '- restart the bridge to link again.');
});

client.on('message', async msg => {
  try {
    if (msg.fromMe || msg.isStatus || msg.from === 'status@broadcast' || msg.from.endsWith('@g.us')) return;
    const phone = await allowedPhone(msg.from, msg.type);
    if (!phone) return;

    const item = {
      sender: `whatsapp:+${phone}`, text: '', media_id: '', media_type: '',
      latitude: '', longitude: '', message_id: msg.id._serialized,
    };
    if (msg.type === 'chat') {
      // A pasted map link counts as a shared location.
      const place = await placeInLink(msg.body);
      if (place) {
        item.latitude = String(place.lat);
        item.longitude = String(place.lng);
      } else {
        item.text = msg.body;
      }
    } else if (msg.type === 'location' && msg.location) {
      item.latitude = String(msg.location.latitude);
      item.longitude = String(msg.location.longitude);
    } else if (['image', 'document', 'audio', 'ptt'].includes(msg.type) && msg.hasMedia) {
      const file = await msg.downloadMedia();
      if (!file) return;
      item.text = msg.body || ''; // the caption
      item.media_type = file.mimetype.split(';')[0].trim(); // "audio/ogg; codecs=opus" -> "audio/ogg"
      item.media_id = keepMedia(Buffer.from(file.data, 'base64'), item.media_type);
    } else {
      return; // stickers, reactions, contacts, calls: nothing the bot can act on
    }

    if (chats[phone] !== msg.from) {
      chats[phone] = msg.from;
      writeJson(CHATS_FILE, chats);
    }
    polls.delete(phone); // they typed instead of tapping: the open poll no longer counts
    await forward(item);
  } catch (e) {
    // Never log the message itself: it can hold patient details.
    console.error('Could not pass a message on:', e.message);
  }
});

// A tap on a poll option counts as typing that option's number, like Telegram's buttons.
// Only the latest poll counts, and only its first tap: an old or re-tapped poll would
// otherwise be read as the answer to whatever question came next.
client.on('vote_update', async vote => {
  try {
    const choice = vote.selectedOptions && vote.selectedOptions[0];
    if (!choice) return; // a tap that removed their vote
    const phone = await allowedPhone(vote.voter, 'poll vote');
    if (!phone) return;
    const pollId = (vote.parentMessage && vote.parentMessage.id && vote.parentMessage.id._serialized) ||
      (vote.parentMsgKey && vote.parentMsgKey._serialized);
    const open = polls.get(phone);
    if (!open || open.id !== pollId) return;
    polls.delete(phone);
    await forward({
      sender: `whatsapp:+${phone}`, media_id: '', media_type: '',
      // A menu tap means its number; a city tap means the city's name.
      text: open.answers ? open.answers[choice.localId] : String(choice.localId + 1),
      latitude: '', longitude: '', message_id: `vote:${pollId}`,
    });
  } catch (e) {
    console.error('Could not pass a poll vote on:', e.message);
  }
});

async function forward(item) {
  const response = await fetch(`${BACKEND_URL}/whatsapp/personal`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Bridge-Secret': SECRET },
    body: JSON.stringify(item),
  });
  if (!response.ok) console.error('Backend refused a message:', response.status, (await response.text()).slice(0, 200));
}

async function allowedPhone(id, kind) {
  const phone = await phoneOf(id);
  const who = `${mask(phone)} (${String(id).split('@')[1]}, ${kind})`;
  if (!phone) return '';
  if (ALLOWED.size && !ALLOWED.has(phone)) {
    console.log(`Skipped a message from ${who}: not in WHATSAPP_ALLOWED.`);
    return '';
  }
  console.log(`Message from ${who}`);
  return phone;
}

async function phoneOf(id) {
  id = String(id || '');
  if (id.endsWith('@c.us')) return digits(id.split('@')[0]);
  // Newer chats use a hidden id (@lid) instead of the phone number. Ask WhatsApp for the real
  // number first: a @lid contact's "number" can be the hidden id's digits.
  try {
    const [found] = await client.getContactLidAndPhone([id]);
    if (found && found.pn) return digits(found.pn.split('@')[0]);
  } catch (e) {
    console.error('Phone lookup failed:', e.message);
  }
  try {
    const contact = await client.getContactById(id);
    if (contact && contact.number && !id.startsWith(contact.number)) return digits(contact.number);
  } catch (_) { /* give up below */ }
  console.error('Could not find the phone number of a chat; message skipped.');
  return '';
}

function keepMedia(data, type) {
  const now = Date.now();
  for (const [id, m] of media) if (now - m.at > MEDIA_TTL_MS) media.delete(id);
  while (media.size >= MAX_MEDIA) media.delete(media.keys().next().value);
  const id = crypto.randomUUID();
  media.set(id, { data, type, at: now });
  return id;
}

// Coordinates from a pasted Google Maps / OpenStreetMap link, following a short
// maps.app.goo.gl link to the full one (only Google's own map hosts, at most 3 hops).
async function placeInLink(text) {
  const direct = mapsCoordinates(text);
  if (direct) return direct;
  let url = shortMapsLink(text);
  for (let hop = 0; url && hop < 3; hop++) {
    try {
      const response = await fetch(url, { method: 'GET', redirect: 'manual', signal: AbortSignal.timeout(8000) });
      const next = response.headers.get('location');
      if (!next) return null;
      const found = mapsCoordinates(decodeURIComponent(next));
      if (found) return found;
      const host = new URL(next, url).hostname;
      url = /(^|\.)(google\.[a-z.]+|goo\.gl)$/i.test(host) ? new URL(next, url).href : '';
    } catch (e) {
      console.error('Could not open a map link:', e.message);
      return null;
    }
  }
  return null;
}

async function send(to, text, extra = {}) {
  const phone = digits(to);
  const chatId = chats[phone];
  if (!chatId) return [403, 'This person has not messaged the bot, so it will not write to them first.'];
  if (ALLOWED.size && !ALLOWED.has(phone)) return [403, 'This number is not in WHATSAPP_ALLOWED.'];
  const chat = await client.getChatById(chatId);
  await chat.sendStateTyping();
  await sleep(1000 + Math.min(text.length * 15, 2000)); // look like someone typing, not an instant script

  const menu = extra.kind ? locationMenu(extra.kind, extra.lang, text, extra.choices) : asMenu(text);
  if (!menu) {
    await client.sendMessage(chatId, tidy(text));
    return [200, 'sent'];
  }
  const image = menu.image && IMAGES[menu.image];
  if (image) {
    // The welcome card, with the welcome text as its caption.
    await client.sendMessage(chatId, image, { caption: tidy(menu.note || '') });
    await sleep(800);
  } else if (menu.note) {
    await client.sendMessage(chatId, tidy(menu.note));
    await sleep(600);
  }
  const poll = await client.sendMessage(chatId, new Poll(menu.question, menu.options, { allowMultipleAnswers: false }));
  polls.set(phone, { id: poll.id._serialized, answers: menu.answers });
  return [200, 'sent'];
}

// --- small HTTP server the backend talks to (localhost only) ---------------------------------

http.createServer(async (req, res) => {
  const reply = (status, body, type = 'text/plain; charset=utf-8') => {
    res.writeHead(status, { 'Content-Type': type });
    res.end(body);
  };
  try {
    const given = Buffer.from(String(req.headers['x-bridge-secret'] || ''));
    const expected = Buffer.from(SECRET);
    if (given.length !== expected.length || !crypto.timingSafeEqual(given, expected)) return reply(403, 'Wrong secret.');

    const url = new URL(req.url, 'http://localhost');
    if (req.method === 'GET' && url.pathname.startsWith('/media/')) {
      const m = media.get(url.pathname.slice('/media/'.length));
      return m ? reply(200, m.data, m.type) : reply(404, 'Media expired.');
    }
    if (req.method === 'POST' && url.pathname === '/send') {
      if (!ready) return reply(503, 'WhatsApp is not linked yet.');
      const { to, text, kind, lang, choices } = JSON.parse(await readBody(req));
      if (typeof to !== 'string' || typeof text !== 'string' || !text) return reply(400, 'Need "to" and "text".');
      const extra = {};
      if (['ask_location', 'location_unknown'].includes(kind) && Array.isArray(choices) &&
          choices.length >= 2 && choices.length <= 12 && choices.every(c => typeof c === 'string' && c && c.length <= 100)) {
        Object.assign(extra, { kind, lang: String(lang || 'en'), choices });
      }
      const result = sending.then(() => send(to, text, extra));
      sending = result.catch(() => {});
      const [status, body] = await result;
      return reply(status, body);
    }
    reply(404, 'Not found.');
  } catch (e) {
    console.error('Send failed:', e.message);
    reply(500, 'Send failed.');
  }
}).listen(PORT, '127.0.0.1', () => console.log(`Bridge listening on http://127.0.0.1:${PORT}`));

client.initialize().catch(e => {
  console.error('Could not start WhatsApp Web:', e && e.message ? e.message : e);
  console.error('If this keeps happening, WhatsApp Web has changed: raise the whatsapp-web.js version in package.json and run npm install.');
  process.exit(1);
});

// --- helpers ----------------------------------------------------------------------------------

function mask(phone) {
  return phone ? `…${phone.slice(-4)}` : 'unknown number';
}

function digits(value) {
  return String(value || '').replace(/^whatsapp:/, '').replace(/\D/g, '');
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let body = '';
    req.on('data', chunk => {
      body += chunk;
      if (body.length > MAX_BODY) reject(new Error('Body too large'));
    });
    req.on('end', () => resolve(body));
    req.on('error', reject);
  });
}

function readJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch (_) { return fallback; }
}

function writeJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(value, null, 2));
}

function loadEnv(file) {
  let text;
  try { text = fs.readFileSync(file, 'utf8'); } catch (_) { return; }
  for (const line of text.split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$/);
    if (!m || process.env[m[1]] !== undefined) continue;
    process.env[m[1]] = m[2].replace(/\s+#.*$/, '').replace(/^(['"])(.*)\1$/, '$2');
  }
}

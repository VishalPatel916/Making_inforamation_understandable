'use strict';
// How the bot's messages look on WhatsApp. The bot (backend/whatsapp_bot.py) writes plain text
// with numbered choices; this turns those choices into tap-to-choose polls, like the Telegram
// bot's buttons, and tidies the rest.

const OPTION_LINE = /^\s*(\d{1,2})[.)]\s+(.+?)\s*$/;
const WORDS = {
  en: { hint: '_Tap an option below, or type its number._', choose: 'Choose one' },
  hi: { hint: '_नीचे किसी विकल्प पर टैप करें, या उसका नंबर लिखें।_', choose: 'एक विकल्प चुनें' },
  te: { hint: '_కింద ఒక ఎంపికను నొక్కండి, లేదా దాని నంబర్ టైప్ చేయండి._', choose: 'ఒకటి ఎంచుకోండి' },
};

function languageOf(text) {
  if (/[\u0C00-\u0C7F]/.test(text)) return 'te';
  if (/[\u0900-\u097F]/.test(text)) return 'hi';
  return 'en';
}

// "Who are you?\n1. I am a patient\n2. I am a donor\n\nType *menu*..." becomes
// {question: "Who are you?", options: ["I am a patient", "I am a donor"], note: "Type *menu*..."}.
// Returns null when the message has no proper menu. The numbers must run 1, 2, 3..., so a tap
// on option N means exactly the same as typing N.
function asMenu(text) {
  text = noEmoji(text);
  const lines = text.split('\n');
  const optionAt = [];
  const options = [];
  lines.forEach((line, i) => {
    const m = line.match(OPTION_LINE);
    if (m && Number(m[1]) === options.length + 1) {
      optionAt.push(i);
      options.push(plain(m[2]).slice(0, 100));
    }
  });
  if (options.length < 2 || options.length > 12 || new Set(options).size !== options.length) return null;
  if (options.join('|') === LANGUAGES.join('|')) return languageMenu(lines, optionAt, options);

  // The question is the last line before the first option that asks something ("Is this
  // right?", "Are you:"). Summary lines and bullets in between stay in the note.
  const words = WORDS[languageOf(text)];
  let q = optionAt[0] - 1;
  while (q >= 0 && !/[?:？]\s*$/.test(lines[q])) q--;
  let question = q >= 0 ? plain(lines[q]) : '';
  if (!question || question.length > 250) {
    question = words.choose;
    q = -1; // keep that line in the note instead
  }
  const note = lines
    .filter((_, i) => i !== q && !optionAt.includes(i))
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
  return { question, options, note: note ? `${tidy(note)}\n\n${words.hint}` : '' };
}

// The first message: a welcome in all three languages, then a poll to pick one.
const LANGUAGES = ['English', 'हिंदी', 'తెలుగు'];

function languageMenu(lines, optionAt, options) {
  const welcome = lines
    .filter((l, i) => l.trim() && !optionAt.includes(i))
    .map(l => l.split(/(?<=[.।])\s+/)[0].trim()) // "Welcome to Blood Warriors." without "Choose your language:"
    .join('\n');
  return {
    question: 'Choose your language / भाषा चुनें / భాష ఎంచుకోండి',
    options,
    note: welcome.replace('Welcome to Blood Warriors', 'Welcome to *Blood Warriors*'),
    image: 'welcome', // assets/welcome.png goes first, with the welcome as its caption
  };
}

// How every text message is cleaned up before it goes out:
// - no emojis (the bot's texts and the shared action card use a few)
// - summaries become cards: a bold heading, then "Label: *value*" lines behind a quote bar
// - the action card's ━━━ rules are dropped and its body sits behind a quote bar
// - a new request for volunteers gets a bold title and a quoted body
// - remaining dashes become real bullets, and no runs of blank lines
function tidy(text) {
  let lines = noEmoji(text).split('\n');
  lines = actionCard(lines);
  lines = volunteerRequest(lines);
  return lines
    .map((line, i) => {
      // "I understood:" right above a summary becomes its bold heading.
      if (/:\s*$/.test(line) && !line.includes('*') && SUMMARY_LINE.test(lines[i + 1] || '')) return `*${line.trim()}*`;
      return cardLine(line);
    })
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

const SUMMARY_LINE = /^\s*[-•]\s+([^:*\n]{1,40}):\s+(\S.*?)\s*$/;
const RULE_LINE = /^\s*[━─]{5,}\s*$/;

function cardLine(line) {
  const m = line.match(SUMMARY_LINE);
  if (m) return `> ${m[1]}: ${m[2].includes('*') ? m[2] : `*${m[2]}*`}`;
  return line.replace(/^(\s*)- /, '$1• ');
}

const quote = l => (l.trim() && !l.startsWith('> ') ? `> ${l.trim()}` : l);

// The shared action card draws its body between two ━━━ rules; WhatsApp shows a quote bar better.
function actionCard(lines) {
  const rules = lines.map((l, i) => (RULE_LINE.test(l) ? i : -1)).filter(i => i >= 0);
  if (rules.length < 2) return lines;
  const [from, to] = rules;
  return lines
    .map((l, i) => (i > from && i < to ? quote(l) : l))
    .map((l, i) => (i === to ? '' : l)) // the closing rule becomes a blank line after the card
    .filter((_, i) => i !== from);
}

// "New blood request P1" for volunteers: bold title, quoted details, then the reply line.
function volunteerRequest(lines) {
  if (!/^New blood request\b/i.test(lines[0] || '')) return lines;
  let body = true;
  return lines.map((l, i) => {
    if (i === 0) return `*${l.trim()}*`;
    if (!l.trim()) body = false;
    return body ? quote(l) : l.replace(/\b(APPROVE|REJECT) (P\d+)\b/g, '*$1 $2*');
  });
}

// Emoji (with skin tones, flags, keycaps and joined sequences), then the spaces they leave.
// Plain joiners are kept: Hindi and Telugu words use them.
const EMOJI = /(?:\p{Extended_Pictographic}|\p{Regional_Indicator})(?:\uFE0F|\u20E3|\p{Emoji_Modifier}|\u200D(?:\p{Extended_Pictographic}))*\uFE0F?/gu;

function noEmoji(text) {
  return text
    .replace(EMOJI, m => (/^[©®™‼⁉]/.test(m) ? m : '')) // these count as pictographs but are text here
    .split('\n')
    .map(l => l.replace(/ {2,}/g, ' ').trim())
    .join('\n');
}

// Poll questions and options show plain text, so drop the *bold* and _italic_ markers.
function plain(text) {
  return noEmoji(text).replace(/[*_~]/g, '').trim();
}

// --- sharing a location -----------------------------------------------------------------

const LOCATION = {
  en: {
    help: '*Share your location*\n' +
      '1) Tap the attach button (the paperclip, or + on iPhone)\n' +
      '2) Choose *Location*\n' +
      '3) Tap *Send your current location*\n\n' +
      'You can also paste a Google Maps link, or type your city or pincode.',
    question: 'Or tap your city',
  },
  hi: {
    help: '*अपनी लोकेशन भेजें*\n' +
      '1) अटैच बटन दबाएँ (पेपरक्लिप, या iPhone पर +)\n' +
      '2) *Location* चुनें\n' +
      '3) *Send your current location* दबाएँ\n\n' +
      'आप Google Maps का लिंक भी भेज सकते हैं, या अपना शहर या पिनकोड लिख सकते हैं।',
    question: 'या अपना शहर चुनें',
  },
  te: {
    help: '*మీ లొకేషన్ పంపండి*\n' +
      '1) అటాచ్ బటన్ నొక్కండి (పేపర్‌క్లిప్, లేదా iPhoneలో +)\n' +
      '2) *Location* ఎంచుకోండి\n' +
      '3) *Send your current location* నొక్కండి\n\n' +
      'Google Maps లింక్ కూడా పంపవచ్చు, లేదా మీ నగరం లేదా పిన్‌కోడ్ టైప్ చేయండి.',
    question: 'లేదా మీ నగరాన్ని ఎంచుకోండి',
  },
};

// The bot asking where someone is: clear steps, then a poll of cities. A tap on a city
// counts as typing that city's name. After a failed try, the bot's own "could not find
// that place" comes first.
function locationMenu(kind, lang, text, cities) {
  const words = LOCATION[lang] || LOCATION.en;
  const note = kind === 'location_unknown'
    ? `${tidy(text.split('\n')[0])}\n\n${words.help}`
    : words.help;
  return { question: words.question, options: cities.map(plain), note, answers: cities };
}

// Coordinates in a pasted map link: Google Maps (?q=, ?query=, @lat,lng, !3d..!4d..),
// OpenStreetMap (mlat/mlon) or a geo: link. Returns null when there are none.
function mapsCoordinates(text) {
  const n = '(-?\\d{1,2}(?:\\.\\d+)?)';
  const m = '(-?\\d{1,3}(?:\\.\\d+)?)';
  const patterns = [
    new RegExp(`[?&](?:q|query|ll|center|destination)=(?:loc:)?${n}(?:,|%2C)\\s*(?:\\+)?${m}`, 'i'),
    new RegExp(`@${n},${m}`),
    new RegExp(`!3d${n}!4d${m}`),
    new RegExp(`mlat=${n}&mlon=${m}`, 'i'),
    new RegExp(`geo:${n},${m}`, 'i'),
  ];
  for (const p of patterns) {
    const found = text.match(p);
    if (!found) continue;
    const lat = Number(found[1]);
    const lng = Number(found[2]);
    if (Math.abs(lat) <= 90 && Math.abs(lng) <= 180 && !(lat === 0 && lng === 0)) return { lat, lng };
  }
  return null;
}

// Short share links (maps.app.goo.gl/...) hide the coordinates behind a redirect.
const SHORT_MAPS_LINK = /https:\/\/(?:maps\.app\.goo\.gl|goo\.gl\/maps)\/[A-Za-z0-9_-]+(?:\?[^\s]*)?/i;

function shortMapsLink(text) {
  const found = text.match(SHORT_MAPS_LINK);
  return found ? found[0] : '';
}

module.exports = { asMenu, tidy, locationMenu, mapsCoordinates, shortMapsLink };

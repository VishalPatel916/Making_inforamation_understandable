'use strict';
// Run with: node --test whatsapp-personal/format.test.js
const test = require('node:test');
const assert = require('node:assert');
const { asMenu, tidy } = require('./format');

test('a numbered menu becomes a poll with the asking line as its question', () => {
  const m = asMenu('Who are you?\n1. I am a patient\n2. I am a donor\n\nType *menu* to come back here.');
  assert.strictEqual(m.question, 'Who are you?');
  assert.deepStrictEqual(m.options, ['I am a patient', 'I am a donor']);
  assert.match(m.note, /^Type \*menu\* to come back here\.\n\n_Tap/);
});

test('summary lines and bullets stay in the note, not the question', () => {
  const m = asMenu('Is all of this true for you?\n- Age 18 to 65\n- Weight at least 45 kg\n\n1. Yes\n2. No or not sure');
  assert.strictEqual(m.question, 'Is all of this true for you?');
  assert.match(m.note, /^• Age 18 to 65\n• Weight at least 45 kg/);
});

test('no asking line: a neutral question in the same language', () => {
  assert.strictEqual(asMenu('Welcome back, Asha.\n1. Update\n2. Ask').question, 'Choose one');
  assert.strictEqual(asMenu('फिर से स्वागत है।\n1. बदलें\n2. पूछें').question, 'एक विकल्प चुनें');
});

test('not a menu: one option, numbers out of order, or repeated options', () => {
  assert.strictEqual(asMenu('Which number?\n1. Use this WhatsApp number\nOr send a 10-digit number.'), null);
  assert.strictEqual(asMenu('Pick:\n2. A\n3. B'), null);
  assert.strictEqual(asMenu('Pick:\n1. A\n2. A'), null);
  assert.strictEqual(asMenu('Thank you. Your reference is *P1*.'), null);
});

test('poll text drops WhatsApp formatting marks', () => {
  assert.deepStrictEqual(asMenu('Pick *one*:\n1. *Yes*\n2. _No_').options, ['Yes', 'No']);
});

test('tidy turns dashes into bullets and squeezes blank lines', () => {
  assert.strictEqual(tidy('A:\n- one\n- two\n\n\n\nB'), 'A:\n• one\n• two\n\nB');
});

test('emojis are removed, Hindi and Telugu letters are kept', () => {
  assert.strictEqual(tidy('🩸 *URGENT* 🩸\n⚠️ Note\n👍🏽 ok'), '*URGENT*\nNote\nok');
  assert.strictEqual(tidy('🙏 బ్లడ్ వారియర్స్‌కు స్వాగతం'), 'బ్లడ్ వారియర్స్‌కు స్వాగతం');
});

test('the language menu becomes a language poll with all three options', () => {
  const m = asMenu('🙏 Welcome to Blood Warriors. Choose your language:\n🙏 ब्लड वॉरियर्स में स्वागत है। अपनी भाषा चुनें:\n\n1. English\n2. हिंदी\n3. తెలుగు');
  assert.deepStrictEqual(m.options, ['English', 'हिंदी', 'తెలుగు']);
});

test('map links give coordinates; plain numbers do not', () => {
  const { mapsCoordinates, shortMapsLink } = require('./format');
  assert.deepStrictEqual(mapsCoordinates('https://maps.google.com/?q=17.4486,78.3908'), { lat: 17.4486, lng: 78.3908 });
  assert.deepStrictEqual(mapsCoordinates('see https://www.google.com/maps/place/Apollo/@17.41,78.41,15z'), { lat: 17.41, lng: 78.41 });
  assert.deepStrictEqual(mapsCoordinates('geo:12.97,77.59'), { lat: 12.97, lng: 77.59 });
  assert.strictEqual(mapsCoordinates('I need 2 units, call 98765 43210'), null);
  assert.strictEqual(shortMapsLink('here https://maps.app.goo.gl/AbC123 thanks'), 'https://maps.app.goo.gl/AbC123');
  assert.strictEqual(shortMapsLink('https://evil.example/maps.app.goo.gl/x'), '');
});

test('the location question: steps in the right language, then a city poll', () => {
  const { locationMenu } = require('./format');
  const m = locationMenu('ask_location', 'te', 'ignored', ['Hyderabad', 'Delhi']);
  assert.match(m.note, /^\*మీ లొకేషన్ పంపండి\*/);
  assert.deepStrictEqual(m.answers, ['Hyderabad', 'Delhi']);
  const again = locationMenu('location_unknown', 'en', 'I could not find that place. Please send your location.', ['A', 'B']);
  assert.match(again.note, /^I could not find that place\. Please send your location\.\n\n\*Share your location\*/);
});

test('first message: the welcome card image with a bold welcome caption', () => {
  const m = asMenu('🙏 Welcome to Blood Warriors. Choose your language:\n🙏 ब्लड वॉरियर्स में स्वागत है। अपनी भाषा चुनें:\n\n1. English\n2. हिंदी\n3. తెలుగు');
  assert.strictEqual(m.image, 'welcome');
  assert.strictEqual(m.note, 'Welcome to *Blood Warriors*.\nब्लड वॉरियर्स में स्वागत है।');
});

test('summaries and the action card sit behind a quote bar', () => {
  assert.strictEqual(tidy('I understood:\n- Blood group: B+\n- Units: 2'), '*I understood:*\n> Blood group: *B+*\n> Units: *2*');
  assert.strictEqual(tidy('*URGENT*\n━━━━━━━\n*Group:* B+\n━━━━━━━\nStatus: READY'), '*URGENT*\n> *Group:* B+\n\nStatus: READY');
});

test('a new request for volunteers: bold title, quoted details, bold reply commands', () => {
  assert.strictEqual(tidy('🩸 New blood request P1\nB+, 2 unit(s)\nApollo\n\nReply APPROVE P1 or REJECT P1'),
    '*New blood request P1*\n> B+, 2 unit(s)\n> Apollo\n\nReply *APPROVE P1* or *REJECT P1*');
});

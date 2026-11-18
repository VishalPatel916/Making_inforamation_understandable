'use strict';
// Renders assets/welcome-card.html into assets/welcome.png (1080 x 1080), the image the
// WhatsApp bot sends before its first question. Run after changing the card:
//   node whatsapp-personal/make-welcome.js
const path = require('path');
const puppeteer = require('puppeteer');

(async () => {
  const dir = path.join(__dirname, 'assets');
  const browser = await puppeteer.launch({ headless: true, args: ['--no-sandbox'] });
  const page = await browser.newPage();
  await page.setViewport({ width: 1080, height: 1080 });
  await page.goto(`file://${path.join(dir, 'welcome-card.html')}`, { waitUntil: 'networkidle0' });
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: path.join(dir, 'welcome.png') });
  await browser.close();
  console.log('Saved', path.join(dir, 'welcome.png'));
})();

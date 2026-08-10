// Optional dev check of the masthead: the brand mark, the dashboard link and
// the data light. Adapts to what the page claims to be, so it passes on both a
// live report and the sample one.
//
//   node check_view_header.js /tmp/journey.html
//
// Needs jsdom (`npm install jsdom`).
const { JSDOM, VirtualConsole } = require('jsdom');
const fs = require('fs');
const errs = [];
const vc = new VirtualConsole().on('jsdomError', e => errs.push(e.message));
const dom = new JSDOM(fs.readFileSync(process.argv[2], 'utf8'),
  { runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc });
const d = dom.window.document;
let pass = 0, fail = 0;
const ok = (n, c, det) => { c ? pass++ : fail++; console.log((c?'  PASS  ':'  FAIL  ')+n+(det?'  ['+det+']':'')); };
setTimeout(() => {
  ok('header is inside the container', !!d.querySelector('.topbar > .wrap'));
  ok('brand mark is A2', d.querySelector('.mark').textContent.trim() === 'A²',
     JSON.stringify(d.querySelector('.mark').textContent));
  const btn = d.querySelector('.hactions .savebtn');
  const link = d.querySelector('.hactions .dashlink');
  ok('save button and link share a row', !!btn && !!link);
  ok('the button comes first', btn.compareDocumentPosition(link) & 4);
  ok('actions sit under the title, left', d.querySelector('.bcol > .hactions') !== null);
  ok('link goes to this publisher', /^https:\/\/dash\.parsely\.com\/[^/]+\/$/.test(link.href), link.href);
  const light = d.querySelector('#dataLight');
  const sample = /"sample":\s*true/.test(fs.readFileSync(process.argv[2], 'utf8'));
  ok('light rendered', /^light (ok|warn|sample)$/.test(light.className), light.className);
  ok('light has a dot', !!light.querySelector('.dot'));
  if (sample) {
    ok('sample report says so', /sample data/i.test(light.textContent),
       light.textContent.trim());
    ok('and claims nothing about freshness', !/built /i.test(light.textContent));
  } else {
    ok('live report says live', /live data/i.test(light.textContent),
       light.textContent.trim());
    ok('with the last day of data', /through \d/i.test(light.textContent));
    ok('and how old the build is', /built .*(ago|now)/i.test(light.textContent));
  }
  console.log('\n--- JS errors: ' + (errs.length ? errs.join(' | ') : 'none'));
  console.log('--- ' + pass + ' pass, ' + fail + ' fail');
  process.exit(fail ? 1 : 0);
}, 500);

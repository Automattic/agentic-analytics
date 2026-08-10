// Optional dev check: the question box is really a pipe to the command line.
//
// Needs a running server, because the point of the box is that something is
// behind it. Start one, then:
//
//   node check_chat.js http://127.0.0.1:PORT/?t=TOKEN
//
// Needs jsdom (`npm install jsdom`).
//
// Run it with CLAUDE_BIN pointing at a stub that echoes the prompt it was
// given and there is no cost and no waiting, and the two things this code
// owns become checkable: the question arrives untouched, and whatever comes
// back is rendered. What the agent then says is the agent's business.
//
// jsdom has no fetch; browsers do. The shim below is test scaffolding, not a
// gap in the page.
const { JSDOM, VirtualConsole } = require('jsdom');

const url = process.argv[2];
if (!url) { console.error('usage: node check_chat.js <served url with token>'); process.exit(2); }
const BASE = new URL(url).origin;

let pass = 0, fail = 0;
const ok = (name, cond, detail) => {
  cond ? pass++ : fail++;
  console.log((cond ? '  PASS  ' : '  FAIL  ') + name + (detail ? '  [' + detail + ']' : ''));
};

const errs = [];
const vc = new VirtualConsole().on('jsdomError', e => errs.push(e.message));

JSDOM.fromURL(url, { runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc })
  .then(async dom => {
    const w = dom.window, d = w.document;
    w.fetch = (u, o) => fetch(new URL(u, BASE).toString(), o);
    await new Promise(r => setTimeout(r, 400));

    const input = d.getElementById('chatInput');
    const send  = d.getElementById('chatSend');
    const out   = d.getElementById('chatAnswer');
    const q = s => d.querySelectorAll(s);
    const ask = async question => {
      input.value = question;
      send.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
      await new Promise(r => setTimeout(r, 4000));
      return out.textContent.replace(/\s+/g, ' ');
    };

    console.log('served page');
    ok('the box is usable', !input.readOnly && !send.disabled);
    ok('suggestions are offered', q('#chatChips .chip').length > 0,
       q('#chatChips .chip').length + ' chips');

    console.log('\na question goes through');
    const asked = 'which pages lose the most visits?';
    let text = await ask(asked);
    ok('the question is shown back', q('#chatAnswer .a-q').length === 1);
    ok('an answer came back', q('#chatAnswer .a-md').length === 1, text.slice(0, 90));
    // The stub echoes its prompt, so this asserts the pipe adds nothing.
    ok('and it reached the CLI verbatim', text.indexOf(asked) !== -1,
       text.slice(0, 120));
    ok('with the time it took', q('#chatAnswer .a-meta').length === 1);

    console.log('\nmarkdown from the CLI is rendered, not dumped');
    text = await ask('table please');
    ok('tables become tables', q('#chatAnswer .a-tbl tbody tr').length > 0,
       q('#chatAnswer .a-tbl tbody tr').length + ' rows');
    ok('lists become lists', q('#chatAnswer .a-md li').length > 0);
    ok('nothing shows raw pipes or asterisks', !/\|\s*---|\*\*/.test(text));

    console.log('\nsuggestions');
    q('#chatChips .chip')[0].dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
    await new Promise(r => setTimeout(r, 4000));
    ok('a suggestion asks it too', q('#chatAnswer .a-md, #chatAnswer .a-err').length > 0);

    console.log('\n--- JS errors: ' + (errs.length ? errs.join(' | ') : 'none'));
    console.log('--- ' + pass + ' pass, ' + fail + ' fail');
    process.exit(fail ? 1 : 0);
  })
  .catch(e => {
    console.error('Could not load the page: ' + e.message);
    console.error('Is the server still running? Start it with serve.py and pass the URL it prints.');
    process.exit(1);
  });

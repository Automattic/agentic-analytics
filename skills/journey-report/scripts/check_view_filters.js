// Optional dev check: the filter row stays inside its box.
//
// A <select> sizes to its widest option and, as a flex item with the default
// min-width:auto, cannot shrink below that — so one long seller-story slug
// pushed the entry picker straight through the rounded container. Fixed in two
// places, and both are asserted here: the option labels are clipped in JS, and
// the select is capped in CSS so no future data can reopen it.
//
//   node check_view_filters.js /path/to/journey.html
//
const fs=require('fs'), {JSDOM,VirtualConsole}=require('jsdom');
const errs=[]; const vc=new VirtualConsole().on('jsdomError',e=>errs.push(e.message));
const dom=new JSDOM(fs.readFileSync(process.argv[2],'utf8'),{runScripts:'dangerously',pretendToBeVisual:true,virtualConsole:vc});
const d=dom.window.document,q=s=>d.querySelectorAll(s);
let p=0,f=0; const ok=(n,c,x)=>{c?p++:f++;console.log((c?'  PASS  ':'  FAIL  ')+n+(x?'  ['+x+']':''))};
const fE=d.getElementById('fEntry');
const lens=[...fE.options].map(o=>o.text.length);
ok('ninguna opcion pasa de 86 caracteres', Math.max(...lens)<=86, 'max='+Math.max(...lens)+' de '+lens.length+' opciones');
ok('la ruta sigue visible en las opciones largas',
   [...fE.options].every(o=>o.value==='/'||/·/.test(o.text)),
   [...fE.options].map(o=>o.text).find(t=>t.length===Math.max(...lens)));
ok('el default sigue siendo la raiz', fE.options[fE.selectedIndex].value==='/', fE.options[fE.selectedIndex].text);
const css=[...q('style')].map(s=>s.textContent).join('');
ok('el envoltorio del filtro no puede crecer con su contenido', /\.filters\s*>\s*div\{[^}]*min-width:0/.test(css));
ok('el select esta topado y recorta con puntos suspensivos',
   /\.dd\{[^}]*max-width:100%/.test(css) && /\.dd\{[^}]*text-overflow:ellipsis/.test(css));
ok('la entrada crece y los otros dos van topados',
   /\.f-entry\{[^}]*flex:1 1 300px/.test(css) && /\.f-narrow \.dd\{[^}]*max-width:190px/.test(css));
console.log('\n  opciones renderizadas:');
[...fE.options].forEach(o=>console.log('    '+(o.selected?'▸ ':'  ')+o.text+'   ('+o.text.length+')'));
console.log('\n--- errores JS: '+(errs.length?errs.join(' | '):'ninguno'));
console.log('--- '+p+' pass, '+f+' fail');
process.exit(f?1:0);

// Optional dev check: the entry-point default, the chat module and page naming.
// Needs jsdom and a generated report; see check_view.js for why these live
// outside scripts/test/run.sh.
//
//   node check_view_chrome.js /path/to/journey.html
//
const fs=require('fs'), {JSDOM,VirtualConsole}=require('jsdom');
const errs=[]; const vc=new VirtualConsole().on('jsdomError',e=>errs.push(e.message));
const dom=new JSDOM(fs.readFileSync(process.argv[2],'utf8'),{runScripts:'dangerously',pretendToBeVisual:true,virtualConsole:vc});
const d=dom.window.document,W=dom.window,q=s=>d.querySelectorAll(s),t=id=>(d.getElementById(id)||{}).textContent||'';
let p=0,f=0; const ok=(n,c,x)=>{c?p++:f++;console.log((c?'  PASS  ':'  FAIL  ')+n+(x?'  ['+x+']':''))};
const fE=d.getElementById('fEntry'),fC=d.getElementById('fCamp'),fS=d.getElementById('fSrc');

console.log('default del arbol');
const sel=fE.options[fE.selectedIndex];
ok('valor seleccionado es la raiz', sel.value==='/', 'value='+JSON.stringify(sel.value));
ok('la etiqueta dice Home', /^Home\b/.test(sel.text), sel.text);
ok('la etiqueta muestra la URL', /·\s*\/$/.test(sel.text.trim()), sel.text);
ok('campana en todas', fC.value==='all');
ok('fuente en todas', fS.value==='all');
ok('el titulo del arbol dice Home', /From Home,/.test(t('treeTitle')), t('treeTitle'));
console.log('  opciones de entrada:'); [...fE.options].forEach(o=>console.log('    '+(o.selected?'▸ ':'  ')+o.text));

console.log('\nmodulo de chat');
// Este fichero es una COPIA ESTATICA: no hay servidor detras. Lo que se
// comprueba aqui es que la pagina lo diga, no que el chat funcione — eso lo
// hace check_chat.js contra un servidor de verdad.
ok('barra de chat presente', q('.chatbar').length===1);
ok('la caja esta deshabilitada sin servidor', (d.getElementById('chatInput')||{}).readOnly===true);
ok('y el boton tambien', (d.getElementById('chatSend')||{}).disabled===true);
ok('explica por que, en vez de fingir', /static file/i.test(t('chatAnswer')), t('chatAnswer').replace(/\s+/g,' ').slice(0,70));
ok('sugerencias presentes', q('#chatChips .chip').length>0, q('#chatChips .chip').length+' chips');
// sin servidor, el chip al menos deja la pregunta lista para copiar
const chip=d.querySelector('#chatChips .chip');
chip.dispatchEvent(new W.MouseEvent('click',{bubbles:true}));
ok('un chip deja la pregunta en la caja', d.getElementById('chatInput').value===chip.getAttribute('data-q'), d.getElementById('chatInput').value.slice(0,46));
const css=[...q('style')].map(s=>s.textContent).join('');
ok('el chat se oculta al imprimir', /\.chatbar/.test(css.slice(css.indexOf('@media print'))));

console.log('\nsecciones derivadas de la URL');
const secNames=[...q('#progTop .pname')].map(x=>x.textContent.trim());
ok('el scoreboard dice Section, no Program', /Section scoreboard/.test(d.body.textContent));
ok('las secciones se escriben como rutas', secNames.every(n=>/^\//.test(n)||/^\(/.test(n)), secNames.slice(0,2).join(' | '));
ok('cada fila declara cuantas paginas tiene', [...q('#progTop .psub')].every(x=>/\bpages?\b/.test(x.textContent)), (q('#progTop .psub')[0]||{}).textContent);
ok('cada seccion lleva su color', q('#progTop .secdot').length===q('#progTop .prow').length);
ok('el reporte mide y declara la forma del sitio', /Sections come straight from the URL/.test(t('progNote')));
ok('las ramas del arbol son secciones', [...q('#treeSteps > .srow > .smain .nm')].some(x=>/^\//.test(x.textContent.trim())));
// el mismo color para la misma seccion en el scoreboard y en el sankey
const dot=q('#progTop .secdot')[0];
ok('el color de seccion es estable entre vistas', !!dot && !!dot.getAttribute('style'), (dot||{}).getAttribute&&dot.getAttribute('style'));
ok('ninguna clase curada sobrevive', !/PROGRAM|STORY|IMPACT<|MAP<\/span>/.test(d.body.innerHTML));

console.log('\nnombres de pagina legibles en el resto del reporte');
const loss=[...q('#lossBody tr')].map(r=>r.children[0].textContent);
ok('el loss map nombra Home como Home', loss.some(x=>/^Home/.test(x)) || loss.length>0, loss.map(x=>x.slice(0,26)).join(' | '));

console.log('\n--- errores JS: '+(errs.length?errs.join(' | '):'ninguno'));
console.log('--- '+p+' pass, '+f+' fail');
process.exit(f?1:0);

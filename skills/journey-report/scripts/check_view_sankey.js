// Optional dev check for the rendered HTML. Not part of the unittest suite:
// it needs jsdom (`npm install jsdom`) and a generated report, so it stays out
// of scripts/test/run.sh, which is offline and stdlib-only by convention.
//
// It exists because two real defects were only visible in the rendered page and
// invisible to the Python tests: a null byte in a JS string literal that broke
// the whole script, and a flow diagram happily drawn from a single visit.
//
//   node check_view.js  /path/to/journey.html
//
const fs=require('fs'), {JSDOM,VirtualConsole}=require('jsdom');
const errs=[]; const vc=new VirtualConsole().on('jsdomError',e=>errs.push(e.message));
const dom=new JSDOM(fs.readFileSync(process.argv[2]||'/tmp/journey.html','utf8'),
  {runScripts:'dangerously',pretendToBeVisual:true,virtualConsole:vc});
const d=dom.window.document, W=dom.window, q=s=>d.querySelectorAll(s), t=id=>(d.getElementById(id)||{}).textContent||'';
let pass=0,fail=0; const ok=(n,c,x)=>{c?pass++:fail++;console.log((c?'  PASS  ':'  FAIL  ')+n+(x?'  ['+x+']':''))};

console.log('umbral a 5s');
ok('headline subio', parseFloat(t('hBig'))>2.0, t('hBig'));
ok('metodologia dice 5 segundos', /5 seconds/.test(t('mThresh')), t('mThresh'));
ok('tiles mencionan la barra de 5s', /5 second bar/.test(t('tilesBox')));

console.log('\nsankey');
const svg=d.querySelector('#sankeyBox svg');
ok('svg renderizado', !!svg);
ok('columnas etiquetadas', q('#sankeyBox .sk-head').length>=3, [...q('#sankeyBox .sk-head')].map(e=>e.textContent).join('/'));
ok('nodos', q('#sankeyBox rect').length>3, q('#sankeyBox rect').length+' rects');
ok('ribbons', q('#sankeyBox path').length>3, q('#sankeyBox path').length+' paths');
ok('tooltips en ribbons', [...q('#sankeyBox path')].every(p=>p.querySelector('title')));
ok('nodos exit en rojo', [...q('#sankeyBox rect')].some(r=>r.getAttribute('fill')==='#C4472F'));
ok('etiquetas con volumen', q('#sankeyBox .sk-num').length>3);
// invariante: suma de ribbons col0 == total de entrada
const paths=[...q('#sankeyBox path')].map(p=>p.querySelector('title').textContent);
const col0=paths.filter(x=>/^(?!.*→.*→)/.test(x));
console.log('        primeros ribbons:'); paths.slice(0,4).forEach(x=>console.log('          '+x));

console.log('\nsankey reacciona a los filtros locales');
const fE=d.getElementById('fEntry'), fS=d.getElementById('fSrc'), fC=d.getElementById('fCamp');
// Home es el default, asi que para probar el redibujado hay que ir a OTRA entrada.
ok('abre en Home por defecto', fE.options[fE.selectedIndex].value==='/',
   fE.options[fE.selectedIndex].text.slice(0,50));
ok('campana y fuente abren en todos', fC.value==='all' && fS.value==='all', fC.value+' / '+fS.value);
const before=d.querySelector('#sankeyBox svg').innerHTML.length;
for(let i=0;i<fE.options.length;i++) if(fE.options[i].value!=='/'){fE.selectedIndex=i;break;}
fE.dispatchEvent(new W.Event('change'));
const afterEntry=d.querySelector('#sankeyBox svg').innerHTML.length;
ok('cambiar entrada redibuja', before!==afterEntry, before+' -> '+afterEntry);
// y volver al default por el enlace reset
d.getElementById('fReset').dispatchEvent(new W.MouseEvent('click',{bubbles:true}));
ok('reset vuelve a Home', fE.options[fE.selectedIndex].value==='/');
for(let i=0;i<fE.options.length;i++) if(fE.options[i].value==='/'){fE.selectedIndex=i;break;}
fE.dispatchEvent(new W.Event('change'));
ok('4 columnas con esa entrada', q('#sankeyBox .sk-head').length===4, [...q('#sankeyBox .sk-head')].map(e=>e.textContent).join('/'));

console.log('\nfiltro de fuente: interpretado vs crudo');
ok('dos optgroups', q('#fSrc optgroup').length===2, [...q('#fSrc optgroup')].map(g=>g.label).join(' / '));
const raws=[...q('#fSrc optgroup')[1].children].map(o=>o.value);
ok('opciones crudas con campo=valor', raws.every(v=>/^r:(utm_source|sref_category)=|^r:no source signal/.test(v)), raws.slice(0,3).join(', '));
const interps=[...q('#fSrc optgroup')[0].children].map(o=>o.textContent);
ok('opciones interpretadas con volumen', interps.every(x=>/—\s[\d,]+$/.test(x)), interps.slice(0,3).join(' | '));
// filtrar por crudo
// Cualquier senal cruda sirve: el nombre depende del sitio, el mecanismo no.
const rawPick=raws[0], rawLabel=rawPick.slice(2);
fS.value=rawPick; fS.dispatchEvent(new W.Event('change'));
ok('filtrar por valor crudo funciona', t('printFilters').indexOf(rawLabel)>=0, rawLabel);
// Con entrada y fuente ya estrechadas, o queda volumen y hay diagrama, o no
// queda y el guard lo dice. Dibujar tres visitas sin avisar no es una opcion.
{
  const thin=q('#sankeyBox .sk-thin').length===1, drawn=q('#sankeyBox rect').length>0;
  ok('diagrama o guard de volumen, nunca un dibujo mudo', thin!==drawn,
     thin ? 'guard activo' : q('#sankeyBox rect').length+' nodos');
}
ok('headline intacto (filtro local)', parseFloat(t('hBig'))>0, t('hBig'));
// filtrar por interpretado: la primera etiqueta que haya
const ps=[...q('#fSrc optgroup')[0].children][0];
if(ps){ fS.value=ps.value; fS.dispatchEvent(new W.Event('change'));
  ok('filtrar por etiqueta interpretada funciona', t('printFilters').indexOf(ps.value.slice(2))>=0, ps.value.slice(2)); }

console.log('\n--- errores JS: '+(errs.length?errs.join(' | '):'ninguno'));
console.log('--- '+pass+' pass, '+fail+' fail');
process.exit(fail?1:0);

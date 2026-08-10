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
const file=process.argv[2]||'/tmp/journey.html';
const errs=[];
const vc=new VirtualConsole().on('jsdomError',e=>errs.push(e.message));
const dom=new JSDOM(fs.readFileSync(file,'utf8'),{runScripts:'dangerously',pretendToBeVisual:true,virtualConsole:vc});
const d=dom.window.document, W=dom.window;
const q=s=>d.querySelectorAll(s), t=id=>(d.getElementById(id)||{}).textContent||'';
let pass=0, fail=0;
function ok(name,cond,detail){ if(cond){pass++;console.log('  PASS  '+name+(detail?'  ['+detail+']':''));} else {fail++;console.log('  FAIL  '+name+(detail?'  ['+detail+']':''));} }

console.log('§10.3 depth headline, comparison, distribution');
ok('headline presente', /^\d+\.\d+%$/.test(t('hBig').trim()), t('hBig'));
ok('7 buckets de distribucion', q('#distRows .drow').length===7);
ok('figura sin umbral en el contraste', /would read/.test(t('hContrast')) && /%/.test(t('hContrast')));
ok('comparacion o motivo de su ausencia', /vs the prior|no change figure/.test(t('hSub')));

console.log('\n§10.1 arbol: entrada + campana + 3 niveles con exit y volumen');
const fE=d.getElementById('fEntry'), fC=d.getElementById('fCamp'), fS=d.getElementById('fSrc');
// elegir la entrada con mas continuacion (home) para probar 3 niveles
// Home por value, no por titulo: page_names puede cambiar la etiqueta.
for (let i=0;i<fE.options.length;i++){ if(fE.options[i].value==='/'){ fE.selectedIndex=i; break; } }
fE.dispatchEvent(new W.Event('change'));
ok('nivel 1', q('#treeSteps .srow').length>0, q('#treeSteps .srow').length+' ramas');
ok('nivel 2', q('#treeSteps .l2row').length>0, q('#treeSteps .l2row').length+' filas');
ok('nivel 3', q('#treeSteps .l3row').length>0, q('#treeSteps .l3row').length+' filas');
ok('exit como rama en varios niveles', q('#treeSteps .cls.exit').length>1, q('#treeSteps .cls.exit').length+' badges EXIT');
ok('volumen absoluto en cada fila', q('#treeSteps .volcell').length===q('#treeSteps .pctcell').length);
// exit primero en nivel 1
const firstRow=d.querySelector('#treeSteps .srow');
ok('exit listado primero', firstRow && firstRow.querySelector('.cls.exit')!==null);
// suma a 100 en nivel 1 (§9)
let s=0, thin=0;
q('#treeSteps > .srow > .smain > .pctcell').forEach(c=>{ const m=c.textContent.match(/([\d.]+)%/); if(m) s+=parseFloat(m[1]); else thin++; });
ok('nivel 1 suma ~100% (o resto bajo el floor)', s>0 && (Math.abs(s-100)<0.6 || thin>0), 'suma='+s.toFixed(1)+'% filas_sin_rate='+thin);
// filtro de campana: sobre una entrada con volumen de campana
for(let i=0;i<fE.options.length;i++) if(fE.options[i].selectedIndex!==0 && fE.options[i].value!=='/'){fE.selectedIndex=i;break;}
fE.dispatchEvent(new W.Event('change'));
const srowsAll=q('#treeSteps .srow').length;
if (fC.options.length>1){ fC.selectedIndex=1; fC.dispatchEvent(new W.Event('change'));
  ok('filtrar por campana recalcula el arbol', q('#treeSteps .srow').length>0, 'campaign='+fC.value+' ramas='+q('#treeSteps .srow').length+' (sin filtrar '+srowsAll+')'); }
// combinacion sin volumen: estado vacio explicito, no un arbol de una persona
for(let i=0;i<fE.options.length;i++) if(fE.options[i].value==='/'){fE.selectedIndex=i;break;}
fE.dispatchEvent(new W.Event('change'));
// Segun el sitio, esta combinacion puede tener volumen o no. Las dos son
// respuestas validas; lo que no vale es un arbol vacio sin decirlo.
{
  const srows=q('#treeSteps .srow').length;
  ok('combinacion estrecha: arbol o estado vacio explicito',
     srows>0 || /No visits match/.test(t('treeSteps')),
     srows>0 ? srows+' ramas' : t('treeSteps').trim().slice(0,44));
}
fC.selectedIndex=0; fC.dispatchEvent(new W.Event('change'));

console.log('\n§10.2 loss map');
// Un sitio pequeno puede no tener ninguna pagina por encima del floor. Ese
// estado vacio es correcto y hay que distinguirlo de una tabla rota.
const lossEmpty = q('#lossBody tr').length===1 && q('#lossBody td[colspan]').length===1;
const lossRows = lossEmpty ? [] : [...q('#lossBody tr')].map(r=>[...r.children].map(c=>c.textContent.trim()));
if (lossEmpty) {
  ok('loss map declara el estado vacio en vez de fingir filas',
     /volume floor/.test(t('lossBody')), t('lossBody').trim().slice(0,60));
} else {
  ok('loss map con filas', lossRows.length>0, lossRows.length+' paginas');
  ok('columna de loss rate con color por umbral', q('#lossBody .lossp').length===lossRows.length);
  ok('siguiente paso presente', lossRows.every(r=>r[3] && r[3].length>0));
  console.log('        peor: '+lossRows[0][2]+' en '+lossRows[0][0].slice(0,50));
}

console.log('\n§10.5 program scoreboard');
ok('top 5 visible', q('#progTop .prow').length===5);
ok('resto en acordeon', q('#progRest .prow').length>0, q('#progRest .prow').length+' mas');
ok('tamano y pull en columnas separadas', q('#progTop .pact').length===10 && q('#progTop .pdepth').length===5);

console.log('\n§10.4 la ventana es global');
const snap=()=>[t('hBig'),q('#lossBody tr').length,t('tilesBox'),q('#progTop .prow').length].join('|');
const before=snap();
d.querySelector('#winSeg button[data-w="30"]').dispatchEvent(new W.MouseEvent('click',{bubbles:true}));
const after=snap();
ok('cambiar ventana recalcula todo', before!==after);
ok('cabecera coincide con la ventana', /Last 30 days/.test(t('winMeta')), t('winMeta').slice(0,46));

console.log('\nhoja de impresion (regresion del PDF de 15 paginas)');
// El bug: la regla responsive era `@media (max-width:960px)` sin
// acotar, y un viewport de impresion A4 mide ~794px, asi que TODAS las grids
// colapsaban a una columna en el PDF. Cuatro paginas se convirtieron en quince.
const sheets=[...d.styleSheets];
const media=[];
sheets.forEach(sh=>{ try{ [...sh.cssRules].forEach(r=>{ if(r.media) media.push(r); }); }catch(e){} });
const conds=media.map(r=>r.conditionText||r.media.mediaText);
ok('la regla responsive esta acotada a screen',
   conds.some(c=>/screen/.test(c)&&/960/.test(c)) && !conds.some(c=>/^\s*\(max-width:\s*960px\)\s*$/.test(c)),
   conds.filter(c=>/960/.test(c)).join(' | '));
const printCss=media.filter(r=>/print/.test(r.conditionText||r.media.mediaText))
                    .map(r=>[...r.cssRules].map(x=>x.cssText).join('\n')).join('\n');
ok('impresion redeclara las columnas del arbol', /\.smain[^{]*\{[^}]*grid-template-columns/.test(printCss)
   || /grid-template-columns[^;]*!important/.test(printCss), 'longitud print css='+printCss.length);
ok('impresion redeclara las columnas del scoreboard', /\.pgrid[^{]*\{[^}]*grid-template-columns/.test(printCss));
// Los contenedores no deben bloquear saltos: una rama expandida es mas alta que
// una pagina, y prohibir el corte dentro de .srow dejaba hojas medio vacias.
const brk=printCss.split('\n').filter(l=>/break-inside\s*:\s*avoid/.test(l)).join(' ');
ok('las filas son atomicas, no los contenedores',
   /\.smain|\.l2row|\.prow/.test(brk) && !/\.srow|\.lvl2|\.lvl3/.test(brk),
   brk.slice(0,150));
ok('los colores con significado se conservan al imprimir', /print-color-adjust\s*:\s*exact/.test(printCss));

console.log('\n§10.7 export PDF');
const css=[...q('style')].map(s=>s.textContent).join('');
ok('bloque @media print', /@media print/.test(css));
ok('controles ocultos al imprimir', /\.seg[^{]*\{[^}]*display:none|display:none[^}]*\}/.test(css) && /\.filters/.test(css));
ok('linea de filtros para el PDF', /SHOWING entry/.test(t('printFilters')), t('printFilters').replace(/\s+/g,' ').slice(0,110));
let printed=false; W.print=()=>{printed=true;};
const closed=[...q('details')].filter(x=>!x.open).length;
d.getElementById('savePdf').dispatchEvent(new W.MouseEvent('click',{bubbles:true}));
ok('secciones colapsadas se abren e imprime', printed && [...q('details')].every(x=>x.open), closed+' estaban cerradas');

console.log('\n--- errores JS: '+(errs.length?errs.join(' | '):'ninguno'));
console.log('--- '+pass+' pass, '+fail+' fail');
process.exit(fail?1:0);

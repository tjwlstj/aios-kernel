const $=id=>document.getElementById(id);
const names={bound4:"연결된 바람 · 4개",bound12:"연결된 바람 · 12개",local4:"바람 없음 · 4개",local12:"바람 없음 · 12개",other4:"다른 관측소 · 4개",guard4:"출처·시간 검사 · 4개",reset4:"매번 초기화 · 4개",fresh4:"기억 없이 학습 · 4개",rule:"물리 규칙 + 기억"};
const tests={normal:"원래 신경망",clear:"기억 전체 지우기",drop0:"상태 1 지우기",drop1:"상태 2 지우기",drop2:"상태 3 지우기",drop3:"상태 4 지우기",invert:"바람 반대로",brief:"처음 한 번만",late_only:"마지막 한 번만"};
const opts=o=>Object.entries(o).map(([x,s])=>'<option value="'+x+'">'+s+'</option>').join('');
$('seed').innerHTML=opts(Object.fromEntries(Object.keys(record.replays).map((n,i)=>[n,'경기 '+(i+1)])));
$('seed').value='88000';$('policy').innerHTML=opts(names);$('policy').value='bound4';$('probe').innerHTML=opts(tests);$('probe').value='normal';
let manual=false,cursor=3,playing=false,stamp=0,fraction=0,me=null,shown=null;
const deck=()=>record.replays[$('seed').value],policy=()=>$('policy').value;
const variant=()=>policy()==='bound4'?$('probe').value:'normal';
const flight=i=>variant()==='normal'?deck()[policy()][i]:deck().probes[i][variant()];
const dir=x=>x<0?'← 왼쪽':x>0?'오른쪽 →':'그대로';
const clamp=(v,a,b)=>Math.min(b,Math.max(a,v));
function humanStart(){
  me={p:4,t:0,j:0,results:[],x:0,v:0};
  spawn();
}
function spawn(){const w=deck().bound4[me.j][0]; me.t=0;me.x=w[0];me.v=w[1];me.wind=w[2];me.hit=null}
function act(d){
 if(!manual)return;
 if(me.t===8){if(me.j<11){me.j++;spawn()}else{humanStart()}render();return}
 me.p=clamp(me.p+d,0,8);me.t++;
 if([2,4,6].includes(me.t)){if(me.x+me.v<0||me.x+me.v>8)me.v*=-1;me.x+=me.v}
 if(me.t===7){me.x=clamp(me.x+3*me.wind,0,8);me.v=0}
 if(me.t===8){me.hit=me.p===me.x;me.results.push(me.hit)}
 render()
}
function freeze(){playing=false;fraction=0;$('play').textContent='▶ 재생'}
function go(i){freeze();cursor=clamp(i,0,107);render()}
function toggle(){
 if(manual)return;
 if(playing){freeze();render();return}
 if(cursor===107)cursor=0;
 playing=true;stamp=performance.now();fraction=0;render()
}
function mode(h){
 freeze();manual=h;$('watch').setAttribute('aria-pressed',!h);$('human').setAttribute('aria-pressed',h);
 ['controls','selModel','selProbe','system','result','snapshots'].forEach(n=>$(n).hidden=h);
 $('manualKeys').hidden=!h;
 if(h)humanStart();render()
}
function paintValue(v){
 if(v===undefined)return '#1a2942';
 const c=v<0?[238,151,83]:[66,225,197],b=[37,57,83];
 return 'rgb('+b.map((z,i)=>Math.round(z+Math.min(1,Math.abs(v))*(c[i]-z))).join(',')+')'
}
function heat(frames,t){
 const count=frames[0][6].length, row=count>4?18:24,end=Math.min(t,7);
 if(!count)return '<p class="desc">관측한 바람 방향 한 개와 별의 이동 규칙을 사용해. 순환 상태는 없어.</p>';
 let s='<svg viewBox="0 0 382 '+(count*row+26)+'" role="img" aria-label="상태별 수치와 턴별 활성 변화">';
 for(let i=0;i<count;i++){
   s+='<text x="2" y="'+(i*row+row*.72)+'">H'+(i+1)+'</text>';
   for(let k=0;k<8;k++){
    let v=k<=end?frames[k][6][i]:undefined;
    s+='<rect x="'+(32+k*36)+'" y="'+(i*row+1)+'" width="32" height="'+(row-4)+'" rx="3" fill="'+paintValue(v)+'" '+(k===end?'stroke="#e4edff"':'')+'><title>H'+(i+1)+' · '+(k+1)+'턴　'+(v===undefined?'관측 전':v.toFixed(4))+'</title></rect>';
   }
   const value=frames[end][6][i];
   s+='<text x="378" y="'+(i*row+row*.72)+'" text-anchor="end">'+(value<0?'':'+')+value.toFixed(3)+'</text>'
 }
 for(let k=0;k<8;k++)s+='<text x="'+(48+k*36)+'" y="'+(count*row+16)+'" text-anchor="middle">'+(k+1)+'</text>';
 return s+'</svg>'
}
function system(j,t,ok){
 const idx=8*j+Math.min(t,7),history=deck().cpu,info=history[idx];
 $('procTag').textContent=ok?'같은 경기 재실행':'기본 제어기 참고값';
 $('cpuCells').innerHTML=Array.from({length:12},(_,i)=>'<div class="cell" style="background:'+(!info||i>=info[1]?'#243858':paintValue(info[2][i]))+';opacity:'+(!info||i>=info[1]?'.35':'1')+'"></div>').join('');
 $('cpuLabel').innerHTML=info?'<strong>CPU 한 코어 '+(info[0]/10000).toFixed(2)+'%</strong><span class="accent">'+info[1]+' / 12 상태 활성</span>':'<span class="sub">첫 시간 차이를 기다리는 중</span>';
 let path='',bars='',max=180000;
 for(let i=1;i<=idx;i++){
   const x=4+i*3.95,y=54-Math.min(49,history[i][0]*49/max);
   path+=(i===1?'M':' L')+x+' '+y;
   bars+='<rect x="'+(x-1.3)+'" y="'+(70-history[i][1])+'" width="3.2" height="'+history[i][1]+'" rx="1" fill="#6de6d3"/>'
 }
 $('cpuPlot').innerHTML='<svg viewBox="0 0 390 76" role="img" aria-label="노란 선은 CPU 사용률, 아래 막대는 활성 상태 수"><path d="M5 29 H383" stroke="#607492" stroke-dasharray="4 4"/><path d="'+path+'" stroke="#ffcb82" stroke-width="2" fill="none"/>'+bars+'</svg>';
 $('cpuNote').textContent='노란 선은 게임 프로세스의 CPU 사용률, 민트색 막대는 관측망의 활성 상태 수야. '+(ok?'같은 입력으로 별도 실행한 WSL 기록이야.':'지금 선택한 조건의 CPU 측정값은 아니야. 연결된 바람 4개 모델의 기록이야.')
}
function playerInfo(){
 $('brainTitle').textContent='오늘의 배달';$('brainTag').textContent='플레이 중';$('sensorTitle').textContent='바람';$('guessTitle').textContent='별 위치';$('moveTitle').textContent='내 위치';
 $('signal').textContent=shown.wind?dir(shown.wind):'안 보임';$('guess').textContent=(me.x+1)+'번';$('move').textContent=(me.p+1)+'번';
 $('stateTitle').textContent='조작법';$('legend').hidden=true;
 $('heat').innerHTML='<p class="desc" style="margin:10px 0">한 번 누를 때마다 한 턴이 진행돼. 왼쪽은 A 또는 ←, 오른쪽은 D 또는 →, 제자리는 스페이스야.</p><p class="desc">별은 2·4·6번째 이동 때 한 칸씩 옆으로 흐르고 벽에 닿으면 반사돼. 3~5턴에 보인 바람을 기억해 둬. 7번째 이동 때 별이 그 방향으로 세 칸 밀려나. 가장자리에선 멈춰.</p>';
 $('explain').textContent=me.t===8?(me.j===11?'배달이 끝났어. 다시 시작하거나 신경망의 경기를 비교해 봐.':'가운데 버튼을 누르면 다음 별이 나타나.'):'바구니를 별과 같은 칸으로 옮겨 봐. 별 12개 중 8개를 받으면 배달 성공이야.';
 $('stay').textContent=me.t===8?(me.j===11?'한 판 더':'다음 별'):'그대로';
 $('right').disabled=$('left').disabled=me.t===8
}
function okAt(n,test){return n==='bound4'&&test==='normal'&&cursor>=52&&cursor<=58}
function render(){
 const j=manual?me.j:Math.floor(cursor/9), t=manual?me.t:cursor%9;
 const n=policy(),test=variant(),normal=test==='normal',item=flight(j),w=item[0],frames=item[1],fr=frames[Math.min(t,7)];
 const optsNow=manual?me.results:Array.from({length:j+(t===8?1:0)},(_,i)=>flight(i)[0][6]);
 const scored=optsNow.filter(Boolean).length,ended=j===11&&t===8;
 const x=manual?me.x:t===8?w[4]:fr[0],p=manual?me.p:t===8?w[5]:fr[1],v=manual?me.v:fr[7],wind=(t>=2&&t<=4)?(manual?me.wind:w[2]):0;
 shown={x,player:p,t,wind,hit:t===8?(manual?me.hit:w[6]):null};
 $('toast').hidden=t!==8;
 $('toast').textContent=ended?(scored>=8?'배달 성공!　':'다음에 다시!　')+scored+' / 12':shown.hit?'✦　별을 받았어!':'아쉽게 놓쳤어';
 $('wave').textContent='별 '+(j+1)+' / 12';$('motion').textContent=t===8?'착지':t>=6?'돌풍 구간':v<0?'← 별의 이동':'별의 이동 →';
 $('score').textContent='✦ '+scored+'개　목표 8개';
 $('progress').innerHTML=Array.from({length:12},(_,i)=>'<button aria-label="'+(i+1)+'번째 별" data-wave="'+i+'" class="'+(i<optsNow.length?optsNow[i]?'good':'lost':'')+(i===j?' now':'')+'" '+(manual?'disabled':'')+'></button>').join('');
 $('status').textContent=manual?'브라우저 · 턴 방식':normal?'WSL 2 실제 경기 기록':'WSL 개입 실험 · 별마다 출발 위치 고정';
 $('step').textContent=t===8?'착지':(t+1)+' / 8턴';
 $('help').textContent=manual?'밤하늘의 민트색 화살표를 기억해. 8턴이 끝났을 때 바구니와 별이 같은 칸에 있으면 성공이야.':'재생하거나 슬라이더를 움직여 봐. 민트색 화살표는 실제 바람이고, 오른쪽 입력은 제어기가 받은 신호야. ← → 한 턴씩, 스페이스 재생·정지.';
 if(manual){playerInfo();return}
 $('snapNote').textContent=$('seed').value==='88005'&&okAt(n,test)?'경기 6에서 CPU가 급등한 뒤 +1턴을 세 번 누르면 관측망이 4개에서 12개로 커져.':'①과 ②를 번갈아 눌러 봐. 똑같이 바람이 사라진 7번째 턴에 여우가 어디로 가려고 하는지 볼 수 있어.';
 $('slider').value=cursor;$('play').textContent=playing?'Ⅱ 정지':cursor===107?'처음부터':'▶ 재생';
 $('probe').disabled=n!=='bound4';
 $('brainTitle').textContent=n==='rule'?'규칙으로 받는 제어기':'별을 받는 신경망';
 $('brainTag').textContent=fr[6].length?fr[6].length+'개 상태':'바람 한 값 기억';
 $('sensorTitle').textContent='받은 바람';$('guessTitle').textContent='착지 예측';$('moveTitle').textContent='선택한 이동';
 $('signal').textContent=fr[4]?dir(fr[4]):['expired','station'].includes(fr[5])?'거부':'없음';
 $('guess').textContent=(fr[3]+1).toFixed(2)+'번';$('move').textContent=t===8?'착지':dir(fr[2]);
 $('stateTitle').textContent='내부 상태의 턴별 변화';$('legend').hidden=!fr[6].length;
 $('heat').innerHTML=heat(frames,t);
 let msg=t<2?'아직 바람 정보가 없어. 별의 위치와 이동 방향을 관찰하는 중이야.':t<5?'바람을 볼 수 있는 세 턴이야. 별이 출발한 쪽의 관측소가 이 별의 신호를 보내.':t<7?'화살표가 사라졌어. 앞서 본 바람을 기억하고 있어야 착지할 칸을 정하기 쉬워.':'돌풍이 이미 반영됐어. 이제 실제 별의 위치를 확인할 수 있어.';
 if(n.startsWith('local'))msg='이 신경망에는 바람 신호를 보내지 않았어. 화면에 보이는 바람을 알 수 없어.';
 if(n==='other4')msg='다른 관측소의 신호를 보냈어. '+(t<2?'바람이 나타나면 두 방향을 비교해 봐.':w[2]===w[3]?'이번에는 우연히 바람이 같아.':'실제 바람과 반대 방향이야.');
 if(n==='guard4'&&j%3!==0)msg=j%3===1?'다른 위치에서 온 신호를 거부하고 위치 관측만 사용해.':'이전 별의 번호를 단 신호를 거부하고 위치 관측만 사용해.';
 if(n==='fresh4'||n==='reset4')msg='신경망의 이전 상태를 매 턴 지웠어. '+(n==='fresh4'?'학습할 때도 같은 조건이었어.':'기억을 쓰도록 학습한 가중치는 그대로야.');
 if(!normal)msg=(test==='clear'||test.startsWith('drop')?'5턴이 끝난 직후 '+tests[test]+'를 적용해. ':'이번에는 '+tests[test]+' 조건이야. ')+'각 별은 원래 경기와 같은 여우 위치에서 시작해.';
 $('explain').textContent=msg;system(j,t,n==='bound4'&&normal);
 const stat=normal?record.stats.comparison[n]:record.stats.interventions[test];
 $('resCount').textContent=stat.hit+' / 768';
 $('probeNote').textContent=normal?'연결된 바람 · 4개를 선택하면 원래 기록과 기억을 지운 경기를 같은 시점에서 비교할 수 있어.':'7번째 턴에서 원래와 다른 이동을 선택한 경우는 '+stat.step6_changed+'건이야. 기억을 지운 결과는 같은 초기 위치로 다시 실행한 768번의 비교야.';
 $('scores').innerHTML=Object.entries(names).map(([k,title])=>{const r=record.stats.comparison[k];return '<tr class="'+(n===k&&normal?'focus':'')+'"><td>'+title+'</td><td>'+r.hit+'</td><td>'+r.wins+'</td><td>'+r.target_error.toFixed(3)+'</td><td>'+r.cpu_us.toFixed(2)+'</td></tr>'}).join('')
}

function preset(seed,j,test){
 $('seed').value=String(seed);$('policy').value='bound4';$('probe').value=test;go(j)
}
$('intact').onclick=()=>preset(88000,6,'normal');
$('zero').onclick=()=>preset(88000,6,'clear');
$('spike').onclick=()=>preset(88005,52,'normal');
$('watch').onclick=()=>mode(false);$('human').onclick=()=>mode(true);
$('seed').onchange=()=>{if(manual)humanStart();else freeze();render()};
$('policy').onchange=()=>{freeze();$('probe').value='normal';render()};
$('probe').onchange=()=>{freeze();render()};$('slider').oninput=()=>go(+$('slider').value);
$('back').onclick=()=>go(cursor-1);$('forward').onclick=()=>go(cursor+1);
$('next').onclick=()=>go(Math.min(99,9*(1+Math.floor(cursor/9))));
$('prev').onclick=()=>go(Math.max(0,9*(Math.floor(cursor/9)-1)));
$('play').onclick=toggle;
$('progress').onclick=e=>{if(!manual&&e.target.dataset.wave!==undefined)go(+e.target.dataset.wave*9)};
$('left').onclick=()=>act(-1);$('right').onclick=()=>act(1);$('stay').onclick=()=>act(0);$('new').onclick=()=>{humanStart();render()};
document.addEventListener('keydown',e=>{
 if(e.altKey||e.ctrlKey||e.metaKey||e.target.tagName==='SELECT'||e.target.tagName==='INPUT')return;
 const d={a:-1,d:1,ArrowLeft:-1,ArrowRight:1,' ':0}[e.key];
 if(d===undefined||e.repeat)return;
 e.preventDefault();if(manual)act(d);else if(!d)toggle();else go(cursor+d)
});
let lastDraw=-100;
function frame(now){
 if(playing&&!manual){
  let dt=630/(+$('speed').value||1);
  fraction=(now-stamp)/dt;
  if(fraction>=1){
   if(cursor<107)cursor++;
   if(cursor===107)freeze();
   stamp=now;fraction=0;render()
  }
 }
 if(shown&&now-lastDraw>=33){
  lastDraw=now;let out={...shown};
  if(playing&&shown.t<8){
   const w=flight(Math.floor(cursor/9)),t=shown.t;
   const x=t===7?w[0][4]:w[1][t+1][0],y=t===7?w[0][5]:w[1][t+1][1];
   const u=clamp((fraction-.25)/.75,0,1),v=u*u*(3-2*u);
   out.player+=(y-out.player)*v;out.x+=(x-out.x)*v;out.t+=v
  }
  drawScene($('sky'),out,now/1000)
 }
 requestAnimationFrame(frame)
}
render();requestAnimationFrame(frame)

/* Starfall • 밤의 우체국. The star is at (72+72*x,80+43*t), in device pixels. */
function drawScene(canvas, f, phase=0) {
  const ctx=canvas.getContext('2d'), W=360,H=270, round=Math.round,
    tau=2*Math.PI, sx=36+36*f.x, sy=40+21.5*f.t, px=36+36*f.player;
  let g, seed=849111;
  const rng=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296);
  function r(x,y,w,h,c) {
    if(w<=0||h<=0) return;
    g.fillStyle=c; g.fillRect(round(x),round(y),round(w),round(h));
  }
  function line(x,y,u,v,c,thick=1){
    let n=Math.max(1,Math.ceil(Math.max(Math.abs(x-u),Math.abs(y-v))));
    for(let i=0;i<=n;i++)r(x+(u-x)*i/n,y+(v-y)*i/n,thick,thick,c);
  }
  function disc(x,y,a,b,c){
    for(let i=-b;i<=b;i++){let j=round(a*Math.sqrt(1-i*i/(b*b))); r(x-j,y+i,2*j+1,1,c);}
  }
  function fog(x,y,a,c){
    const grad=g.createRadialGradient(x,y,0,x,y,a);
    grad.addColorStop(0,c); grad.addColorStop(1,c.slice(0,7)+'00');r(x-a,y-a,2*a,2*a,grad);
  }
  function fade(top,bottom,colors){
    const grad=g.createLinearGradient(0,top,0,bottom);
    colors.forEach((c,i)=>grad.addColorStop(i/(colors.length-1),c));
    r(0,top,W,bottom-top,grad);
  }
  function sparkle(x,y,s,c){
    r(x-s,y,s*2+1,1,c);r(x,y-s,1,s*2+1,c);
    if(s>2)r(x-1,y-1,3,3,c);
  }
  function sprite(x,y,rows,pal){
    rows.forEach((row,i)=>{for(let j=0;j<row.length;j++) if(pal[row[j]])r(x+j,y+i,1,1,pal[row[j]]);});
  }
  function pine(x,y,h,dark,light){
    h=round(h);
    r(x,y-h,1+Math.floor(h/40),h,dark);
    for(let i=0;i<5;i++){
      const apex=y-h+round(i*h*.13),len=Math.ceil(h*(.23+i*.047));
      for(let j=0;j<len;j++){
        const w=round(j*.45),p=(j*.35+i)%3;
        r(x-w,apex+j,2*w+1,1,dark);
        if(j>2&&p<1.3)r(x-w,apex+j,Math.max(1,w*.6),1,light);
      }
    }
  }
  function landscape(){
    fade(0,168,['#101734','#162551','#243962','#286481','#56a5ad','#879ca8']);
    fog(90,120,139,'#2f9cbd50'); fog(282,130,112,'#c783b133');
    // Drifting-looking curtains of polar light, fixed in world space.
    for(let x=0;x<W;x+=2){
      let y=72+8*Math.sin(x*.043)+17*Math.sin(x*.014+.2)-x*.045;
      let glow=g.createLinearGradient(0,y-51,0,y+8);
      glow.addColorStop(0,'#43eecc00');glow.addColorStop(.85,'#43eecc88');glow.addColorStop(1,'#43eecc00');
      g.globalAlpha=(.16+.25*rng())*(.65+.35*Math.cos(x/21));
      r(x,y-51,2,60,glow);
    }
    g.globalAlpha=1;
    for(let i=0;i<224;i++){
      const x=rng()*W,y=rng()*116,c=['#8edfe38a','#baf3f7a1','#ffdcae9a','#ffffff66'][i%4];
      r(x,y,1,1,c);
      if(i%15===0){fog(x,y,6,'#80e3ff33');sparkle(x,y,1,c);}
    }
    fog(58,36,38,'#84f9eb3a');fog(58,36,19,'#d5ffe644');
    for(let j=-11;j<=11;j++)for(let i=-11;i<=11;i++){
      if(i*i+j*j<=119 && (i-4)*(i-4)+(j+4)*(j+4)>106)
        r(58+i,36+j,1,1,j>7?'#86cfd6':'#def8db');
    }
    sparkle(63,32,2,'#c9ffff');
    for(let i=0;i<6;i++){
      const x=12+i*62,y=86+7*Math.sin(i*3+1);
      for(let j=0;j<13;j++)r(x+rng()*30,y+rng()*6,10+rng()*29,1,'#8cd6db20');
    }
    const ridge=(points,ybase,c,lit,snow)=>{
      for(let k=1;k<points.length;k++){
        const [x0,y0]=points[k-1],[x1,y1]=points[k];
        for(let x=x0;x<x1;x++){
          let t=(x-x0)/(x1-x0),y=round(y0+(y1-y0)*t+Math.sin(x*.44)*1.1+rng()*1.7);
          r(x,y,1,ybase-y,y1>y0?c:lit);
          if(snow && y<116){
            r(x,y,1,1+Math.max(0,(115-y)*.36+3*Math.sin(x*.62)),y1>y0?'#5685a0':'#78a4b7');
          }
        }
      }
    };
    ridge([[0,118],[18,103],[48,125],[89,88],[107,105],[116,98],[147,126],[165,116],[182,126],[230,92],[244,106],[253,100],[298,134],[353,91],[361,104]],165,'#344d76','#42698b',true);
    ridge([[0,131],[53,109],[98,130],[116,121],[147,138],[201,114],[231,132],[283,109],[335,135],[361,123]],165,'#263f67','#2a5273',false);
    for(let k=0;k<2;k++){
      for(let x=0;x<W;x+=2){
        let y=130+12*k+16*Math.sin(x*.016-1.1)+Math.sin(x*.076)*1.8;
        let shade=k?'#123450':'#214968';
        r(x,y,2,169-y,shade);
        pine(x,y+1,4+rng()*(k?13:8),shade,k?'#1e4960':'#2c5875');
      }
    }
    for(let i=0;i<32;i++){
      let x=44+rng()*152,y=159+rng()*6;
      fog(x,y,4,'#ffaf5438');r(x,y,i%3?1:2,1,'#f4bf7e');
    }
    fade(166,243,['#2c6f83','#134661','#0d3456','#0d223f']);
    r(0,166,W,1,'#73bcc27f');
    for(let i=0;i<380;i++){
      let x=rng()*W,y=167+rng()*68;
      r(x,y,1+rng()*10,1,i%2?'#7ccee034':'#0817313f');
    }
    for(let i=0;i<82;i++){
      let y=167+rng()*60;
      r(54+(rng()-.5)*(y-150)*.73,y,2+rng()*9,1,'#85cbd459');
    }
    // A rocky island on the right with a warm lantern-lit post office.
    for(let x=208;x<360;x++){
      const y=176-Math.min(30,(x-204)*.25)+rng()*2;
      r(x,y,1,180-y,'#10253c');r(x,y,1,2,'#2b6567');
    }
    for(let i=0;i<31;i++){
      const x=220+rng()*145;
      pine(x,164+10*rng(),12+rng()*44,'#0b2a40','#18505c');
    }
    for(let i=0;i<100;i++){
      const y=180+rng()*38;
      r(244+rng()*66,y,2+rng()*11,1,i%3?'#2e354760':'#080f2566');
      if(i%2===0)r(281+(rng()-.5)*(y-134)*.48,y,1+rng()*7,1,'#efa45761');
    }
    const wood='#472e3e',beam='#261d33',beamHi='#bd6453';
    r(244,172,75,3,beam);r(244,171,75,1,'#86414a');r(249,143,63,28,wood);
    for(let j=0;j<9;j++)r(249,145+j*3,63,1,'#653942');
    r(298,116,7,19,beam);r(299,116,2,15,'#854b51');r(296,114,11,3,'#3b2c46');
    r(296,113,11,1,'#be856b');
    for(let i=1;i<=9;i++)disc(300+i*2,110-i*3,1+Math.floor(i/3),1+Math.floor(i/4),'#b1c9db26');
    for(let y=121;y<=146;y++){
      let w=(y-121)*.8;
      r(265-w,y,34+w*2,1,beam);r(266-w,y,32+w*2,1,y%4===0?'#95515a':'#713a52');
      r(266-w,y,1,1,'#fea561');
    }
    r(243,145,78,3,beam);r(243,145,78,1,beamHi);
    // Front-facing gable and envelope sign.
    for(let i=0;i<=21;i++){
      r(271-i,127+i,i*2+1,1,i%3?'#804546':'#a75e4b');
      r(269-i,125+i,4,3,beam);r(271+i,125+i,4,3,beam);
      r(269-i,125+i,2,1,'#ffbf67');r(272+i,125+i,2,1,'#c36a62');
    }
    r(261,147,2,24,beam);r(280,147,2,24,beam);
    r(265,136,13,10,beam);r(266,137,11,7,'#ffce87');
    line(266,137,271,141,wood);line(276,137,271,141,wood);
    r(265,149,12,22,beam);r(267,150,8,20,'#794342');
    r(268,151,6,10,'#ffcf74');r(270,151,1,10,wood);r(268,155,6,1,wood);
    r(273,164,1,2,'#ffe193');r(264,170,14,2,'#ad6459');
    for(const x of [250,285,299]){
      r(x,150,11,14,beam);r(x+1,151,9,11,'#ffaa59');r(x+2,151,7,7,'#ffdf8e');
      r(x+5,151,1,11,wood);r(x+1,156,9,1,wood);
      r(x-1,163,13,1,'#db8853');fog(x+5,156,15,'#ff984232');
    }
    for(let i=0;i<11;i++) {
      let x=285+3*i,y=148+round(2*Math.sin(i*.32));
      r(x,y,1,1,i%2?'#ffe08a':'#f69d58');
    }
    fog(271,146,28,'#f7a94a21');
    for(let i=0;i<6;i++){
      let x=225+i*18;r(x,172,2,8,'#1d2438');r(x,171,2,1,'#ffaf68');
    }
    r(223,175,95,1,'#452f43');
    // Near shore; keep central play space visibly quieter.
    for(const [x,h] of [[4,117],[26,61],[41,46],[330,48],[346,83],[358,122]])pine(x,204,h,'#071f35','#134253');
    for(let i=0;i<90;i++){
      let x=rng()*W;
      if(x>54&&x<318) continue;
      disc(x,203+rng()*31,5+rng()*9,3+round(rng()*6),'#0a2235');
    }
    for(let x=0;x<W;x+=3){
      let y=239+rng()*6;
      r(x,y,4,250-y,'#0b1c32');line(x,y,x+(rng()-.5)*7,y-4-rng()*6,'#153c48');
      if(x%9===0)r(x,y-4,1,2,'#45907a');
    }
    for(let i=0;i<14;i++){
      const x=i<7?i*4:W-(i-7)*4-2;
      sparkle(x,221+11*Math.cos(i*1.8),1,i%2?'#d47d60':'#ffd08a');
    }
    for(const x of [9,350]){
      r(x-1,203,3,45,'#16182d');r(x-1,204,1,44,'#4a3445');
      r(x-6,200,13,4,'#181a30');r(x-4,190,9,11,'#3b2c3c');
      r(x-3,191,7,9,'#ffb752');r(x-1,191,3,8,'#ffed9b');
      r(x-6,189,13,2,'#1d1c31');r(x-4,187,9,2,'#3d3040');r(x-1,185,3,3,'#e99955');
      fog(x,195,22,'#ffab5259');
    }
    r(0,246,W,24,'#101628');r(0,247,W,5,'#725063');r(0,246,W,1,'#ac7a62');
    for(let i=-1;i<10;i++){
      let x=18+36*i;
      r(x,247,35,6,'#524056');r(x+1,247,33,1,'#946068');
      r(x+1,249,2,1,'#b07e68');r(x+31,249,2,1,'#b07e68');
      r(x+1,254,34,8,'#302d43'); r(x+2,254,32,1,'#4b394e');
      r(x+16,257,4,1,'#726075');r(x+17,256,2,3,'#79728c');
      for(let j=0;j<5;j++)r(x+rng()*24,263+rng()*7,2+rng()*9,1,'#3930476e');
    }
    // Fine lane markings, deliberately subdued behind the art.
    for(let i=0;i<=9;i++){
      for(let j=34;j<242;j+=5)r(18+36*i,j,1,2,'#b3ecfc27');
    }
    for(let i=0;i<9;i++)r(34+36*i,244,5,1,'#96d9e673');
  }

  function fox(x){
    const p={k:'#112135',s:'#9eb5cd',w:'#fff6d8',a:'#edf8fb',b:'#488ba4',o:'#d75c48',l:'#ff9a57',p:'#f2a994',c:'#36b8a2'};
    disc(x,246,15,2,'#09122bc5');
    r(x-14,246,28,1,'#50f6df');r(x-11,247,22,2,'#258e8c');
    fog(x,248,14,'#60f8e641');
    // The swaying tail sits behind a little courier coat.
    sprite(x+4,230+round(Math.sin(phase*4)),[
      '.........kkk....',
      '........kaawk...',
      '.......kaaaawk..',
      '......kaaawak...',
      '......kaawsk....',
      '.....kawwssk....',
      '....kaaaawsk....',
      '...kaaaawssk....',
      '..kaaaawssk.....',
      '.kswwwwssk......',
      '.kssssskk.......',
      '..kkkkk.........'
    ],p);
    sprite(x-10,216,[
      '...kk...........kk...',
      '..kawk.........kawk..',
      '..kaawk.......kaawk..',
      '..kapawk.....kwapak..',
      '..kappwaaaaaawpppak..',
      '..kawwwaaaaaaawwwak..',
      '..kaaaaaaaaaaaaaaak..',
      '.kaaaaaaaaaaaaaaaaak.',
      '.kaaaakaaaaaaakaaaak.',
      'kaaaaakkaaaaakkaaaaak',
      '.kaaaakkaaaaakkaaaak.',
      'kaappaaaakkkaaappaask',
      '.kwwwwwwwwkwwwwwwwsk.',
      '..kswwwwwkwkwwwwssk..',
      '...kksswwwwwwwsskk...',
      '....kllllllllllok....',
      '...kwkooooooooolok...',
      '...kskbcwwwwwbcookk..',
      '...kkbbbcwwcbbbkoook.',
      '....kbbbcwwcbbbkkook.',
      '....kbbblccbbblk.kk..',
      '....kbbblocbbblk.....',
      '....kbbbblollblk.....',
      '....kccccclooolk.....',
      '....kbbbbblolllk.....',
      '....kbbbbblolllk.....',
      '....kkkkkkkkkkkk.....',
      '.....kswwk.kwwsk.....',
      '....ksssskkkssssk....',
      '....kkkkkk.kkkkkk....'
    ],p);
    if(Math.cos(phase*1.63)>.996){r(x-5,224,2,2,p.a);r(x+3,224,2,2,p.a);}
    // Mitten paws holding the basket above the fox's ears.
    for(const sign of [-1,1]){
      let ax=x+sign*10;
      r(ax-2,214,5,13,p.k);r(ax-1,217,3,9,p.b);r(ax-1,218,1,6,p.c);
      r(ax-1,213,3,4,p.w);
    }
    const hull='#301f2b';
    r(x-12,211,25,3,hull);r(x-10,214,21,2,hull);
    r(x-9,216,19,1,hull);r(x-11,212,23,1,'#fff09b');
    r(x-9,213,19,2,'#b65836');r(x-8,215,17,1,'#e69644');
    for(let i=-8;i<9;i+=3)r(x+i,213,1,2,'#f8b553');
    r(x-3,212,7,5,hull);r(x-2,213,5,3,'#ffdd98');
    line(x-2,213,x,215,hull);line(x+2,213,x,215,hull);
  }
  function drawWind(dir){
    if(!dir)return;
    // A double ribbon at the top stays clear of all nine spawn positions.
    const cloud='#a5ffed';
    fog(180,14,22,'#40e7df25');
    const rx=(dx,y,w,h,c)=>r(dir>0?180+dx:180-dx-w,y,w,h,c);
    let mot=(phase*19)%13;
    for(let i=0;i<3;i++){
      rx(-49+i*13+mot,15,7,1,'#69ccdaaf');
      rx(-52+i*13+mot,19,4,1,'#7cfcdf83');
    }
    rx(-10,13,23,4,'#0f2139');rx(-8,14,22,2,cloud);
    for(let j=-6;j<=6;j++){
      rx(14-Math.abs(j),15+j,4,1,'#143448');
      rx(13-Math.abs(j),15+j,3,1,'#a7fbe8');
    }
    for(let i=0;i<2;i++)for(let j=-4;j<=4;j++)rx(23+7*i-Math.abs(j),15+j,2,1,'#63cecc');
    for(let i=0;i<4;i++){
      let py=45+i*28,xx=(phase*48+83*i)%458-49;
      for(let j=0;j<36;j++)rx(xx-180+j,py+2*Math.sin((j+xx)*.23),1,1,'#8bffe734');
    }
  }
  function parcel(x,y){
    const hit=f.hit===true, miss=f.hit===false;
    const main=miss?'#ffa490':'#ffdb59',rim=miss?'#dc5558':'#ed8a31';
    for(let j=0;j<8;j++){
      const u=(phase*15+j*4.1)%33;
      const dx=3*Math.sin(u*.34+j)+Math.sin(j*2)*u*.24;
      r(x+dx,y-u,1.5,1.5,j%2?'#ffde897a':'#ffeac74d');
    }
    if(hit||miss)for(let j=0;j<12;j++){
      let a=j*tau/12,l=15+(j*3+phase*9)%9;
      sparkle(x+l*Math.cos(a),y+l*Math.sin(a),j%3?1:2,hit?'#fff3ae':'#ff8672');
    }
    fog(x,y,25+2*Math.sin(phase*5),hit?'#7cffdca9':'#ff9c2e89');
    fog(x,y,13,'#ffe7686c');
    // A small hand-drawn five-point star, with an inky edge for contrast.
    sprite(x-10,y-10,[
      '.........kkk.........',
      '........kwhhk........',
      '........kwhhk........',
      '.......kwhhhhk.......',
      '.......kwhhhhk.......',
      '......kwhhhhhhk......',
      '.kkkkkwhhhhhhhhkkkkk.',
      'kwwwwwhhhhhhhhhhhhhhk',
      'khhhhhhhhhhhhhhhhhhrk',
      '.khhhhhhhhhhhhhhhhrk.',
      '..krhhhhhhhhhhhhhrk..',
      '...krhhhhhhhhhhhrk...',
      '....krhhhhhhhhhrk....',
      '....khhhhhhhhhhrk....',
      '....khhhhhhhhhhrk....',
      '...khhhhhrkrhhhhrk...',
      '...khhhrkk.kkrhhrk...',
      '...khrkk.....kkrrk...',
      '..krkk.........kkrk..',
      '..kk.............kk..'
    ],{k:'#6b3b30',r:rim,h:main,w:'#fff5ba'});
    sparkle(x-3,y-1,2,'#fffacf');
    sparkle(x+10,y-8,1,'#fff0ac');sparkle(x-12,y+5,1,'#ffe689');
  }
  // Cache only immutable scenery. The current frame depends solely on f and phase.
  if(!drawScene._lake){
    const buf=canvas.ownerDocument.createElement('canvas');
    buf.width=W;buf.height=H;g=buf.getContext('2d');landscape();
    drawScene._lake=buf;
  }
  g=ctx;g.save();
  try{
    g.setTransform(canvas.width/W,0,0,canvas.height/H,0,0);
    g.imageSmoothingEnabled=false;g.globalAlpha=1;g.globalCompositeOperation='source-over';
    g.drawImage(drawScene._lake,0,0);
    for(let i=0;i<16;i++){
      let x=11+i*22,y=9+(i*43)%83;
      let blink=(Math.sin(phase*2+i*3.2)+1)/2;
      g.globalAlpha=.18+.65*blink;
      sparkle(x,y,blink>.83?2:1,i%3?'#cdf7ff':'#ffe4a9');
    }
    g.globalAlpha=1;
    for(let i=0;i<13;i++)r(78+i*17+Math.sin(phase+i)*3,170+((i*17)%38),3+i%5,1,'#8be0d769');
    for(let j=0;j<11;j++){
      let x=20+j*31+Math.cos(phase+j)*3,y=213+17*Math.sin(.68*phase+j*13);
      fog(x,y,4,'#ffca6348');r(x,y,1,1,'#f7e190d1');
    }
    drawWind(f.wind);fox(px);parcel(sx,sy);
  }finally{g.restore();}
}

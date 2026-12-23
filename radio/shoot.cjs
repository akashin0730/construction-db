// plan.json の指示どおりに、背景・黒板・字幕・キャラクターの絵を PNG にする
const {chromium}=require('playwright');const fs=require('fs'),path=require('path');
(async()=>{const out=process.argv[2];const p=JSON.parse(fs.readFileSync(path.join(out,'plan.json')));
const b=await chromium.launch();const jobs=[];
p.bases.forEach(([i,s])=>jobs.push(['base',i,s]));p.subs.forEach((x,i)=>jobs.push(['sub',i,x]));
for(const w of['beaver','tsubame'])for(const m of[0,1,2])for(const k of[0,1])jobs.push(['sp',w,m,k]);
await Promise.all([0,1,2,3].map(async n=>{const pg=await b.newPage({viewport:{width:1920,height:1080}});await pg.goto('file://'+path.join(__dirname,'stage.html'));
for(let j=n;j<jobs.length;j+=4){const x=jobs[j];
 if(x[0]=='base'){await pg.evaluate(([p,i,s])=>base(p,i,s),[p,x[1],x[2]]);await pg.evaluate(()=>document.fonts.ready);await pg.screenshot({path:`${out}/base_${x[1]}_${x[2]}.png`})}
 else if(x[0]=='sub'){await pg.evaluate(([w,t])=>sub(w,t),x[2]);await pg.evaluate(()=>document.fonts.ready);await pg.screenshot({path:`${out}/sub_${x[1]}.png`,omitBackground:true,clip:{x:0,y:874,width:1920,height:206}})}
 else{await pg.evaluate(([w,m,k])=>sprite(w,m,k),x.slice(1));await pg.screenshot({path:`${out}/sp_${x[1]}_${x[2]}_${x[3]}.png`,omitBackground:true,clip:{x:0,y:0,width:400,height:480}})}}
}));await b.close()})();

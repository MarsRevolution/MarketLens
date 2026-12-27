const {chromium}=require("playwright-core"),assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({channel:"msedge",headless:true});
 try{
 const p=await browser.newPage({viewport:{width:1440,height:990}});
 p.setDefaultTimeout(12000);
 let calls=0,errors=[];
 p.on("pageerror",e=>{console.log(e);errors.push(e.message)});
 p.on('request',r=>{if(r.method()==='POST'&&r.url().endsWith('/strategy/runs'))calls++});
 const go=path=>p.goto('http://127.0.0.1:18753'+path,{waitUntil:'networkidle'});
 async function check(name){
 for(let width of [1440,1024,768,390,320]){
 await p.setViewportSize({width,height:970});
 await p.waitForTimeout(120);
 const w=await p.evaluate(()=>document.documentElement.scrollWidth);
 console.log(name,width,w);assert.equal(w,width);
 if([1440,320].includes(width))await p.screenshot({path:'.cache/v53/'+name+width+'.png'});
 }
 await p.setViewportSize({width:1440,height:970});
 }
 await go('/strategy?code=300308&date=2026-08-28');
 assert.equal(calls,0);assert.equal(await p.inputValue('[name=code]'),'300308');
 await check('missing');
 await go('/strategy');
 await p.waitForSelector('#ticket');assert.equal(calls,1);
 await p.focus('#cursor');await p.keyboard.press('Home');await p.keyboard.press('ArrowRight');
 assert.match(await p.innerText('#ticket'),/2026-07-14/);
 await p.keyboard.press('End');
 await p.locator('#advanced summary').click();await p.fill('[name=entry]','65');
 assert.ok(await p.isDisabled('#save'));await p.click('#undo');assert.ok(await p.isEnabled('#save'));
 await p.click('#done');await p.locator('[data-filter=buy_signals]').click();
 await p.evaluate(()=>scrollTo(0,0));await check('strategy');
 assert.equal(await p.inputValue('[name=stop]'),'4');
 const [download]=await Promise.all([p.waitForEvent('download'),p.click('#csvDays')]);
 const csv=require('node:fs').readFileSync(await download.path(),'utf8');
 assert.equal(csv.split('\r\n').length,82);
 assert.ok(csv.includes('2026-08-28-BUY'));
 await p.click('#study');await p.waitForSelector('#studyResult p');
 assert.match(await p.innerText('#studyResult'),/方向未确定/);
 await p.click('#lock');
 await p.click('#advanced summary');
 await p.selectOption('[name=visibility_mode]','strict');
 await p.click('#run');await p.waitForSelector('[data-pair]');
 assert.match(await p.innerText('#report'),/严格时点可见 0 次/);
 await p.click('[data-pair="2026-08-28"]');
 assert.match(await p.innerText('#ticket'),/2026-08-28/);
 await check('strict');
 await go('/strategy');
 await p.click('#save');await p.waitForSelector('[data-step=step]');
 await p.click('[data-step=step]');await p.waitForFunction(()=>document.body.textContent.includes('2026-07-14'));
 await check('replay');
 await p.click('#feedback a');await p.waitForSelector('[data-event]');
 await check('risks');await p.click('#ack');await p.waitForFunction(()=>document.querySelector('#info').textContent.includes('local'));
 await go('/paper');await p.waitForSelector('#review');
 await check('paper');
 await p.click('#review');await p.waitForSelector('dialog[open]');await p.keyboard.press('Escape');
 await go('/strategy?code=300750&date=2026-09-18');
 await p.click('#run');await p.waitForSelector('#evidence');
 assert.match(await p.innerText('#evidence'),/24/);
 await p.locator('#evidence summary').first().click();assert.equal(await p.locator('#evidence > details:first-of-type details p').count(),24);
 await go('/strategy');
 const old=await p.locator('#versions option').evaluateAll(items=>items.find(x=>x.textContent.includes('v5.0.1')).value);
 await go('/strategy?run='+old);await p.waitForSelector('#ticket');
 assert.match(await p.innerText('#report'),/旧版本/);
 await go('/strategy?batch=free-6ec108b61784836ce0bc68166c3a&code=600036');
 await p.click('#run');await p.click('#walk');await p.waitForFunction(()=>document.querySelector('#folds')?.textContent.includes('还差 2 日'));
 await go('/strategy');
 await p.click('#advanced summary');
 await p.fill('[name=entry]','65');await p.click('#run');
 await p.waitForFunction(()=>document.querySelector('#report').textContent.includes('入场 65.00%'));
 await p.waitForSelector('#save:enabled');
 assert.match(await p.innerText('#report'),/没有符合条件的买入信号/);
 await p.fill('[name=entry]','62');
 await p.route('**/api/strategy/runs',route=>route.abort(),{times:1});
 await p.click('#run');await p.waitForFunction(()=>document.querySelector('#message').textContent.includes('上次结果'));
 assert.match(await p.innerText('#report'),/入场 65.00%/);
 assert.ok(await p.isDisabled('#save'));
 await p.click('#undo');
 await p.fill('[name=entry]','57');
 let release;
 const wait=new Promise(resolve=>release=resolve);
 await p.route('**/api/strategy/runs',async route=>{await wait;await route.continue()},{times:1});
 await p.click('#run');await p.fill('[name=entry]','55');await p.click('#run');
 await p.waitForFunction(()=>document.querySelector('#report').textContent.includes('入场 55.00%'));
 release();await p.waitForLoadState('networkidle');await p.waitForTimeout(750);
 assert.match(await p.innerText('#report'),/入场 55.00%/);
 await p.check('[name=strict_limits]');await p.click('#run');await p.waitForFunction(()=>document.querySelector('#report').textContent.includes('买入持有不可比'));
 assert.match(await p.innerText('#report'),/拒绝 3/);
 await go('/paper');const personal=await p.locator('#owner option').evaluateAll(items=>items.find(x=>x.textContent.includes('预检演练'))?.value);
 if(personal){await go('/paper?account='+personal);await check('personal')}
 assert.deepEqual(errors,[]);
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})

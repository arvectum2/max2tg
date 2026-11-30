"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname,"../app/miniapp_ui/entry.js"),"utf8");

function screen({hash="#m2tg_grant="+ "a".repeat(43),proof="synthetic-proof",telegram=true,reply=null}={}) {
    const elements = Object.fromEntries(["status","verify","close","refresh","cancel"].map(id=>[id,{
        disabled:true,textContent:"",events:{},addEventListener(event,fn){this.events[event]=fn;}
    }]));
    let closed=0,ready=0;
    const requests=[];
    const app={initData:proof,initDataUnsafe:{user:{id:999}},ready(){ready++},close(){closed++}};
    vm.runInNewContext(source,{
        window:telegram?{Telegram:{WebApp:app}}:{},
        document:{getElementById:id=>elements[id]},
        URLSearchParams,location:{hash},
        fetch:async (url,options)=>{
            requests.push({url,options});
            return reply?await reply():{ok:true,json:async()=>({status:"identity_verified",request_state:"WAITING",window_state:"NONE",browser_launch_authorized:false})};
        }
    });
    return {elements,requests,get closed(){return closed},get ready(){return ready}};
}
test("valid private entry uses signed initData once, and does not claim MAX login",async()=>{
    const s=screen();
    assert.equal(s.ready,1);
    assert.equal(s.elements.verify.disabled,false);
    await s.elements.verify.events.click();
    await s.elements.verify.events.click();
    assert.equal(s.requests.length,1);
    const {url,options}=s.requests[0];
    assert.equal(url,"/miniapp/redeem");
    assert.equal(options.credentials,"omit");
    assert.equal(options.redirect,"error");
    assert.deepEqual(JSON.parse(options.body),{grant:"a".repeat(43),initData:"synthetic-proof"});
    assert.match(s.elements.status.textContent,/окно входа MAX пока не подключено/i);
    s.elements.close.events.click();assert.equal(s.closed,1);
});
test("missing/duplicate grant or signed identity disables submission",()=>{
    for(const options of [{telegram:false},{hash:""},{hash:"#m2tg_grant=x&m2tg_grant=y"},{proof:""}]){
        const s=screen(options);assert.equal(s.elements.verify.disabled,true);assert.equal(s.requests.length,0);
    }
});
test("transport ambiguity is not automatically retried",async()=>{
    const s=screen({reply:async()=>{throw Error("synthetic transport failure")}});
    await s.elements.verify.events.click();await s.elements.verify.events.click();
    assert.equal(s.requests.length,1);
    assert.match(s.elements.status.textContent,/новое приглашение/);
});
test("unexpected browser permission is not success",async()=>{
    const s=screen({reply:async()=>({ok:true,json:async()=>({status:"identity_verified",browser_launch_authorized:true})})});
    await s.elements.verify.events.click();
    assert.match(s.elements.status.textContent,/не подтверждён/);
});

test("pending request can be checked and cancelled explicitly",async()=>{
    let i=0;
    const s=screen({reply:async()=>({ok:true,json:async()=>({
        status:"identity_verified",request_state:++i===3?"CANCELLED":"WAITING",window_state:"NONE",
        browser_launch_authorized:false
    })})});
    await s.elements.verify.events.click();
    assert.equal(s.elements.cancel.disabled,false);
    await s.elements.refresh.events.click();
    await s.elements.cancel.events.click();
    await s.elements.cancel.events.click();
    assert.deepEqual(s.requests.map(x=>x.url),["/miniapp/redeem","/miniapp/status","/miniapp/cancel"]);
    assert.equal(s.elements.cancel.disabled,true);
    assert.match(s.elements.status.textContent,/заявка отменена/i);
});
test("reservation is not reported as a live browser, cancellation is not retirement",async()=>{
    let i=0;
    const s=screen({reply:async()=>({ok:true,json:async()=>({
        status:"identity_verified",request_state:++i>=2?"CANCELLED":"WAITING",
        window_state:i>=3?"RETIRED":"RESERVED",browser_launch_authorized:false
    })})});
    await s.elements.verify.events.click();
    assert.match(s.elements.status.textContent,/Запуск браузера ещё не подтверждён/);
    await s.elements.cancel.events.click();
    assert.match(s.elements.status.textContent,/Закрытие окна ещё не подтверждено/);
    assert.equal(s.elements.refresh.disabled,false);
    assert.equal(s.elements.cancel.disabled,true);
    await s.elements.refresh.events.click();
    assert.match(s.elements.status.textContent,/Вернись в меню бота/);
    assert.equal(s.elements.refresh.disabled,true);
});
test("unexpected reservation state fails closed",async()=>{
    const s=screen({reply:async()=>({ok:true,json:async()=>({
        status:"identity_verified",request_state:"WAITING",window_state:"constructor",
        browser_launch_authorized:false
    })})});
    await s.elements.verify.events.click();
    assert.equal(s.elements.refresh.disabled,true);
    assert.match(s.elements.status.textContent,/не подтверждён/);
});
